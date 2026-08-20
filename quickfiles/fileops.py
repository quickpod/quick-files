#!/usr/bin/env python3
"""Pure file-system logic for Quick Files.

Everything here is GUI-free and unit-tested: human sizes, collision-free
names, freedesktop-compliant trash, directory sizing, and file-type
descriptions.  The GUI calls these; it never re-implements them.
"""

from __future__ import annotations

import os
import collections
import shutil
import subprocess
import threading
import time
import urllib.parse
from typing import Callable, Iterable, Optional

from . import QuickFilesError

# ---------------------------------------------------------------------------
# presentation helpers
# ---------------------------------------------------------------------------

def human_size(n: Optional[int]) -> str:
    """1536 -> '1.5 KB' (Explorer-style: KB/MB/GB, one decimal under 10)."""
    if n is None:
        return ""
    if n < 1024:
        return f"{n} B"
    value = float(n)
    for unit in ("KB", "MB", "GB", "TB", "PB"):
        value /= 1024.0
        if value < 1024.0:
            return f"{value:.1f} {unit}" if value < 10 else f"{value:,.0f} {unit}"
    return f"{value:,.0f} EB"


def human_duration(seconds: Optional[float]) -> str:
    """Explorer-style remaining time: 'About 2 minutes', '45 seconds'.

    Deliberately coarse.  A copy's rate moves around far too much to justify
    '1 minute 47 seconds', and a number that precise invites the user to
    believe it.
    """
    if seconds is None or seconds < 0:
        return ""
    if seconds < 10:
        return "a few seconds"
    if seconds < 60:
        return f"{int(seconds / 5) * 5} seconds"
    if seconds < 3600:
        mins = int(round(seconds / 60))
        return f"{mins} minute{'s' if mins != 1 else ''}"
    hours, mins = divmod(int(round(seconds / 60)), 60)
    if mins:
        return (f"{hours} hour{'s' if hours != 1 else ''} "
                f"{mins} minute{'s' if mins != 1 else ''}")
    return f"{hours} hour{'s' if hours != 1 else ''}"


class RateEstimator:
    """Exponentially-weighted transfer rate, for an ETA that holds still.

    A plain total/elapsed average is dominated by however the first seconds
    went and barely responds afterwards -- bad on a network share that starts
    fast and settles.  An instantaneous rate jitters so hard the ETA is
    unreadable.  An EWMA over a few seconds tracks reality without flickering.

    Fed a running total (bytes, or file count when the job has no bytes), so
    callers never have to compute deltas themselves.
    """

    __slots__ = ("_halflife", "_last_total", "_last_t", "_rate", "_started")

    def __init__(self, halflife: float = 3.0):
        self._halflife = halflife
        self._last_total = 0
        self._last_t: Optional[float] = None
        self._rate = 0.0
        self._started: Optional[float] = None

    def update(self, total_done: int, now: Optional[float] = None) -> None:
        now = time.monotonic() if now is None else now
        if self._last_t is None:
            self._last_t = self._started = now
            self._last_total = total_done
            return
        dt = now - self._last_t
        if dt <= 0:
            return
        sample = (total_done - self._last_total) / dt
        self._last_total, self._last_t = total_done, now
        if self._rate == 0.0:
            self._rate = sample
        else:
            alpha = 1.0 - 0.5 ** (dt / self._halflife)
            self._rate += alpha * (sample - self._rate)

    @property
    def rate(self) -> float:
        """Units per second; 0.0 until there is something to go on."""
        return max(0.0, self._rate)

    def eta(self, remaining: int) -> Optional[float]:
        """Seconds left for *remaining* units, or None while unknowable.

        Suppressed for the first moment of a copy: an ETA derived from one
        sample is noise, and a wildly wrong number that then collapses is
        worse than showing nothing.
        """
        if remaining <= 0:
            return 0.0
        if self._rate <= 0 or self._started is None:
            return None
        if (self._last_t or 0) - self._started < 1.0:
            return None
        return remaining / self._rate


