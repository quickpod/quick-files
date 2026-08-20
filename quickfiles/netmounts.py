#!/usr/bin/env python3
"""Network (SMB) mounts for Quick Files -- the Explorer 'Map network drive'.

Two mount doors, tried in order:

  1. **gvfs** (``gio mount smb://server/share``) -- per-user, no root.  When
     stdin is not a tty gio reads the User / Domain / Password answers from
     it, so stored credentials work non-interactively.
  2. **mount.cifs via pkexec** -- a real kernel mount under
     ``~/Network/<server>/<share>`` for systems without the gvfs smb backend.

'Persistent' drives are remembered in the app config and remounted at
startup (Explorer's "reconnect at sign-in") -- no /etc/fstab editing, no
root persistence.  Credentials, when the user opts to remember them, live
in mode-0600 files in mount.cifs credentials format so both doors can use
them.

Everything here is GUI-free and testable; only :func:`mount_smb` /
:func:`unmount` actually touch the system.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from typing import NamedTuple, Optional

from . import QuickFilesError


class NetMount(NamedTuple):
    label: str           # "share on server"
    path: str            # local directory to browse
    url: str             # smb://server/share
    via: str             # "cifs" | "gvfs"


_SMB_FS = {"cifs", "smb3"}


def _gvfs_dir() -> str:
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
    return os.path.join(base, "gvfs")


def parse_proc_mounts(text: str) -> list[NetMount]:
    """Kernel cifs/smb3 mounts out of /proc/mounts content."""
    out: list[NetMount] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[2] not in _SMB_FS:
            continue
        dev, mnt = parts[0], parts[1].replace("\\040", " ")
        m = re.match(r"//+([^/]+)/(.+)", dev)
        server, share = (m.group(1), m.group(2).rstrip("/")) if m else (dev, mnt)
        out.append(NetMount(f"{share} on {server}", mnt,
                            f"smb://{server}/{share}", "cifs"))
    return out


def parse_gvfs_entry(name: str) -> Optional[tuple[str, str]]:
    """'smb-share:server=nas,share=media' -> ('nas', 'media')."""
    if not name.startswith("smb-share:"):
        return None
    fields = dict(f.split("=", 1) for f in name.split(":", 1)[1].split(",")
                  if "=" in f)
    if "server" in fields and "share" in fields:
        return fields["server"], fields["share"]
    return None


def parse_fstab(text: str) -> list[NetMount]:
    """SMB shares declared in fstab, whether or not they are mounted now.

    A share set up with x-systemd.automount is absent from /proc/mounts until
    something touches it, and systemd unmounts it again once its idle-timeout
    expires.  Listing only live mounts therefore hid a permanently-configured
    NAS from the sidebar -- and because it was hidden, nothing ever touched it
    to bring it back.  It appeared only in the window in which it happened to
    be busy, which reads as the share randomly vanishing.

    Browsing the mount point is what triggers the automount, so these are
    offered exactly like a live mount; the kernel connects on the first access.
    """
    out: list[NetMount] = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 3 or parts[2] not in _SMB_FS:
            continue
        dev, mnt = parts[0], parts[1].replace("\\040", " ")
        m = re.match(r"//+([^/]+)/(.+)", dev)
        if not m:
            continue
        server, share = m.group(1), m.group(2).rstrip("/")
        out.append(NetMount(f"{share} on {server}", mnt,
                            f"smb://{server}/{share}", "fstab"))
    return out


def current_mounts() -> list[NetMount]:
    """Every SMB share we can offer: mounted now, or configured in fstab."""
    out: list[NetMount] = []
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            out.extend(parse_proc_mounts(f.read()))
    except OSError:
        pass
    seen = {m.path for m in out}
    try:
        with open("/etc/fstab", encoding="utf-8") as f:
            for m in parse_fstab(f.read()):
                if m.path not in seen:        # a live mount already covers it
                    seen.add(m.path)
                    out.append(m)
    except OSError:
        pass
    gdir = _gvfs_dir()
    try:
        names = os.listdir(gdir)
    except OSError:
        names = []
    for name in sorted(names):
        parsed = parse_gvfs_entry(name)
        if parsed:
            server, share = parsed
            out.append(NetMount(f"{share} on {server}",
                                os.path.join(gdir, name),
                                f"smb://{server}/{share}", "gvfs"))
    return out


def is_mounted(server: str, share: str) -> Optional[NetMount]:
    url = f"smb://{server}/{share}"
    for m in current_mounts():
        if m.url == url:
            return m
    return None


# ---------------------------------------------------------------------------
# credentials (mount.cifs credentials-file format, mode 0600)
# ---------------------------------------------------------------------------

def _cred_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    d = os.path.join(base, "quickopen", "quick-files-credentials")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def cred_path(server: str, share: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", f"{server}_{share}")
    return os.path.join(_cred_dir(), safe)


def save_credentials(server: str, share: str, user: str, password: str,
                     domain: str = "") -> None:
    p = cred_path(server, share)
    body = f"username={user}\npassword={password}\n"
    if domain:
        body += f"domain={domain}\n"
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, body.encode())
    finally:
        os.close(fd)


def load_credentials(server: str, share: str) -> dict:
    out = {"username": "", "password": "", "domain": ""}
    try:
        with open(cred_path(server, share), encoding="utf-8") as f:
            for line in f:
                k, _, v = line.strip().partition("=")
                if k in out:
                    out[k] = v
    except OSError:
        pass
    return out


def forget_credentials(server: str, share: str) -> None:
    try:
        os.unlink(cred_path(server, share))
    except OSError:
        pass


# ---------------------------------------------------------------------------
# mounting
# ---------------------------------------------------------------------------

def cifs_mountpoint(server: str, share: str) -> str:
    return os.path.join(os.path.expanduser("~"), "Network", server, share)


def gvfs_available() -> bool:
    """gio + a running gvfs smb backend (the daemon dir appears once the
    session's gvfs is up)."""
    return bool(shutil.which("gio")) and os.path.isdir(
        os.path.dirname(_gvfs_dir()))


def mount_smb(server: str, share: str, user: str = "",
              password: str = "", domain: str = "") -> NetMount:
    """Mount smb://server/share; returns the resulting NetMount.
    Raises QuickFilesError with the tool's stderr on failure."""
    server = server.strip().strip("/")
    share = share.strip().strip("/")
    if not server or not share:
        raise QuickFilesError("Server and share are both required.")
    already = is_mounted(server, share)
    if already:
        return already
    url = f"smb://{server}/{share}"
    errors = []
    if gvfs_available():
        # gio prompts User / Domain / Password on stdin when it is a pipe
        answers = f"{user or 'guest'}\n{domain}\n{password}\n"
        try:
            proc = subprocess.run(["gio", "mount", url], input=answers,
                                  capture_output=True, text=True, timeout=30)
        except subprocess.SubprocessError as e:
            proc = None
            errors.append(f"gio: {e}")
        if proc is not None:
            if proc.returncode == 0:
                m = is_mounted(server, share)
                if m:
                    return m
            errors.append(f"gio: {(proc.stderr or proc.stdout).strip()}")
    if shutil.which("mount.cifs") or os.path.exists("/sbin/mount.cifs"):
        mnt = cifs_mountpoint(server, share)
        os.makedirs(mnt, exist_ok=True)
        opts = f"uid={os.getuid()},gid={os.getgid()},iocharset=utf8"
        if user:
            save_credentials(server, share, user, password, domain)
            opts += f",credentials={cred_path(server, share)}"
        else:
            opts += ",guest"
        cmd = ["pkexec", "mount", "-t", "cifs", f"//{server}/{share}", mnt,
               "-o", opts]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True,
                                  timeout=90)
            if proc.returncode == 0:
                return NetMount(f"{share} on {server}", mnt, url, "cifs")
            errors.append(f"mount.cifs: {(proc.stderr or proc.stdout).strip()}")
        except subprocess.SubprocessError as e:
            errors.append(f"mount.cifs: {e}")
    else:
        errors.append("mount.cifs not installed (package cifs-utils)")
    raise QuickFilesError("Could not connect to " + url + ":\n"
                          + "\n".join(e for e in errors if e))


def unmount(m: NetMount) -> None:
    if m.via == "gvfs":
        cmd = ["gio", "mount", "-u", m.url]
    else:
        cmd = ["pkexec", "umount", m.path]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except subprocess.SubprocessError as e:
        raise QuickFilesError(f"Disconnect failed: {e}") from e
    if proc.returncode != 0:
        raise QuickFilesError(
            f"Disconnect failed: {(proc.stderr or proc.stdout).strip()}")
