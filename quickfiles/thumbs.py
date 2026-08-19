#!/usr/bin/env python3
"""Threaded thumbnail loading with a disk cache.

The delegate asks :class:`ThumbnailProvider` for a pixmap; a miss queues a
QRunnable and paints the plain mime icon meanwhile.  When the worker
finishes, ``ready(path)`` fires and the view repaints that row only.

Cache: ~/.cache/quickopen/quick-files/<sha1 of path>-<mtime>-<edge>.png --
mtime in the key means an edited image re-thumbnails itself and stale
entries simply stop being referenced (a tiny janitor removes month-old
files at startup).
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tempfile
import time

from PyQt5.QtCore import QObject, QRunnable, QThreadPool, Qt, pyqtSignal
from PyQt5.QtGui import QImage, QImageReader, QPixmap

_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp", ".svg",
               ".ico", ".tif", ".tiff", ".ppm", ".pgm", ".xpm"}
_VIDEO_EXTS = {".mp4", ".mkv", ".avi", ".mov", ".webm", ".m4v", ".wmv",
               ".flv", ".mpg", ".mpeg", ".3gp", ".ts", ".ogv"}
# ffmpegthumbnailer is a hard package dep; the which() guard is for source runs
_FFMPEGTHUMB = shutil.which("ffmpegthumbnailer")


def _cache_dir() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    d = os.path.join(base, "quickopen", "quick-files")
    os.makedirs(d, exist_ok=True)
    return d


def is_thumbable(path: str) -> bool:
    ext = os.path.splitext(path)[1].lower()
    if ext in _IMAGE_EXTS:
        return True
    return ext in _VIDEO_EXTS and _FFMPEGTHUMB is not None


def _load_video_frame(path: str, edge: int) -> QImage:
    """One representative frame (10% in) via ffmpegthumbnailer, as a QImage."""
    fd, tmp = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    try:
        proc = subprocess.run(
            [_FFMPEGTHUMB, "-i", path, "-o", tmp, "-s", str(edge),
             "-t", "10%", "-q", "8", "-f"],            # -f = film-strip border
            capture_output=True, timeout=20)
        img = QImage()
        if proc.returncode == 0:
            img.load(tmp)
        return img
    except (subprocess.SubprocessError, OSError):
        return QImage()
    finally:
        try:
            os.unlink(tmp)
        except OSError:
            pass


class _Signals(QObject):
    ready = pyqtSignal(str)


class _Job(QRunnable):
    def __init__(self, provider: "ThumbnailProvider", path: str, edge: int):
        super().__init__()
        self.provider, self.path, self.edge = provider, path, edge
        self.setAutoDelete(True)

    def run(self) -> None:  # worker thread
        try:
            mtime = int(os.stat(self.path).st_mtime)
        except OSError:
            return
        cache_png = self.provider._cache_path(self.path, mtime, self.edge)
        img = QImage()
        if os.path.isfile(cache_png):
            img.load(cache_png)
        is_video = os.path.splitext(self.path)[1].lower() in _VIDEO_EXTS
        if img.isNull() and is_video:
            img = _load_video_frame(self.path, self.edge)
            if img.isNull():
                self.provider._mark_failed(self.path)
                return
            img.save(cache_png, "PNG")
        if img.isNull():
            reader = QImageReader(self.path)
            reader.setAutoTransform(True)          # honour EXIF rotation
            size = reader.size()
            if size.isValid() and (size.width() > self.edge or size.height() > self.edge):
                size.scale(self.edge, self.edge, Qt.KeepAspectRatio)
                reader.setScaledSize(size)
            img = reader.read()
            if img.isNull():
                self.provider._mark_failed(self.path)
                return
            if max(img.width(), img.height()) > self.edge:
                img = img.scaled(self.edge, self.edge,
                                 Qt.KeepAspectRatio, Qt.SmoothTransformation)
            img.save(cache_png, "PNG")
        self.provider._store(self.path, mtime, self.edge, img)


class ThumbnailProvider(QObject):
    """In-memory + on-disk thumbnail cache with a QThreadPool behind it."""

    ready = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        # workers deposit QImages (thread-safe); the GUI thread converts each
        # to a QPixmap on first paint (QPixmap is GUI-thread-only).
        self._img: dict[tuple[str, int], QImage] = {}
        self._mem: dict[tuple[str, int], QPixmap] = {}
        self._pending: set[str] = set()
        self._failed: set[str] = set()
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(2, (os.cpu_count() or 4) // 2))
        self._janitor()

    # -- public -------------------------------------------------------------
    def pixmap(self, path: str, edge: int):
        """Cached QPixmap, or None (a load was queued if the file qualifies)."""
        if path in self._failed or not is_thumbable(path):
            return None
        key = (path, edge)
        pm = self._mem.get(key)
        if pm is not None:
            return pm
        img = self._img.pop(key, None)
        if img is not None:
            pm = QPixmap.fromImage(img)     # GUI thread: legal
            self._mem[key] = pm
            return pm
        if path not in self._pending:
            self._pending.add(path)
            self._pool.start(_Job(self, path, edge))
        return None

    def clear_memory(self) -> None:
        self._mem.clear()
        self._img.clear()
        self._pending.clear()

    # -- worker-side --------------------------------------------------------
    def _cache_path(self, path: str, mtime: int, edge: int) -> str:
        h = hashlib.sha1(path.encode("utf-8", "replace")).hexdigest()
        return os.path.join(_cache_dir(), f"{h}-{mtime}-{edge}.png")

    def _store(self, path: str, mtime: int, edge: int, img: QImage) -> None:
        # Worker thread: only the QImage is created here. ready() is a queued
        # signal into the GUI thread, whose next paint converts it to a pixmap.
        self._img[(path, edge)] = img
        self._pending.discard(path)
        self.ready.emit(path)

    def _mark_failed(self, path: str) -> None:
        self._pending.discard(path)
        self._failed.add(path)

    # -- maintenance --------------------------------------------------------
    @staticmethod
    def _janitor() -> None:
        cutoff = time.time() - 30 * 86400
        try:
            with os.scandir(_cache_dir()) as it:
                for e in it:
                    try:
                        if e.is_file() and e.stat().st_mtime < cutoff:
                            os.unlink(e.path)
                    except OSError:
                        pass
        except OSError:
            pass