def type_description(path: str, mime: str = "") -> str:
    """A short Explorer-style 'Type' cell: 'Folder', 'PNG image', 'Text'."""
    if os.path.isdir(path):
        return "Folder"
    ext = os.path.splitext(path)[1]
    if mime and mime not in ("application/octet-stream",):
        # "image/png" -> "PNG image"; "text/plain" -> "Plain text"
        major, _, minor = mime.partition("/")
        minor = minor.replace("x-", "").replace("-", " ").replace("+xml", " (XML)")
        if major == "image":
            return f"{minor.upper()} image" if len(minor) <= 4 else f"{minor.capitalize()} image"
        if major == "video":
            return f"{minor.upper()} video" if len(minor) <= 4 else f"{minor.capitalize()} video"
        if major == "audio":
            return f"{minor.upper()} audio" if len(minor) <= 4 else f"{minor.capitalize()} audio"
        if major == "text":
            return f"{minor.capitalize()} text" if minor != "plain" else "Text"
        return minor.capitalize() or major.capitalize()
    if ext:
        return f"{ext[1:].upper()} file"
    return "File"


def unique_name(directory: str, name: str) -> str:
    """'report.txt' -> 'report (2).txt' until it does not collide."""
    candidate = os.path.join(directory, name)
    if not os.path.exists(candidate):
        return candidate
    stem, ext = os.path.splitext(name)
    # 'archive.tar.gz' should become 'archive (2).tar.gz'
    if stem.endswith(".tar") and ext:
        stem, ext = stem[:-4], ".tar" + ext
    n = 2
    while True:
        candidate = os.path.join(directory, f"{stem} ({n}){ext}")
        if not os.path.exists(candidate):
            return candidate
        n += 1


def dir_stats(path: str,
              should_stop: Optional[Callable[[], bool]] = None
              ) -> tuple[int, int, int]:
    """(total_bytes, file_count, dir_count) under *path*; permission errors
    are skipped, symlinks are counted but never followed."""
    total = files = dirs = 0
    for root, dnames, fnames in os.walk(path, onerror=lambda e: None):
        if should_stop and should_stop():
            break
        dirs += len(dnames)
        for f in fnames:
            files += 1
            try:
                total += os.lstat(os.path.join(root, f)).st_size
            except OSError:
                pass
    return total, files, dirs


# ---------------------------------------------------------------------------
# trash (freedesktop.org Trash spec, with `gio trash` as the preferred door)
# ---------------------------------------------------------------------------

def _home_trash() -> str:
    base = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(base, "Trash")


def trash(paths: Iterable[str]) -> None:
    """Move *paths* to the trash.  Uses ``gio trash`` when available (it
    handles cross-device moves and per-volume trash dirs); falls back to a
    spec-compliant manual move into the home trash."""
    paths = [os.path.abspath(p) for p in paths]
    for p in paths:
        if not os.path.lexists(p):
            raise QuickFilesError(f"No such file: {p}")
    gio = shutil.which("gio")
    if gio:
        proc = subprocess.run([gio, "trash", "--"] + paths,
                              capture_output=True, text=True)
        if proc.returncode == 0:
            return
        # fall through to the manual path (e.g. gio without a session bus)
    troot = _home_trash()
    files_dir = os.path.join(troot, "files")
    info_dir = os.path.join(troot, "info")
    os.makedirs(files_dir, exist_ok=True)
    os.makedirs(info_dir, exist_ok=True)
    for p in paths:
        dest = unique_name(files_dir, os.path.basename(p))
        base = os.path.basename(dest)
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        info = (f"[Trash Info]\n"
                f"Path={urllib.parse.quote(p)}\n"
                f"DeletionDate={stamp}\n")
        # info file FIRST (the spec's crash-safety order), and exclusively --
        # O_EXCL is what makes the basename ours.
        info_path = os.path.join(info_dir, base + ".trashinfo")
        fd = os.open(info_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, info.encode())
        finally:
            os.close(fd)
        try:
            shutil.move(p, dest)
        except OSError as e:
            os.unlink(info_path)
            raise QuickFilesError(f"Could not trash {p}: {e}") from e


def delete_permanently(paths: Iterable[str]) -> None:
    for p in paths:
        try:
            if os.path.isdir(p) and not os.path.islink(p):
                shutil.rmtree(p)
            else:
                os.unlink(p)
        except OSError as e:
            raise QuickFilesError(f"Could not delete {p}: {e}") from e


# ---------------------------------------------------------------------------
# copy / move with progress + collision handling
# ---------------------------------------------------------------------------

class TransferPlan:
    """A flat, file-level work list for a copy or move.

    The GUI needs three things the old top-level-only plan could not give it:
    a real item count, a real byte total, and one entry per file so progress
    advances while a single large folder is being copied.  Walking up front
    costs one pass over the tree; on a network share that is far cheaper than
    the copy itself and it is what makes the progress bar honest.

    ``ops`` entries are ``(kind, src, dst)`` where *kind* is:
      ``"dir"``   -- create *dst* (no source bytes)
      ``"file"``  -- copy *src* to *dst*
      ``"link"``  -- recreate the symlink *src* at *dst*
    """

    __slots__ = ("ops", "files", "dirs", "total_bytes", "conflicts", "roots",
                 "sizes")

    def __init__(self):
        self.ops: list[tuple[str, str, str]] = []
        self.files = 0
        self.dirs = 0
        self.total_bytes = 0
        # dst paths that already exist -- resolved by the GUI before running
        self.conflicts: list[str] = []
        # (src, dst) of the top-level items, for undo bookkeeping
        self.roots: list[tuple[str, str]] = []
        # dst -> size, recorded during the walk.  The caller needs a byte total
        # for whatever subset survives the user's skip choices, and looking
        # those sizes up again would mean a second stat of every file -- on a
        # network share, a second walk as slow as the first.
        self.sizes: dict[str, int] = {}


def plan_transfer(sources: list[str], dest_dir: str,
                  should_stop: Optional[Callable[[], bool]] = None,
                  on_progress: Optional[Callable[[int], None]] = None,
                  gate: "Optional[threading.Lock]" = None) -> TransferPlan:
    """Expand *sources* into a file-level :class:`TransferPlan` for *dest_dir*.

    Directories are walked, so ``plan.files``/``plan.total_bytes`` describe the
    whole job rather than the number of icons the user selected.  Existing
    destinations are recorded in ``plan.conflicts`` and left in the plan; the
    caller decides replace/skip/keep-both.  Refuses copying a directory into
    itself, and never follows symlinks.
    """
    plan = TransferPlan()
    dest_real = os.path.realpath(dest_dir)
    for src in sources:
        if should_stop and should_stop():
            break
        src = os.path.abspath(src)
        is_dir = os.path.isdir(src) and not os.path.islink(src)
        if is_dir:
            src_real = os.path.realpath(src)
            if dest_real == src_real or dest_real.startswith(src_real + os.sep):
                raise QuickFilesError(
                    f"Cannot copy '{os.path.basename(src)}' into itself.")
        dst = os.path.join(dest_dir, os.path.basename(src))
        if os.path.realpath(dst) == os.path.realpath(src):
            # pasting into the folder the item already lives in -> copy beside
            dst = unique_name(dest_dir, os.path.basename(src))
        plan.roots.append((src, dst))
        _walk_into(plan, src, dst, is_dir, should_stop, on_progress, gate)
    return plan


def _walk_into(plan: TransferPlan, src: str, dst: str, is_dir: bool,
               should_stop, on_progress, gate=None) -> None:
    """Append the ops for one top-level item to *plan*."""
    if not is_dir:
        kind = "link" if os.path.islink(src) else "file"
        plan.ops.append((kind, src, dst))
        plan.files += 1
        if kind == "file":
            try:
                size = os.lstat(src).st_size
            except OSError:
                size = 0
            plan.total_bytes += size
            plan.sizes[dst] = size
        if os.path.lexists(dst):
            plan.conflicts.append(dst)
        if on_progress:
            on_progress(plan.files)
        return

    plan.ops.append(("dir", src, dst))
    plan.dirs += 1
    if os.path.lexists(dst):
        plan.conflicts.append(dst)

    # scandir, not walk+lstat: scandir carries the type with the directory
    # entry, so telling files from directories costs no extra syscall, and its
    # stat is the cheapest way to reach a size.
    #
    # The destination is listed ONCE per directory rather than probed with
    # lexists() per file.  That turns N round-trips into one readdir, which is
    # the difference between a scan that finishes and one that appears to hang:
    # on a CIFS share already saturated by another copy, several thousand
    # individual stats crawl.
    stack = [(src, dst)]
    while stack:
        s_dir, d_dir = stack.pop()
        if should_stop and should_stop():
            return
        # Take a turn on the route for the metadata reads too.  Without this
        # the scan is not merely slower than a running copy, it is STARVED:
        # observed on a live system as a ScanWorker parked in D state on the
        # CIFS client's wait_for_response while a bulk copy kept the SMB
        # session busy, so "Preparing to copy" never advanced. Sharing the gate
        # gives the scan a turn between the copy's chunks.
        with _hold(gate):
            try:
                entries = sorted(os.scandir(s_dir), key=lambda e: e.name)
            except OSError:
                continue                      # unreadable dir: skip, never fail
            try:
                existing = set(os.listdir(d_dir))
            except OSError:
                existing = set()              # destination absent == no clashes
        # Entry type and size are read in gated slices.  On CIFS a directory
        # entry may not carry its type, so is_dir()/stat() can each cost a
        # round-trip -- exactly the calls that were queueing behind a running
        # copy.  Slicing shares the route without paying an acquire per entry,
        # and bounds how long one huge directory can hold it.
        for i in range(0, len(entries), 256):
            if should_stop and should_stop():
                return
            with _hold(gate):
                for e in entries[i:i + 256]:
                    t = os.path.join(d_dir, e.name)
                    try:
                        is_link = e.is_symlink()
                        is_dir_e = e.is_dir(follow_symlinks=False)
                    except OSError:
                        is_link, is_dir_e = False, False
                    if is_link:
                        plan.ops.append(("link", e.path, t))
                        plan.files += 1
                    elif is_dir_e:
                        plan.ops.append(("dir", e.path, t))
                        plan.dirs += 1
                        stack.append((e.path, t))
                    else:
                        plan.ops.append(("file", e.path, t))
                        plan.files += 1
                        try:
                            size = e.stat(follow_symlinks=False).st_size
                        except OSError:
                            size = 0
                        plan.total_bytes += size
                        plan.sizes[t] = size
                    if e.name in existing:
                        plan.conflicts.append(t)
            if on_progress:
                on_progress(plan.files)


# Big enough that a network round-trip is not the bottleneck, small enough
# that Cancel still feels immediate on a slow share.
_CHUNK = 4 * 1024 * 1024

class FairGate:
    """A strictly FIFO lock, handed off directly from holder to next waiter.

    threading.Lock is NOT fair.  A thread that releases and immediately
    re-acquires -- which is exactly what a copy loop does, one turn per chunk
    -- usually wins the race against a waiter that has not been scheduled yet.
    Observed on a live system: with a plain Lock the ScanWorker sat in
    futex_do_wait indefinitely while the copy ran, so the second copy's scan
    reported "0 items found" forever.  The network was not the bottleneck by
    then; the gate itself was.

    release() therefore hands ownership straight to the head of the queue
    instead of dropping the lock and letting the field re-contend, so a waiter
    is guaranteed the very next turn.
    """

    __slots__ = ("_m", "_owned", "_waiters")

    def __init__(self):
        self._m = threading.Lock()
        self._owned = False
        self._waiters: "collections.deque" = collections.deque()

    def acquire(self, timeout: Optional[float] = None) -> bool:
        with self._m:
            if not self._owned and not self._waiters:
                self._owned = True
                return True
            ev = threading.Event()
            self._waiters.append(ev)
        if ev.wait(timeout):
            return True                       # handed to us by release()
        with self._m:
            try:
                self._waiters.remove(ev)
            except ValueError:
                # handed off in the instant we gave up: we own it after all,
                # and dropping it here would lose the lock for everyone
                return True
        return False

    def release(self) -> None:
        with self._m:
            if self._waiters:
                self._waiters.popleft().set()  # direct handoff, no re-contest
            else:
                self._owned = False

    # so it can stand in for a Lock in a `with` statement
    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *exc):
        self.release()
        return False


class _hold:
    """Hold a route gate, if there is one.  Never blocks forever."""

    __slots__ = ("_gate", "_held")

    def __init__(self, gate):
        self._gate, self._held = gate, False

    def __enter__(self):
        if self._gate is not None:
            self._held = self._gate.acquire(timeout=30)
        return self

    def __exit__(self, *exc):
        if self._held:
            self._gate.release()
        return False


_route_locks: "dict[tuple, FairGate]" = {}
_route_guard = threading.Lock()


def _device_of(path: str) -> int:
    """st_dev of *path*, or of the nearest parent that exists."""
    p = os.path.abspath(path)
    while True:
        try:
            return os.stat(p).st_dev
        except OSError:
            parent = os.path.dirname(p)
            if parent == p:
                return -1
            p = parent


# Filesystems where several parallel streams fight each other rather than add
# throughput, and where one transfer can starve another.  A local disk is the
# opposite case: parallel copies genuinely go faster there, so it is left alone.
_NETWORK_FS = ("cifs", "smb3", "smbfs", "nfs", "nfs4", "fuse.sshfs",
               "fuse.davfs", "afpfs", "ncpfs")


class _nullcontext:
    def __init__(self, obj):
        self._obj = obj

    def __enter__(self):
        return self._obj

    def __exit__(self, *exc):
        return False


def _fstype_of(path: str, mountinfo=None) -> str:
    """Filesystem type backing *path*, via the longest matching mount point.

    *mountinfo* is an iterable of /proc/self/mountinfo lines; it exists so the
    stacked-mount behaviour can be tested without arranging a real one.
    """
    p = os.path.abspath(path)
    best_len, best_type = -1, ""
    try:
        with (open("/proc/self/mountinfo", encoding="utf-8")
              if mountinfo is None else _nullcontext(mountinfo)) as f:
            for line in f:
                parts = line.split(" - ")
                if len(parts) < 2:
                    continue
                fields = parts[0].split()
                if len(fields) < 5:
                    continue
                mount_point = fields[4]
                fstype = parts[1].split()[0]
                # ">=", not ">": several mounts can share one mount point and
                # the LAST is the effective one.  An x-systemd.automount share
                # is exactly this -- an autofs trigger with the real cifs mount
                # stacked on top -- and taking the first hides the cifs.
                if (p == mount_point or p.startswith(mount_point.rstrip("/") + "/")) \
                        and len(mount_point) >= best_len:
                    best_len, best_type = len(mount_point), fstype
    except OSError:
        return ""
    return best_type


def is_network_path(path: str) -> bool:
    return _fstype_of(path) in _NETWORK_FS


def route_gate(src: str, dst: str) -> "Optional[threading.Lock]":
    """A lock shared by every transfer running the same source->target route.

    Two copies off one NAS onto one disk are competing for the same pipe.  Left
    alone they interleave at whatever granularity the kernel and the SMB stack
    choose, which in practice lets one run away with the link while the other
    crawls -- and more parallel streams to a share usually lower TOTAL
    throughput rather than raise it.

    Taking this lock around each chunk makes concurrent transfers on the same
    route round-robin: with N running, each gets roughly 1/N of the bandwidth,
    and the total is no worse than one transfer alone.  Routes that share no
    device get different locks and never wait on each other, so a copy to a USB
    stick is unaffected by one to the NAS.

    Keyed on the unordered device pair, so there is only ever ONE lock per
    route and no lock-ordering deadlock is possible.

    Returns None for a purely local route.  Measured: serialising chunks
    between two local copies made them 30% SLOWER and no fairer, because
    nothing was contended -- parallel streams on a local disk genuinely do add
    throughput.  Gating is applied only where it pays for itself.
    """
    if not (is_network_path(src) or is_network_path(dst)):
        return None
    key = tuple(sorted((_device_of(src), _device_of(dst))))
    with _route_guard:
        lock = _route_locks.get(key)
        if lock is None:
            lock = _route_locks[key] = FairGate()
        return lock


def copy_stream(src: str, dst: str,
                on_bytes: Optional[Callable[[int], None]] = None,
                should_stop: Optional[Callable[[], bool]] = None,
                gate: "Optional[threading.Lock]" = None) -> bool:
    """Copy one regular file chunk by chunk.

    Reports each chunk through *on_bytes* so a single multi-gigabyte file still
    moves the progress bar, and checks *should_stop* between chunks so Cancel
    works inside one file instead of only between files.  Returns False when
    cancelled, having removed the partial destination.
    """
    try:
        with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
            while True:
                if should_stop and should_stop():
                    fdst.close()
                    try:
                        os.unlink(dst)          # never leave a truncated file
                    except OSError:
                        pass
                    return False
                # One chunk per turn on this route, so concurrent transfers
                # share the pipe instead of one starving the other.  Cancel is
                # checked BEFORE we queue, so a cancelled copy never waits on a
                # gate it is about to abandon.  The timeout is a deadlock
                # backstop: a wedged share must slow us down, never hang us.
                held = gate.acquire(timeout=30) if gate is not None else False
                try:
                    buf = fsrc.read(_CHUNK)
                    if not buf:
                        break
                    fdst.write(buf)
                finally:
                    if held:
                        gate.release()
                if on_bytes:
                    on_bytes(len(buf))
        shutil.copystat(src, dst, follow_symlinks=False)
        return True
    except OSError as e:
        raise QuickFilesError(f"Copy failed: {e}") from e


def run_op(kind: str, src: str, dst: str,
           on_bytes: Optional[Callable[[int], None]] = None,
           should_stop: Optional[Callable[[], bool]] = None,
           gate: "Optional[threading.Lock]" = None) -> bool:
    """Execute one :class:`TransferPlan` op.  False means cancelled."""
    try:
        if kind == "dir":
            os.makedirs(dst, exist_ok=True)     # exist_ok => folders MERGE
            return True
        parent = os.path.dirname(dst)
        if parent:
            os.makedirs(parent, exist_ok=True)
        if kind == "link":
            if os.path.lexists(dst):
                os.unlink(dst)
            os.symlink(os.readlink(src), dst)
            return True
        return copy_stream(src, dst, on_bytes, should_stop, gate)
    except OSError as e:
        raise QuickFilesError(f"Copy failed: {e}") from e


def copy_one(src: str, dst: str) -> None:
    try:
        if os.path.isdir(src) and not os.path.islink(src):
            shutil.copytree(src, dst, symlinks=True, dirs_exist_ok=True)
        else:
            shutil.copy2(src, dst, follow_symlinks=False)
    except OSError as e:
        raise QuickFilesError(f"Copy failed: {e}") from e


def move_one(src: str, dst: str) -> None:
    try:
        shutil.move(src, dst)
    except OSError as e:
        raise QuickFilesError(f"Move failed: {e}") from e


def delete_one(path: str) -> None:
    """Permanent delete of a single item (undo of a copy)."""
    try:
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.unlink(path)
    except OSError as e:
        raise QuickFilesError(f"Could not delete {path}: {e}") from e


# ---------------------------------------------------------------------------
# system-file guard
# ---------------------------------------------------------------------------

_USER_PREFIXES = ("/media/", "/mnt/", "/run/media/", "/tmp/")


def is_system_path(path: str) -> bool:
    """True when *path* is operating-system territory rather than user data:
    anything outside the user's home and the removable/temp mount areas.
    Deleting these gets an extra, unmistakable warning."""
    path = os.path.abspath(path)
    home = os.path.realpath(os.path.expanduser("~")).rstrip("/")
    if path == home or path.startswith(home + "/"):
        return False
    for pre in _USER_PREFIXES:
        if path.startswith(pre):
            return False
    return True


# ---------------------------------------------------------------------------
# shortcuts (symlinks, Explorer naming)
# ---------------------------------------------------------------------------

def make_shortcut(target: str, directory: str) -> str:
    """Symlink to *target* inside *directory*, named 'name - Shortcut'
    (numbered on collision).  Returns the link path."""
    name = os.path.basename(target.rstrip("/")) or "Root"
    stem, ext = os.path.splitext(name)
    if os.path.isdir(target):
        stem, ext = name, ""
    link = unique_name(directory, f"{stem} - Shortcut{ext}")
    try:
        os.symlink(target, link)
    except OSError as e:
        raise QuickFilesError(f"Could not create shortcut: {e}") from e
    return link


# ---------------------------------------------------------------------------
# archives (zip / tar.*) via the stdlib
# ---------------------------------------------------------------------------

_ARCHIVE_EXTS = (".zip", ".tar", ".tar.gz", ".tgz", ".tar.bz2", ".tbz2",
                 ".tar.xz", ".txz")


def is_archive(path: str) -> bool:
    low = path.lower()
    return os.path.isfile(path) and low.endswith(_ARCHIVE_EXTS)


def archive_stem(path: str) -> str:
    """'photos.tar.gz' -> 'photos'."""
    base = os.path.basename(path)
    low = base.lower()
    for ext in sorted(_ARCHIVE_EXTS, key=len, reverse=True):
        if low.endswith(ext):
            return base[:-len(ext)]
    return os.path.splitext(base)[0]


def compress_zip(paths: list[str], dest_dir: str,
                 should_stop: Optional[Callable[[], bool]] = None) -> str:
    """Zip *paths* into *dest_dir*, named after the single item or the
    containing folder (Explorer's 'Compress to ZIP file').  Returns the
    zip path."""
    import zipfile
    if not paths:
        raise QuickFilesError("Nothing to compress.")
    if len(paths) == 1:
        stem = archive_stem(paths[0]) if is_archive(paths[0]) else \
            os.path.splitext(os.path.basename(paths[0].rstrip("/")))[0] \
            if os.path.isfile(paths[0]) else os.path.basename(paths[0].rstrip("/"))
    else:
        stem = os.path.basename(dest_dir.rstrip("/")) or "Archive"
    out = unique_name(dest_dir, f"{stem}.zip")
    try:
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zf:
            for p in paths:
                p = os.path.abspath(p)
                base = os.path.dirname(p)
                if os.path.isdir(p) and not os.path.islink(p):
                    for root, _dirs, fnames in os.walk(p):
                        if should_stop and should_stop():
                            raise QuickFilesError("Cancelled.")
                        for f in fnames:
                            fp = os.path.join(root, f)
                            zf.write(fp, os.path.relpath(fp, base))
                        if not fnames and not _dirs:
                            zf.write(root, os.path.relpath(root, base))
                else:
                    zf.write(p, os.path.basename(p))
    except (OSError, ValueError) as e:
        try:
            os.unlink(out)
        except OSError:
            pass
        raise QuickFilesError(f"Compression failed: {e}") from e
    except QuickFilesError:
        try:
            os.unlink(out)
        except OSError:
            pass
        raise
    return out


def extract_archive(path: str, dest_dir: str, into_subdir: bool = True) -> str:
    """Extract *path*.  ``into_subdir`` puts contents in '<stem>/' (Explorer's
    'Extract All'); otherwise straight into *dest_dir* ('Extract Here').
    Returns the directory the contents landed in."""
    target = dest_dir
    if into_subdir:
        target = unique_name(dest_dir, archive_stem(path))
        os.makedirs(target)
    try:
        shutil.unpack_archive(path, target)
    except (OSError, ValueError, shutil.ReadError) as e:
        raise QuickFilesError(f"Could not extract {os.path.basename(path)}: {e}") from e
    return target


# ---------------------------------------------------------------------------
# trash: restore / empty (spec-compliant scan over every trash root)
# ---------------------------------------------------------------------------

def trash_roots() -> list[str]:
    """Home trash first, then per-volume '.Trash-<uid>' / '.Trash/<uid>'."""
    roots = [_home_trash()]
    uid = os.getuid()
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            mounts = [ln.split()[1].replace("\\040", " ")
                      for ln in f if len(ln.split()) > 2]
    except OSError:
        mounts = []
    for mnt in mounts:
        for cand in (os.path.join(mnt, f".Trash-{uid}"),
                     os.path.join(mnt, ".Trash", str(uid))):
            if os.path.isdir(cand) and cand not in roots:
                roots.append(cand)
    return roots


def _trashinfo_path_of(info_file: str, root: str) -> str:
    """The original 'Path=' of a .trashinfo (percent-decoded, absolutized)."""
    orig = ""
    try:
        with open(info_file, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("Path="):
                    orig = urllib.parse.unquote(line[5:].strip())
                    break
    except OSError:
        return ""
    if orig and not orig.startswith("/"):
        # volume trash: Path is relative to the mount point (= the dir that
        # holds .Trash-<uid> / .Trash)
        mnt = os.path.dirname(root)
        if os.path.basename(root) != f".Trash-{os.getuid()}":
            mnt = os.path.dirname(mnt)      # .Trash/<uid> nests one deeper
        orig = os.path.join(mnt, orig)
    return orig


def find_trashed(orig_path: str) -> Optional[tuple[str, str]]:
    """Newest (trashed_file, info_file) whose recorded Path is *orig_path*."""
    orig_path = os.path.abspath(orig_path)
    best: Optional[tuple[float, str, str]] = None
    for root in trash_roots():
        info_dir = os.path.join(root, "info")
        files_dir = os.path.join(root, "files")
        try:
            entries = os.listdir(info_dir)
        except OSError:
            continue
        for name in entries:
            if not name.endswith(".trashinfo"):
                continue
            info_file = os.path.join(info_dir, name)
            if _trashinfo_path_of(info_file, root) != orig_path:
                continue
            trashed = os.path.join(files_dir, name[:-len(".trashinfo")])
            if not os.path.lexists(trashed):
                continue
            try:
                m = os.lstat(info_file).st_mtime
            except OSError:
                m = 0.0
            if best is None or m > best[0]:
                best = (m, trashed, info_file)
    return (best[1], best[2]) if best else None


def restore_trashed(trashed_file: str) -> str:
    """Restore one item out of a trash 'files/' dir back to its recorded
    original location (renaming if something now occupies it).  Returns the
    restored path."""
    files_dir = os.path.dirname(trashed_file)
    root = os.path.dirname(files_dir)
    info_file = os.path.join(root, "info",
                             os.path.basename(trashed_file) + ".trashinfo")
    orig = _trashinfo_path_of(info_file, root) if os.path.isfile(info_file) else ""
    if not orig:
        raise QuickFilesError(
            f"No trash record for {os.path.basename(trashed_file)}.")
    dest_dir = os.path.dirname(orig)
    try:
        os.makedirs(dest_dir, exist_ok=True)
        dest = orig if not os.path.exists(orig) else \
            unique_name(dest_dir, os.path.basename(orig))
        shutil.move(trashed_file, dest)
        os.unlink(info_file)
    except OSError as e:
        raise QuickFilesError(f"Could not restore: {e}") from e
    return dest


def empty_trash() -> int:
    """Permanently delete everything in every trash root.  Returns the number
    of top-level items removed."""
    n = 0
    for root in trash_roots():
        for sub in ("files", "info"):
            d = os.path.join(root, sub)
            try:
                entries = os.listdir(d)
            except OSError:
                continue
            for name in entries:
                p = os.path.join(d, name)
                try:
                    if os.path.isdir(p) and not os.path.islink(p):
                        shutil.rmtree(p, ignore_errors=True)
                    else:
                        os.unlink(p)
                    if sub == "files":
                        n += 1
                except OSError:
                    pass
    return n


def trash_files_dirs() -> list[str]:
    return [os.path.join(r, "files") for r in trash_roots()]


# ---------------------------------------------------------------------------
# recursive search
# ---------------------------------------------------------------------------

def search_iter(root: str, query: str,
                should_stop: Optional[Callable[[], bool]] = None,
                include_hidden: bool = False):
    """Yield paths under *root* whose NAME contains *query* (case-insensitive).
    Permission errors are skipped; symlinked dirs are not followed."""
    q = query.casefold()
    if not q:
        return
    for cur, dnames, fnames in os.walk(root, onerror=lambda e: None):
        if should_stop and should_stop():
            return
        if not include_hidden:
            dnames[:] = [d for d in dnames if not d.startswith(".")]
        for name in dnames + fnames:
            if (include_hidden or not name.startswith(".")) \
                    and q in name.casefold():
                yield os.path.join(cur, name)


# ---------------------------------------------------------------------------
# templates (~/Templates, the freedesktop twin of Explorer's ShellNew)
# ---------------------------------------------------------------------------

def templates_dir() -> str:
    conf = os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
        "user-dirs.dirs")
    try:
        with open(conf, encoding="utf-8") as f:
            for line in f:
                if line.strip().startswith("XDG_TEMPLATES_DIR="):
                    val = line.split("=", 1)[1].strip().strip('"')
                    return val.replace("$HOME", os.path.expanduser("~"))
    except OSError:
        pass
    return os.path.expanduser("~/Templates")


def list_templates() -> list[str]:
    d = templates_dir()
    try:
        return sorted((os.path.join(d, n) for n in os.listdir(d)
                       if not n.startswith(".")), key=str.lower)
    except OSError:
        return []


def new_from_template(template: str, directory: str) -> str:
    dest = unique_name(directory, os.path.basename(template))
    try:
        if os.path.isdir(template):
            shutil.copytree(template, dest, symlinks=True)
        else:
            shutil.copy2(template, dest)
    except OSError as e:
        raise QuickFilesError(f"Could not create from template: {e}") from e
    return dest


# ---------------------------------------------------------------------------
# batch rename (Explorer: rename N selected -> 'base (1)', 'base (2)', ...)
# ---------------------------------------------------------------------------

def plan_batch_rename(paths: list[str], base: str) -> list[tuple[str, str]]:
    """[(old, new), ...] renaming *paths* to 'base (n)<original ext>'.
    Extensions are kept per-file; names never collide."""
    base = base.strip()
    if not base:
        raise QuickFilesError("New name cannot be empty.")
    if "/" in base:
        raise QuickFilesError("Names cannot contain '/'.")
    out: list[tuple[str, str]] = []
    taken: set[str] = set()
    for i, p in enumerate(paths, start=1):
        d = os.path.dirname(p)
        ext = "" if os.path.isdir(p) else os.path.splitext(p)[1]
        name = f"{base}{ext}" if len(paths) == 1 else f"{base} ({i}){ext}"
        dst = os.path.join(d, name)
        n = 2
        while dst in taken or (os.path.exists(dst)
                               and os.path.realpath(dst) != os.path.realpath(p)):
            dst = os.path.join(d, f"{base} ({i}-{n}){ext}" if len(paths) > 1
                               else f"{base} ({n}){ext}")
            n += 1
        taken.add(dst)
        if dst != p:
            out.append((p, dst))
    return out
