#!/usr/bin/env python3
"""Quick Files -- the Quick OS file manager (PyQt5).

Benchmarked against Windows File Explorer, adopting the daily-use layout
and as much of its feature surface as makes sense on Linux:

  * **Tabs** -- Ctrl+T / Ctrl+W / Ctrl+Tab, middle-click a folder to open it
    in a new tab, Ctrl+Shift+T reopens the last closed tab.
  * **Toolbar** -- Back / Forward / Up, breadcrumbs with per-crumb chevron
    menus (click the arrow between crumbs to jump to a sibling), editable
    path (Ctrl+L / Alt+D / F4) with autocompletion, a recent-locations
    dropdown, file-operation buttons, a filter box, and one-click view-mode
    switcher buttons.
  * **Sidebar** -- Pinned folders, Places, Devices, Trash, and a real folder
    tree (the Explorer navigation pane, toggleable).
  * **Views** -- Details (sortable, columns toggleable via header
    right-click), List, Tiles, and Icons with live image/video thumbnails at
    Small / Medium / Large / Extra-large.  Ctrl+wheel cycles view levels
    exactly like Explorer; Ctrl+1..4 and Ctrl+Shift+1..7 switch directly.
  * **File ops** -- cut/copy/paste interoperating with other file managers,
    Explorer-style conflict dialog (Replace / Skip / Keep both, apply to
    all), multi-level undo/redo (Ctrl+Z / Ctrl+Y), drag & drop, inline F2
    rename that pre-selects the stem, batch rename, Open With, Compress to
    ZIP, Extract, Create shortcut, Copy as path, New-from-Templates, trash
    with Restore and Empty Trash, properties.
  * **Find** -- a toolbar Filter that narrows the current folder, and a
    Search box beside it that walks subfolders and renders its hits *in the
    main view*, grouped by the folder each one lives in. Search is served by
    a background name index when one covers the folder, and by a live walk
    otherwise.
  * **Panes** -- preview pane (Alt+P) for images, video stills and text.

Appearance is deliberately **neutral**: quiet grays driven by the system
palette (with an explicit Light / Dark override in the View menu), hairline
separators, no accent chrome -- the emphasis stays on the files.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time

from PyQt5.QtCore import (QDir, QEvent, QFileInfo, QItemSelectionModel,
                          QMimeData, QMimeDatabase, QModelIndex, QPoint,
                          QSize, QSortFilterProxyModel, Qt, QThread, QTimer,
                          QUrl, pyqtSignal)
from PyQt5.QtGui import (QColor, QFont, QGuiApplication, QIcon, QImageReader,
                         QKeySequence, QPalette, QPixmap, QStandardItem,
                         QStandardItemModel)
from PyQt5.QtWidgets import (QAbstractItemView, QAction, QActionGroup,
                             QApplication, QCheckBox, QDialog,
                             QDialogButtonBox, QFileSystemModel, QFormLayout,
                             QFrame, QGridLayout, QHBoxLayout, QInputDialog,
                             QLabel, QLineEdit, QListView, QListWidget,
                             QListWidgetItem, QMainWindow, QMenu,
                             QMessageBox, QPlainTextEdit, QProgressDialog,
                             QPushButton, QShortcut, QSplitter,
                             QStackedWidget, QStyle, QStyledItemDelegate,
                             QStyleOptionViewItem, QTabBar, QToolBar,
                             QToolButton, QTreeView, QVBoxLayout, QWidget,
                             QCompleter)

from . import (__version__, apps, fileops, guiconfig, netmounts, places,
               searchindex)
from .thumbs import ThumbnailProvider

APP_TITLE = "Quick Files"
DESKTOP_NAME = "quickopen-quick-files"
ICON_SIZES = [("Small", 48), ("Medium", 96), ("Large", 160), ("Extra large", 256)]
VIEW_MODES = ("details", "list", "tiles", "icons")

# The KDE/GNOME cut-vs-copy convention: both write this mime type with
# "cut\n<uri>..." / "copy\n<uri>...".  Speaking it means paste works both
# ways between Quick Files and any other Linux file manager.
GNOME_CLIP = "x-special/gnome-copied-files"
KDE_CUT = "application/x-kde-cutselection"

_MIMEDB = QMimeDatabase()


def _theme_icon(*names: str) -> QIcon:
    for n in names:
        ic = QIcon.fromTheme(n)
        if not ic.isNull():
            return ic
    return QIcon()


def glyph_icon(kind: str, color: QColor) -> QIcon:
    """Hand-drawn monochrome toolbar glyphs in the palette's text colour --
    the system icon theme's monochrome icons disappear on the opposite
    background (dark icons on the dark theme), so we never rely on it for
    the chrome."""
    from PyQt5.QtGui import QPainter, QPainterPath, QPen
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    pen = QPen(color, 4.5)
    pen.setCapStyle(Qt.RoundCap)
    pen.setJoinStyle(Qt.RoundJoin)
    p.setPen(pen)

    def line(x1, y1, x2, y2):
        p.drawLine(int(x1), int(y1), int(x2), int(y2))

    def rect(x, y, w, h, r=3):
        p.drawRoundedRect(int(x), int(y), int(w), int(h), r, r)

    def frect(x, y, w, h):
        p.fillRect(int(x), int(y), int(w), int(h), color)

    if kind == "back":
        line(48, 32, 16, 32)
        line(28, 18, 16, 32)
        line(28, 46, 16, 32)
    elif kind == "forward":
        line(16, 32, 48, 32)
        line(36, 18, 48, 32)
        line(36, 46, 48, 32)
    elif kind == "up":
        line(32, 48, 32, 16)
        line(18, 28, 32, 16)
        line(46, 28, 32, 16)
    elif kind == "folder-new":
        path = QPainterPath()
        path.moveTo(8, 18)
        path.lineTo(24, 18)
        path.lineTo(30, 25)
        path.lineTo(52, 25)
        path.lineTo(52, 48)
        path.lineTo(8, 48)
        path.closeSubpath()
        p.drawPath(path)
        line(40, 30, 40, 42)          # the +
        line(34, 36, 46, 36)
    elif kind == "cut":
        p.drawEllipse(10, 42, 12, 12)
        p.drawEllipse(30, 42, 12, 12)
        line(20, 43, 44, 12)
        line(32, 43, 8, 12)
    elif kind == "copy":
        rect(22, 8, 30, 36)
        rect(12, 20, 30, 36)
    elif kind == "paste":
        rect(14, 12, 36, 42)
        frect(24, 6, 16, 10)
        line(22, 28, 42, 28)
        line(22, 38, 36, 38)
    elif kind == "rename":
        line(16, 48, 40, 24)          # pencil body
        line(24, 56, 48, 32)
        line(40, 24, 48, 32)
        line(16, 48, 14, 58)          # tip
        line(14, 58, 24, 56)
    elif kind == "delete":
        line(12, 18, 52, 18)
        line(26, 12, 38, 12)
        rect(18, 24, 28, 30)
        line(27, 30, 27, 46)
        line(37, 30, 37, 46)
    elif kind == "sort":
        line(14, 18, 50, 18)
        line(14, 32, 40, 32)
        line(14, 46, 30, 46)
    elif kind == "details":
        for y in (16, 32, 48):
            frect(10, y - 3, 7, 7)
            line(26, y, 54, y)
    elif kind == "list":
        for x in (10, 36):
            for y in (18, 32, 46):
                frect(x, y - 2, 5, 5)
                line(x + 10, y, x + 20, y)
    elif kind == "tiles":
        for y in (14, 38):
            rect(10, y, 13, 13, 2)
            line(30, y + 4, 54, y + 4)
            line(30, y + 11, 46, y + 11)
    elif kind == "icons":
        for x, y in ((12, 12), (36, 12), (12, 36), (36, 36)):
            rect(x, y, 16, 16, 2)
    p.end()
    return QIcon(pm)


# ---------------------------------------------------------------------------
# sorting proxy: folders first, natural case-insensitive names
# ---------------------------------------------------------------------------

class FsProxy(QSortFilterProxyModel):
    def __init__(self, fsmodel: QFileSystemModel, parent=None):
        super().__init__(parent)
        self.fs = fsmodel
        self.folders_first = True
        # The folder currently on screen. The name filter applies only to its
        # direct children -- see filterAcceptsRow.
        self.filter_root = ""
        self.setSourceModel(fsmodel)
        self.setSortCaseSensitivity(Qt.CaseInsensitive)
        self.setFilterCaseSensitivity(Qt.CaseInsensitive)
        self.setSortRole(Qt.DisplayRole)

    def lessThan(self, left: QModelIndex, right: QModelIndex) -> bool:
        if self.folders_first:
            ld = self.fs.isDir(left)
            rd = self.fs.isDir(right)
            if ld != rd:
                # folders stay on top in BOTH sort directions
                return ld if self.sortOrder() == Qt.AscendingOrder else rd
        col = left.column()
        if col == 1:                                   # size: numeric
            ls = self.fs.fileInfo(left).size() if not self.fs.isDir(left) else -1
            rs = self.fs.fileInfo(right).size() if not self.fs.isDir(right) else -1
            if ls != rs:
                return ls < rs
        elif col == 3:                                 # modified: real time
            lt = self.fs.fileInfo(left).lastModified()
            rt = self.fs.fileInfo(right).lastModified()
            if lt != rt:
                return lt < rt
        ln = self.fs.fileName(left).lower()
        rn = self.fs.fileName(right).lower()
        return ln < rn

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:
        """Apply the name filter to the visible folder's children only.

        A QFileSystemModel is a tree, and the proxy is asked about every row at
        every level -- including the ancestors leading to the folder on screen.
        Testing those against the filter removes the current folder itself
        whenever its own name does not match, so the view's root index becomes
        invalid and the pane goes blank. Clearing the box then leaves it blank,
        because the view is still pointing at a root that no longer exists.

        Ancestors and unrelated branches always pass; only the children of the
        folder being displayed are filtered.
        """
        rx = self.filterRegExp()
        if rx.isEmpty():
            return True
        if self.filter_root:
            if not parent.isValid():
                return True
            parent_path = os.path.normpath(self.fs.filePath(parent))
            if parent_path != os.path.normpath(self.filter_root):
                return True
        idx = self.fs.index(row, 0, parent)
        return rx.indexIn(self.fs.fileName(idx)) >= 0


# ---------------------------------------------------------------------------
# delegates
# ---------------------------------------------------------------------------

class StemEditMixin:
    """F2 pre-selects the file name WITHOUT its extension, like Explorer."""

    def setEditorData(self, editor, index):
        super().setEditorData(editor, index)
        if isinstance(editor, QLineEdit):
            text = editor.text()
            stem = os.path.splitext(text)[0]
            if stem and stem != text:
                QTimer.singleShot(0, lambda: editor.setSelection(0, len(stem)))


class ThumbDelegate(StemEditMixin, QStyledItemDelegate):
    """Icons view: paints the cached thumbnail over the mime icon."""

    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win

    def paint(self, painter, option, index):
        src = self.win.proxy.mapToSource(index)
        path = self.win.fsmodel.filePath(src)
        pm = self.win.thumbs.pixmap(path, self.win.icon_edge)
        if pm is not None and not pm.isNull():
            # COPY the option: Qt reuses one QStyleOptionViewItem across a
            # row's cells, so mutating the original leaks this icon into
            # every later column (seen as mini-icons on Size/Type/Date).
            opt2 = QStyleOptionViewItem(option)
            self.initStyleOption(opt2, index)
            opt2.icon = QIcon(pm)
            style = opt2.widget.style() if opt2.widget else QApplication.style()
            style.drawControl(QStyle.CE_ItemViewItem, opt2, painter, opt2.widget)
            return
        super().paint(painter, option, index)


class DetailsThumbDelegate(StemEditMixin, QStyledItemDelegate):
    """Details/List views: small thumbnails in the Name column."""

    def __init__(self, win: "MainWindow", edge: int = 16):
        super().__init__(win)
        self.win = win
        self.edge = edge

    def paint(self, painter, option, index):
        if index.column() == 0:
            src = self.win.proxy.mapToSource(index)
            path = self.win.fsmodel.filePath(src)
            pm = self.win.thumbs.pixmap(path, 48)
            if pm is not None and not pm.isNull():
                opt2 = QStyleOptionViewItem(option)   # copy -- see ThumbDelegate
                self.initStyleOption(opt2, index)
                opt2.icon = QIcon(pm)
                style = opt2.widget.style() if opt2.widget else QApplication.style()
                style.drawControl(QStyle.CE_ItemViewItem, opt2, painter, opt2.widget)
                return
        super().paint(painter, option, index)


class TileDelegate(StemEditMixin, QStyledItemDelegate):
    """Tiles view: 48px icon + name + a dim 'type — size' second line."""

    TILE = QSize(268, 62)

    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win

    def sizeHint(self, option, index):
        return QSize(self.TILE)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)            # copy -- see ThumbDelegate
        self.initStyleOption(opt, index)
        opt.text = ""
        opt.icon = QIcon()
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawPrimitive(QStyle.PE_PanelItemViewItem, opt, painter, opt.widget)

        src = self.win.proxy.mapToSource(index)
        path = self.win.fsmodel.filePath(src)
        pm = self.win.thumbs.pixmap(path, 48)
        if pm is None or pm.isNull():
            pm = self.win.fsmodel.fileIcon(src).pixmap(48, 48)
        r = opt.rect
        if not pm.isNull():
            sz = pm.size()
            sz.scale(48, 48, Qt.KeepAspectRatio)
            painter.drawPixmap(
                r.x() + 8 + (48 - sz.width()) // 2,
                r.y() + (r.height() - sz.height()) // 2,
                sz.width(), sz.height(), pm)

        sel = bool(opt.state & QStyle.State_Selected)
        pal = opt.palette
        name_col = pal.color(QPalette.HighlightedText if sel else QPalette.Text)
        dim_col = name_col if sel else pal.color(QPalette.PlaceholderText)

        fm = painter.fontMetrics()
        tx = r.x() + 8 + 48 + 8
        tw = r.right() - tx - 6
        name = index.data() or ""
        fi = self.win.fsmodel.fileInfo(src)
        if fi.isDir():
            sub = "Folder"
        else:
            sub = self.win.fsmodel.type(src)
            sub = f"{sub} — {fileops.human_size(fi.size())}" if sub else \
                fileops.human_size(fi.size())

        painter.save()
        painter.setPen(name_col)
        painter.drawText(tx, r.y() + r.height() // 2 - 4,
                         fm.elidedText(name, Qt.ElideMiddle, tw))
        f = painter.font()
        f.setPointSizeF(max(6.5, f.pointSizeF() * 0.88))
        painter.setFont(f)
        painter.setPen(dim_col)
        fm2 = painter.fontMetrics()
        painter.drawText(tx, r.y() + r.height() // 2 + fm2.height() - 4,
                         fm2.elidedText(sub, Qt.ElideRight, tw))
        painter.restore()


# ---------------------------------------------------------------------------
# background workers
# ---------------------------------------------------------------------------

class ScanWorker(QThread):
    """Walk the sources to build a file-level plan, off the GUI thread.

    On a network share this can take seconds, which is exactly why it must not
    run on the GUI thread -- doing so was what made a large paste look like the
    app had hung before any progress window appeared.
    """

    counted = pyqtSignal(int)                # files seen so far (live feedback)
    ready = pyqtSignal(object)               # fileops.TransferPlan
    failed = pyqtSignal(str)

    def __init__(self, sources: list, dest: str, parent=None):
        super().__init__(parent)
        self.sources, self.dest = sources, dest
        self.cancelled = False

    def run(self):
        last = [0.0]

        def tick(n):
            # Time-based, not every-N-files.  A file-count threshold shows
            # nothing at all while the scan is slow, which is precisely when
            # the user needs to see it is alive: on a share busy with another
            # copy the first 200 files can take a long while, and the window
            # just read "Preparing to copy…" the whole time.
            now = time.monotonic()
            if now - last[0] >= 0.25:
                last[0] = now
                self.counted.emit(n)

        gate = (fileops.route_gate(self.sources[0], self.dest)
                if self.sources else None)
        try:
            plan = fileops.plan_transfer(self.sources, self.dest,
                                         lambda: self.cancelled, tick, gate)
        except fileops.QuickFilesError as e:
            self.failed.emit(str(e))
            return
        if not self.cancelled:
            self.ready.emit(plan)


class TransferWorker(QThread):
    """Run a :class:`fileops.TransferPlan`, reporting real progress.

    Progress is emitted per file and per chunk, so a single large folder -- or
    a single large file -- advances the bar instead of sitting at 0% until it
    finishes.  Cancellation is checked between chunks, not between top-level
    items, so Cancel works on a one-folder copy.
    """

    # files done, bytes done, name, units/sec, seconds left (-1 = not yet known)
    #
    # qlonglong, NOT int: PyQt maps a bare `int` onto C++ `int`, so a byte
    # count silently wrapped to negative once a copy passed 2 GiB -- reported
    # from the field as "-343035993 B of 356 GB" with the bar stuck at 0%.
    progress = pyqtSignal('qlonglong', 'qlonglong', str, float, float)
    error = pyqtSignal(str)
    done = pyqtSignal()

    def __init__(self, plan, move: bool, skip: set = None, parent=None):
        super().__init__(parent)
        self.plan = plan
        self.move = move
        self.skip = skip or set()            # dst paths the user chose to skip
        self.cancelled = False
        self.completed: list = []            # root pairs that ran (undo)
        self.errors: list = []
        self.files_done = 0
        self.bytes_done = 0
        # Totals for the work actually queued.  _plan_ready narrows these once
        # the user's skip choices are known, so the ETA counts down to what is
        # really going to be copied rather than to the whole scan.
        self.total_files = plan.files
        self.total_bytes = plan.total_bytes
        self._rate = fileops.RateEstimator()
        self._current = ""
        # Shared with any other transfer running the same source->target route,
        # so several copies onto one share divide the bandwidth instead of
        # fighting over it.  Derived from the first root; every op in a plan
        # goes between the same pair of devices.
        self._gate = None
        if plan.roots:
            self._gate = fileops.route_gate(plan.roots[0][0], plan.roots[0][1])

    def _stop(self) -> bool:
        return self.cancelled

    def _emit(self):
        """Publish progress with a smoothed rate and an ETA.

        Bytes are the honest unit when the job has any; a tree of empty files
        has none, so fall back to counting files rather than showing no ETA.
        """
        if self.total_bytes > 0:
            done, total = self.bytes_done, self.total_bytes
        else:
            done, total = self.files_done, self.total_files
        self._rate.update(done)
        eta = self._rate.eta(max(0, total - done))
        self.progress.emit(self.files_done, self.bytes_done, self._current,
                           self._rate.rate, -1.0 if eta is None else eta)

    def run(self):
        # Moving within one filesystem is a rename: keep that fast path rather
        # than copying byte-by-byte and deleting.
        if self.move and self._try_fast_move():
            self.done.emit()
            return

        last_emit = [0.0]

        def on_bytes(n):
            self.bytes_done += n
            now = time.monotonic()
            if now - last_emit[0] >= 0.1:     # 10 Hz is plenty for a human
                last_emit[0] = now
                self._emit()

        for kind, src, dst in self.plan.ops:
            if self.cancelled:
                break
            if dst in self.skip:
                continue
            self._current = os.path.basename(src)
            try:
                ok = fileops.run_op(kind, src, dst, on_bytes, self._stop,
                                    self._gate)
                if not ok:
                    break                     # cancelled mid-file
                if kind != "dir":
                    self.files_done += 1
                    self._emit()
            except fileops.QuickFilesError as e:
                self.errors.append(str(e))
                if len(self.errors) == 1:
                    self.error.emit(str(e))   # report the first, tally the rest

        if self.move and not self.cancelled and not self.errors:
            self._remove_sources()
        if not self.cancelled:
            self.completed = list(self.plan.roots)
        self.done.emit()

    def _try_fast_move(self) -> bool:
        """os.rename every root; False if any would cross a filesystem."""
        for src, dst in self.plan.roots:
            if os.path.lexists(dst):
                return False                  # conflicts need the slow path
        try:
            for src, dst in self.plan.roots:
                os.rename(src, dst)
                self.files_done = self.total_files
                self.bytes_done = self.total_bytes
                self._current = os.path.basename(src)
                # a rename is instant: no rate to smooth, no time to predict
                self.progress.emit(self.files_done, self.bytes_done,
                                   self._current, 0.0, 0.0)
                self.completed.append((src, dst))
        except OSError:
            self.completed.clear()
            return False
        return True

    def _remove_sources(self):
        for src, _dst in self.plan.roots:
            try:
                if os.path.isdir(src) and not os.path.islink(src):
                    shutil.rmtree(src)
                else:
                    os.unlink(src)
            except OSError as e:
                self.errors.append(f"Could not remove {src}: {e}")


class DirSizeWorker(QThread):
    result = pyqtSignal(int, int, int)

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        self.stopped = False

    def run(self):
        total, files, dirs = fileops.dir_stats(self.path, lambda: self.stopped)
        if not self.stopped:
            self.result.emit(total, files, dirs)


class ArchiveWorker(QThread):
    """Compress or extract in the background."""

    finished_ok = pyqtSignal(str)            # resulting path
    failed = pyqtSignal(str)

    def __init__(self, job: str, paths: list, dest: str,
                 into_subdir: bool = True, parent=None):
        super().__init__(parent)
        self.job, self.paths, self.dest = job, paths, dest
        self.into_subdir = into_subdir
        self.stopped = False

    def run(self):
        try:
            if self.job == "zip":
                out = fileops.compress_zip(self.paths, self.dest,
                                           lambda: self.stopped)
            else:
                out = fileops.extract_archive(self.paths[0], self.dest,
                                              self.into_subdir)
            self.finished_ok.emit(out)
        except fileops.QuickFilesError as e:
            self.failed.emit(str(e))


class MountWorker(QThread):
    """Connect / disconnect an SMB share off the GUI thread (both can block
    for seconds against a slow or dead server)."""

    finished_ok = pyqtSignal(object)         # NetMount (connect) or None
    failed = pyqtSignal(str)

    def __init__(self, job: str, payload, parent=None):
        super().__init__(parent)
        self.job, self.payload = job, payload

    def run(self):
        try:
            if self.job == "connect":
                d = self.payload
                self.finished_ok.emit(netmounts.mount_smb(
                    d["server"], d["share"], d.get("user", ""),
                    d.get("password", ""), d.get("domain", "")))
            else:
                netmounts.unmount(self.payload)
                self.finished_ok.emit(None)
        except fileops.QuickFilesError as e:
            self.failed.emit(str(e))


class IndexWorker(QThread):
    """Rebuild the name index in the background."""

    built = pyqtSignal(int)                  # entry count (0 = aborted)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.stopped = False

    def run(self):
        try:
            n = searchindex.build(should_stop=lambda: self.stopped)
        except OSError:
            n = 0
        self.built.emit(n)


class SearchWorker(QThread):
    found = pyqtSignal(list)                 # batch of paths
    finished_search = pyqtSignal(int)        # total count

    def __init__(self, root: str, query: str, hidden: bool, parent=None):
        super().__init__(parent)
        self.root, self.query, self.hidden = root, query, hidden
        self.stopped = False

    def run(self):
        batch: list = []
        total = 0
        for p in fileops.search_iter(self.root, self.query,
                                     lambda: self.stopped, self.hidden):
            batch.append(p)
            total += 1
            if len(batch) >= 50:
                self.found.emit(batch)
                batch = []
            if total >= 5000:
                break
        if batch:
            self.found.emit(batch)
        self.finished_search.emit(total)


# ---------------------------------------------------------------------------
# breadcrumb address bar (with Explorer's chevron sibling menus)
# ---------------------------------------------------------------------------

class Breadcrumbs(QWidget):
    navigate = pyqtSignal(str)
    edit_requested = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(4, 0, 4, 0)
        self.lay.setSpacing(0)
        self.setSizePolicy(self.sizePolicy().Expanding, self.sizePolicy().Preferred)

    def set_path(self, path: str):
        while self.lay.count():
            item = self.lay.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        parts = []
        p = os.path.abspath(path)
        while True:
            head, tail = os.path.split(p)
            if tail:
                parts.append((tail, p))
            else:
                parts.append(("/", p or "/"))
                break
            p = head
        parts.reverse()
        for i, (label, full) in enumerate(parts):
            btn = QToolButton(self)
            btn.setText(label)
            btn.setAutoRaise(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _, f=full: self.navigate.emit(f))
            self.lay.addWidget(btn)
            # chevron: a popup listing this crumb's subfolders (Explorer's
            # little ▸ between segments)
            chev = QToolButton(self)
            chev.setText("›")
            chev.setAutoRaise(True)
            chev.setPopupMode(QToolButton.InstantPopup)
            chev.setStyleSheet("QToolButton::menu-indicator { image: none; }")
            m = QMenu(chev)
            m.aboutToShow.connect(
                lambda menu=m, f=full: self._fill_chevron(menu, f))
            chev.setMenu(m)
            if i == len(parts) - 1:
                chev.setVisible(self._has_subdirs(full))
            self.lay.addWidget(chev)
        self.lay.addStretch(1)

    @staticmethod
    def _has_subdirs(path: str) -> bool:
        try:
            with os.scandir(path) as it:
                return any(e.is_dir() and not e.name.startswith(".")
                           for e in it)
        except OSError:
            return False

    def _fill_chevron(self, menu: QMenu, path: str):
        menu.clear()
        try:
            subs = sorted((e.name for e in os.scandir(path)
                           if e.is_dir() and not e.name.startswith(".")),
                          key=str.lower)[:40]
        except OSError:
            subs = []
        if not subs:
            menu.addAction("(empty)").setEnabled(False)
            return
        for name in subs:
            menu.addAction(name, lambda n=name:
                           self.navigate.emit(os.path.join(path, n)))

    def mousePressEvent(self, ev):
        # clicking the empty area = edit the path, exactly like Explorer
        self.edit_requested.emit()
        super().mousePressEvent(ev)


# ---------------------------------------------------------------------------
# conflict dialog (Replace / Skip / Keep both, apply to all)
# ---------------------------------------------------------------------------

class ConflictDialog(QDialog):
    REPLACE, KEEP_BOTH, SKIP = "replace", "keep", "skip"

    def __init__(self, src: str, dst: str, remaining: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Replace or Skip Files")
        self.choice = None
        self.apply_all = False
        lay = QVBoxLayout(self)
        name = os.path.basename(dst)
        lab = QLabel(f"The destination already has a file named "
                     f"<b>{name}</b>.", self)
        lab.setWordWrap(True)
        lay.addWidget(lab)

        def info(p):
            fi = QFileInfo(p)
            if fi.isDir():
                return "Folder"
            return (f"{fileops.human_size(fi.size())}, "
                    f"{fi.lastModified().toString('yyyy-MM-dd hh:mm')}")
        lay.addWidget(QLabel(f"Source:  {info(src)}\nExisting:  {info(dst)}",
                             self))
        if remaining > 1:
            cb = QCheckBox(f"Do this for all {remaining} conflicts", self)
            cb.toggled.connect(lambda on: setattr(self, "apply_all", on))
            lay.addWidget(cb)
        row = QHBoxLayout()
        for label, val in (("&Replace", self.REPLACE),
                           ("&Keep both", self.KEEP_BOTH),
                           ("&Skip", self.SKIP)):
            b = QPushButton(label, self)
            b.clicked.connect(lambda _, v=val: self._pick(v))
            row.addWidget(b)
        cancel = QPushButton("Cancel", self)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        lay.addLayout(row)

    def _pick(self, val):
        self.choice = val
        self.accept()


class MergeConflictDialog(QDialog):
    """One question for a whole batch of already-existing files.

    Raised when a folder is merged into an existing one.  Asking per file is
    unusable at 10,000 files, and never asking -- which is what the app did
    before -- silently auto-renamed everything.
    """

    def __init__(self, count: int, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Replace or Skip Files")
        self.choice = None
        lay = QVBoxLayout(self)
        lab = QLabel(f"The destination already has <b>{count:,}</b> file"
                     f"{'s' if count != 1 else ''} with the same name"
                     f"{'s' if count != 1 else ''}.", self)
        lab.setWordWrap(True)
        lay.addWidget(lab)
        lay.addWidget(QLabel("What should happen to them?", self))
        row = QHBoxLayout()
        for label, val in ((f"&Replace the {count:,}", ConflictDialog.REPLACE),
                           ("&Keep both", ConflictDialog.KEEP_BOTH),
                           ("&Skip them", ConflictDialog.SKIP)):
            b = QPushButton(label, self)
            b.clicked.connect(lambda _, v=val: self._pick(v))
            row.addWidget(b)
        cancel = QPushButton("Cancel", self)
        cancel.clicked.connect(self.reject)
        row.addWidget(cancel)
        lay.addLayout(row)

    def _pick(self, val):
        self.choice = val
        self.accept()


def _is_merge(src: str, dst: str) -> bool:
    """True when copying *src* onto *dst* means merging two real folders.

    Symlinks are excluded deliberately: a link pointing at a directory is an
    item to replace or skip, not a tree to merge into.
    """
    return (os.path.isdir(src) and not os.path.islink(src)
            and os.path.isdir(dst) and not os.path.islink(dst))


# ---------------------------------------------------------------------------
# open-with dialog (every installed app + custom command)
# ---------------------------------------------------------------------------

class OpenWithDialog(QDialog):
    def __init__(self, index: apps.AppIndex, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Open With")
        self.resize(420, 480)
        self.selected: apps.DesktopApp | None = None
        self.custom = ""
        lay = QVBoxLayout(self)
        self.filter = QLineEdit(self)
        self.filter.setPlaceholderText("Filter applications…")
        self.filter.setClearButtonEnabled(True)
        lay.addWidget(self.filter)
        self.listw = QListWidget(self)
        lay.addWidget(self.listw, 1)
        self.cmd = QLineEdit(self)
        self.cmd.setPlaceholderText("…or a custom command")
        lay.addWidget(self.cmd)
        btns = QDialogButtonBox(QDialogButtonBox.Open | QDialogButtonBox.Cancel,
                                self)
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self._all = index.all_apps()
        self._fill("")
        self.filter.textChanged.connect(self._fill)
        self.listw.itemDoubleClicked.connect(lambda _: self._accept())

    def _fill(self, needle: str):
        self.listw.clear()
        needle = needle.casefold()
        for app in self._all:
            if needle and needle not in app.name.casefold():
                continue
            it = QListWidgetItem(_theme_icon(app.icon,
                                             "application-x-executable"),
                                 app.name)
            it.setData(Qt.UserRole, app)
            self.listw.addItem(it)

    def _accept(self):
        self.custom = self.cmd.text().strip()
        it = self.listw.currentItem()
        if it and not self.custom:
            self.selected = it.data(Qt.UserRole)
        if self.selected or self.custom:
            self.accept()


# ---------------------------------------------------------------------------
# map network drive (Explorer's dialog, SMB flavoured)
# ---------------------------------------------------------------------------

class MapDriveDialog(QDialog):
    def __init__(self, parent=None, preset: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Map Network Drive")
        self.setMinimumWidth(380)
        lay = QFormLayout(self)
        preset = preset or {}
        self.server = QLineEdit(preset.get("server", ""), self)
        self.server.setPlaceholderText("server or IP  (e.g. nas.local)")
        self.share = QLineEdit(preset.get("share", ""), self)
        self.share.setPlaceholderText("share name  (e.g. media)")
        self.user = QLineEdit(preset.get("user", ""), self)
        self.user.setPlaceholderText("leave empty for guest")
        self.password = QLineEdit(self)
        self.password.setEchoMode(QLineEdit.Password)
        self.domain = QLineEdit(preset.get("domain", ""), self)
        self.domain.setPlaceholderText("optional")
        lay.addRow("Server:", self.server)
        lay.addRow("Share:", self.share)
        lay.addRow("User name:", self.user)
        lay.addRow("Password:", self.password)
        lay.addRow("Domain:", self.domain)
        self.remember = QCheckBox("Remember my credentials", self)
        self.remember.setChecked(bool(preset.get("user")))
        lay.addRow("", self.remember)
        self.reconnect = QCheckBox("Reconnect at startup", self)
        self.reconnect.setChecked(True)
        lay.addRow("", self.reconnect)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel,
                                self)
        btns.button(QDialogButtonBox.Ok).setText("Connect")
        btns.accepted.connect(self._check)
        btns.rejected.connect(self.reject)
        lay.addRow(btns)

    def _check(self):
        if not self.server.text().strip() or not self.share.text().strip():
            QMessageBox.warning(self, APP_TITLE,
                                "Server and share are both required.")
            return
        self.accept()

    def values(self) -> dict:
        return {"server": self.server.text().strip().strip("/"),
                "share": self.share.text().strip().strip("/"),
                "user": self.user.text().strip(),
                "password": self.password.text(),
                "domain": self.domain.text().strip(),
                "remember": self.remember.isChecked(),
                "reconnect": self.reconnect.isChecked()}


# ---------------------------------------------------------------------------
# properties dialog
# ---------------------------------------------------------------------------

class PropertiesDialog(QDialog):
    def __init__(self, paths: list, parent=None):
        super().__init__(parent)
        self.paths = paths
        one = len(paths) == 1
        self.checks: dict = {}
        self.setWindowTitle(f"{os.path.basename(paths[0]) if one else f'{len(paths)} items'} Properties")
        self.setMinimumWidth(420)
        lay = QFormLayout(self)
        lay.setLabelAlignment(Qt.AlignRight)

        if one:
            p = paths[0]
            fi = QFileInfo(p)
            mime = _MIMEDB.mimeTypeForFile(p).name()
            lay.addRow("Name:", QLabel(fi.fileName()))
            lay.addRow("Type:", QLabel(fileops.type_description(p, mime)))
            loc = QLabel(fi.absolutePath())
            loc.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lay.addRow("Location:", loc)
            if fi.isSymLink():
                tgt = QLabel(fi.symLinkTarget() or "(broken)")
                tgt.setTextInteractionFlags(Qt.TextSelectableByMouse)
                lay.addRow("Target:", tgt)
            self.size_label = QLabel("Calculating…" if fi.isDir() else
                                     f"{fileops.human_size(fi.size())} ({fi.size():,} bytes)")
            lay.addRow("Size:", self.size_label)
            lay.addRow("Modified:", QLabel(fi.lastModified().toString("yyyy-MM-dd hh:mm:ss")))
            if fi.isDir():
                self._sizer = DirSizeWorker(p, self)
                self._sizer.result.connect(self._dir_size_done)
                self._sizer.start()
        else:
            total = sum(QFileInfo(p).size() for p in paths if not os.path.isdir(p))
            ndirs = sum(1 for p in paths if os.path.isdir(p))
            lay.addRow("Items:", QLabel(f"{len(paths)} ({ndirs} folders)"))
            self.size_label = QLabel(f"{fileops.human_size(total)} + folders…")
            lay.addRow("Size:", self.size_label)

        # permissions (single item)
        if one:
            st = os.stat(paths[0])
            perm = QWidget(self)
            grid = QGridLayout(perm)
            grid.setContentsMargins(0, 0, 0, 0)
            for col, who in enumerate(("Owner", "Group", "Others")):
                grid.addWidget(QLabel(who), 0, col + 1)
            for row, what in enumerate(("Read", "Write", "Execute")):
                grid.addWidget(QLabel(what), row + 1, 0)
            bits = [0o400, 0o040, 0o004, 0o200, 0o020, 0o002, 0o100, 0o010, 0o001]
            for i, b in enumerate(bits):
                cb = QCheckBox(perm)
                cb.setChecked(bool(st.st_mode & b))
                self.checks[b] = cb
                grid.addWidget(cb, i // 3 + 1, i % 3 + 1, Qt.AlignHCenter)
            lay.addRow("Permissions:", perm)

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel
                                if one else QDialogButtonBox.Ok, self)
        btns.accepted.connect(self._apply)
        btns.rejected.connect(self.reject)
        lay.addRow(btns)

    def _dir_size_done(self, total, files, dirs):
        self.size_label.setText(
            f"{fileops.human_size(total)} ({total:,} bytes) — {files:,} files, {dirs:,} folders")

    def _apply(self):
        if len(self.paths) == 1 and self.checks:
            mode = 0
            for bit, cb in self.checks.items():
                if cb.isChecked():
                    mode |= bit
            try:
                os.chmod(self.paths[0], mode)
            except OSError as e:
                QMessageBox.warning(self, APP_TITLE, f"Could not change permissions:\n{e}")
        self.accept()

    def closeEvent(self, ev):
        w = getattr(self, "_sizer", None)
        if w:
            w.stopped = True
        super().closeEvent(ev)


# ---------------------------------------------------------------------------
# preview pane (Alt+P)
# ---------------------------------------------------------------------------

class PreviewPane(QWidget):
    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win
        self.path: str | None = None
        self.setMinimumWidth(220)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 8, 8, 8)
        self.name = QLabel(self)
        self.name.setWordWrap(True)
        f = self.name.font()
        f.setBold(True)
        self.name.setFont(f)
        lay.addWidget(self.name)
        self.image = QLabel(self)
        self.image.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.image.setMinimumHeight(120)
        lay.addWidget(self.image)
        self.text = QPlainTextEdit(self)
        self.text.setReadOnly(True)
        self.text.setFrameShape(QFrame.NoFrame)
        f = QFont("monospace")
        f.setPointSizeF(self.font().pointSizeF() * 0.85)
        self.text.setFont(f)
        self.text.hide()
        lay.addWidget(self.text, 1)
        self.info = QLabel(self)
        self.info.setWordWrap(True)
        self.info.setForegroundRole(QPalette.PlaceholderText)
        lay.addWidget(self.info)
        lay.addStretch(0)

    def show_path(self, path: str | None):
        self.path = path
        self.text.hide()
        self.image.clear()
        if not path or not os.path.lexists(path):
            self.name.setText("No selection" if not path else "")
            self.info.setText("Select a single file to preview it here.")
            return
        fi = QFileInfo(path)
        mime = _MIMEDB.mimeTypeForFile(path).name()
        self.name.setText(fi.fileName())
        lines = [fileops.type_description(path, mime)]
        if fi.isFile():
            lines.append(fileops.human_size(fi.size()))
        lines.append(fi.lastModified().toString("yyyy-MM-dd hh:mm"))
        self.info.setText("\n".join(lines))

        w = max(180, self.width() - 24)
        if fi.isFile() and mime.startswith("image/"):
            reader = QImageReader(path)
            reader.setAutoTransform(True)
            sz = reader.size()
            if sz.isValid() and sz.width() > w:
                sz.scale(w, 4 * w, Qt.KeepAspectRatio)
                reader.setScaledSize(sz)
            img = reader.read()
            if not img.isNull():
                self.image.setPixmap(QPixmap.fromImage(img))
                return
        pm = self.win.thumbs.pixmap(path, 256)       # videos: async still
        if pm is not None and not pm.isNull():
            self.image.setPixmap(pm.scaledToWidth(min(w, pm.width()),
                                                  Qt.SmoothTransformation))
            return
        if fi.isFile() and (mime.startswith("text/")
                            or mime in ("application/json",
                                        "application/x-shellscript",
                                        "application/xml")):
            try:
                with open(path, "rb") as fh:
                    head = fh.read(16384)
                if b"\0" not in head:
                    self.text.setPlainText(head.decode("utf-8", "replace"))
                    self.text.show()
                    return
            except OSError:
                pass
        big = self.win.fsmodel.fileIcon(
            self.win.fsmodel.index(path)).pixmap(96, 96)
        if not big.isNull():
            self.image.setPixmap(big)

    def refresh_if(self, path: str):
        if self.isVisible() and path == self.path:
            self.show_path(path)


# ---------------------------------------------------------------------------
# undo
# ---------------------------------------------------------------------------

class UndoStack:
    """File-operation undo.  Each op is {'kind', 'label', ...payload}."""

    LIMIT = 100

    def __init__(self, win: "MainWindow"):
        self.win = win
        self.undo_ops: list[dict] = []
        self.redo_ops: list[dict] = []

    def record(self, op: dict):
        self.undo_ops.append(op)
        del self.undo_ops[:-self.LIMIT]
        self.redo_ops.clear()
        self.win.sync_undo_actions()

    def undo(self):
        if not self.undo_ops:
            return
        op = self.undo_ops.pop()
        try:
            self._apply(op, invert=True)
            self.redo_ops.append(op)
            self.win.status.showMessage(f"Undid: {op['label']}", 3000)
        except fileops.QuickFilesError as e:
            self.win.status.showMessage(f"Could not undo {op['label']}: {e}", 5000)
        self.win.sync_undo_actions()

    def redo(self):
        if not self.redo_ops:
            return
        op = self.redo_ops.pop()
        try:
            self._apply(op, invert=False)
            self.undo_ops.append(op)
            self.win.status.showMessage(f"Redid: {op['label']}", 3000)
        except fileops.QuickFilesError as e:
            self.win.status.showMessage(f"Could not redo {op['label']}: {e}", 5000)
        self.win.sync_undo_actions()

    def _apply(self, op: dict, invert: bool):
        kind = op["kind"]
        if kind == "rename":
            for old, new in (op["pairs"] if not invert else
                             [(b, a) for a, b in op["pairs"]]):
                fileops.move_one(old, new)
        elif kind == "copy":
            if invert:
                for _src, dst in op["pairs"]:
                    fileops.delete_one(dst)
                self._restore_replaced(op)
            else:
                self._redo_replace(op)
                for src, dst in op["pairs"]:
                    fileops.copy_one(src, dst)
        elif kind == "move":
            if invert:
                for src, dst in op["pairs"]:
                    fileops.move_one(dst, src)
                self._restore_replaced(op)
            else:
                self._redo_replace(op)
                for src, dst in op["pairs"]:
                    fileops.move_one(src, dst)
        elif kind == "trash":
            if invert:
                for entry in op["entries"]:
                    fileops.restore_trashed(entry["trashed"])
            else:
                origs = [e["orig"] for e in op["entries"]]
                fileops.trash(origs)
                op["entries"] = self.win.locate_trashed(origs)
        elif kind == "restore":
            if invert:
                origs = list(op["restored"])
                fileops.trash(origs)
                op["trash_entries"] = self.win.locate_trashed(origs)
            else:
                for e in op.get("trash_entries", []):
                    fileops.restore_trashed(e["trashed"])
        elif kind == "create":
            if invert:
                for p in op["paths"]:
                    if os.path.isdir(p) and not os.path.islink(p):
                        if os.listdir(p):
                            raise fileops.QuickFilesError(
                                f"{os.path.basename(p)} is not empty")
                        os.rmdir(p)
                    elif os.path.isfile(p) and os.path.getsize(p) == 0:
                        os.unlink(p)
                    elif os.path.islink(p):
                        os.unlink(p)
                    elif os.path.exists(p):
                        raise fileops.QuickFilesError(
                            f"{os.path.basename(p)} was modified")
            else:
                for p in op["paths"]:
                    tpl = op.get("template")
                    if op.get("dir"):
                        os.makedirs(p, exist_ok=True)
                    elif op.get("link_target"):
                        os.symlink(op["link_target"], p)
                    elif tpl and os.path.exists(tpl):
                        fileops.copy_one(tpl, p)
                    else:
                        open(p, "a").close()

    def _restore_replaced(self, op: dict):
        for e in op.get("replaced", []):
            fileops.restore_trashed(e["trashed"])

    def _redo_replace(self, op: dict):
        if op.get("replaced"):
            origs = [e["orig"] for e in op["replaced"]]
            fileops.trash(origs)
            op["replaced"] = self.win.locate_trashed(origs)


# ---------------------------------------------------------------------------
# main window
# ---------------------------------------------------------------------------

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = guiconfig.load()
        self.setWindowTitle(APP_TITLE)
        self.resize(*self.cfg.get("window", [1100, 700]))
        self.icon_edge = int(self.cfg.get("icon_size", 96))
        self._transfer = None
        # Lists, not single slots.  A second copy started while the first is
        # still running used to overwrite the only reference to the first
        # worker; concurrent transfers each need to stay alive and keep their
        # own progress window.
        self._transfers: list = []
        self._scans: list = []
        self._archiver = None
        self._mounters: list = []
        self._bg_indexer = None
        self._search_worker: SearchWorker | None = None
        self._search_hits: list = []
        self._search_root = ""
        self._search_summary = ""
        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.timeout.connect(lambda: self._run_search(live=True))
        self._closed_tabs: list[str] = []
        self._tab_loading = False
        self.undo_stack = UndoStack(self)
        self.app_index: apps.AppIndex | None = None    # built lazily

        self._glyphed: list = []          # (QAction|QToolButton, glyph kind)

        self.thumbs = ThumbnailProvider(self)
        self.thumbs.ready.connect(self._thumb_ready)

        # ---- model ---------------------------------------------------------
        self.fsmodel = QFileSystemModel(self)
        self.fsmodel.setReadOnly(False)
        # QFileSystemModel populates a directory ASYNCHRONOUSLY: rowCount at
        # navigate() time is 0, which the status bar dutifully reported
        # ("0 items" under twelve visible thumbnails, hardware box). Re-count
        # when the model says the directory is actually in.
        self.fsmodel.directoryLoaded.connect(lambda _: self._update_status())
        self._apply_hidden_filter()
        self.fsmodel.setRootPath("")

        self.proxy = FsProxy(self.fsmodel, self)
        self.proxy.folders_first = bool(self.cfg.get("folders_first", True))

        # ---- widgets -------------------------------------------------------
        self._build_tabbar()
        self._build_toolbar()
        self._build_views()
        self._build_sidebar()
        self._build_preview()
        self._build_menu()
        self._build_statusbar()
        self._build_shortcuts()

        split = QSplitter(self)
        split.addWidget(self.side_split)
        split.addWidget(self.view_stack)
        split.addWidget(self.preview)
        split.setStretchFactor(1, 1)
        split.setSizes([int(self.cfg.get("sidebar_width", 180)), 800,
                        260 if self.cfg.get("preview_pane") else 0])
        split.splitterMoved.connect(
            lambda: self._save_cfg(sidebar_width=split.sizes()[0]))
        self.main_split = split
        self.preview.setVisible(bool(self.cfg.get("preview_pane")))

        central = QWidget(self)
        v = QVBoxLayout(central)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.tabrow)
        v.addWidget(split, 1)
        self.setCentralWidget(central)

        start = self.cfg.get("last_dir") or os.path.expanduser("~")
        if not os.path.isdir(start):
            start = os.path.expanduser("~")
        self._add_tab(start)
        self._set_view_mode(self.cfg.get("view_mode", "details"), save=False)
        col = int(self.cfg.get("sort_column", 0))
        desc = bool(self.cfg.get("sort_desc", False))
        self.details.sortByColumn(col, Qt.DescendingOrder if desc else Qt.AscendingOrder)
        self._apply_column_visibility()
        self.sync_undo_actions()
        # Tree ON by default (owner, 2026-08-19) means it must also be USEFUL
        # at startup: _toggle_tree reveals the current folder, but restoring
        # visibility from config never went through it, so the pane opened
        # rooted at "/" with nothing expanded and the user's own location
        # nowhere in sight. Deferred, because QFileSystemModel populates
        # asynchronously — index() for the start directory is not valid until
        # its parents have loaded, and _reveal_in_tree simply does nothing on
        # an invalid index.
        if bool(self.cfg.get("show_tree", True)):
            QTimer.singleShot(300, self._reveal_in_tree)
        # Explorer's "reconnect at sign-in", after the window is up
        QTimer.singleShot(2000, self._reconnect_saved)
        # background name-index rebuild when stale (the search service)
        QTimer.singleShot(5000, self._index_if_stale)

    # ---- construction ------------------------------------------------------

    def _build_tabbar(self):
        self.tabbar = QTabBar(self)
        self.tabbar.setMovable(True)
        self.tabbar.setTabsClosable(True)
        self.tabbar.setExpanding(False)
        self.tabbar.setDocumentMode(True)
        self.tabbar.setElideMode(Qt.ElideRight)
        self.tabbar.currentChanged.connect(self._tab_changed)
        self.tabbar.tabCloseRequested.connect(self._close_tab)
        self.tabbar.installEventFilter(self)           # middle-click close
        newtab = QToolButton(self)
        newtab.setText("+")
        newtab.setAutoRaise(True)
        newtab.setToolTip("New tab  (Ctrl+T)")
        newtab.clicked.connect(self.new_tab)
        self.tabrow = QWidget(self)
        h = QHBoxLayout(self.tabrow)
        h.setContentsMargins(2, 2, 2, 0)
        h.setSpacing(2)
        h.addWidget(self.tabbar)
        h.addWidget(newtab)
        h.addStretch(1)

    def _build_toolbar(self):
        tb = QToolBar("Navigation", self)
        tb.setMovable(False)
        tb.setIconSize(QSize(18, 18))
        self.addToolBar(tb)

        self.act_back = tb.addAction("Back", self.go_back)
        self.act_back.setShortcut(QKeySequence.Back)
        self._glyph(self.act_back, "back")
        self.act_fwd = tb.addAction("Forward", self.go_forward)
        self.act_fwd.setShortcut(QKeySequence.Forward)
        self._glyph(self.act_fwd, "forward")
        self.act_up = tb.addAction("Up", self.go_up)
        self.act_up.setShortcut("Alt+Up")
        self._glyph(self.act_up, "up")

        # address area: breadcrumbs <-> line edit, stacked
        self.crumbs = Breadcrumbs(self)
        self.crumbs.navigate.connect(lambda p: self.navigate(p, record=True))
        self.crumbs.edit_requested.connect(self._edit_path)
        self.path_edit = QLineEdit(self)
        self.path_edit.returnPressed.connect(self._path_entered)
        self.path_edit.installEventFilter(self)
        comp_model = QFileSystemModel(self.path_edit)
        comp_model.setFilter(QDir.AllDirs | QDir.NoDotAndDotDot | QDir.Hidden)
        comp_model.setRootPath("")
        comp = QCompleter(comp_model, self.path_edit)
        comp.setCompletionMode(QCompleter.PopupCompletion)
        comp.setCaseSensitivity(Qt.CaseInsensitive)
        self.path_edit.setCompleter(comp)
        self.addr_stack = QStackedWidget(self)
        self.addr_stack.addWidget(self.crumbs)
        self.addr_stack.addWidget(self.path_edit)
        self.addr_stack.setSizePolicy(self.crumbs.sizePolicy().Expanding,
                                      self.crumbs.sizePolicy().Preferred)
        tb.addWidget(self.addr_stack)

        # recent-locations dropdown (Explorer's address-bar history arrow)
        recent_btn = QToolButton(self)
        recent_btn.setArrowType(Qt.DownArrow)
        recent_btn.setAutoRaise(True)
        recent_btn.setToolTip("Recent locations")
        recent_btn.setPopupMode(QToolButton.InstantPopup)
        rm = QMenu(recent_btn)
        rm.aboutToShow.connect(lambda: self._fill_recent_menu(rm))
        recent_btn.setMenu(rm)
        tb.addWidget(recent_btn)

        tb.addSeparator()

        # one-click file operations (Explorer's command bar)
        self.act_newfolder = tb.addAction("New Folder", self.new_folder)
        self.act_cut = tb.addAction("Cut", lambda: self._clip(cut=True))
        self.act_copy = tb.addAction("Copy", lambda: self._clip(cut=False))
        self.act_paste = tb.addAction("Paste", self.paste)
        self.act_rename = tb.addAction("Rename", self.rename_selected)
        self.act_delete = tb.addAction("Delete", self.delete_selected)
        for a, kind in ((self.act_newfolder, "folder-new"),
                        (self.act_cut, "cut"), (self.act_copy, "copy"),
                        (self.act_paste, "paste"), (self.act_rename, "rename"),
                        (self.act_delete, "delete")):
            self._glyph(a, kind)

        tb.addSeparator()

        # sort dropdown
        sort_btn = QToolButton(self)
        self._glyph(sort_btn, "sort")
        sort_btn.setAutoRaise(True)
        sort_btn.setToolTip("Sort by")
        sort_btn.setPopupMode(QToolButton.InstantPopup)
        sort_btn.setStyleSheet("QToolButton::menu-indicator { image: none; }")
        sm = QMenu(sort_btn)
        sm.aboutToShow.connect(lambda: self._fill_sort_menu(sm))
        sort_btn.setMenu(sm)
        tb.addWidget(sort_btn)

        # one-click view-mode switcher (readily available, not menu-only)
        self.view_tb_acts = {}
        vgrp = QActionGroup(self)
        for mode, label in (("details", "Details view  (Ctrl+1)"),
                            ("list", "List view  (Ctrl+2)"),
                            ("tiles", "Tiles view  (Ctrl+3)"),
                            ("icons", "Icons view  (Ctrl+4)")):
            a = QAction(label, self)
            a.setCheckable(True)
            a.triggered.connect(lambda _, md=mode: self._set_view_mode(md))
            self._glyph(a, mode)
            vgrp.addAction(a)
            tb.addAction(a)
            self.view_tb_acts[mode] = a

        self.filter_edit = QLineEdit(self)
        self.filter_edit.setPlaceholderText("Filter  (Ctrl+F)")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setFixedWidth(170)
        self.filter_edit.textChanged.connect(self._filter_changed)
        tb.addWidget(self.filter_edit)

        # Search sits beside the filter and is always visible: the two answer
        # different questions ("narrow what I'm looking at" vs "find it
        # anywhere below here") and a user should not have to know which
        # dialog to open to get the second one.
        self.search_edit = QLineEdit(self)
        self.search_edit.setPlaceholderText("Search subfolders…")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setFixedWidth(190)
        self.search_edit.textChanged.connect(self._search_changed)
        self.search_edit.returnPressed.connect(lambda: self._run_search(live=True))
        self.search_edit.installEventFilter(self)
        tb.addWidget(self.search_edit)

    def _build_views(self):
        # Details ------------------------------------------------------------
        self.details = QTreeView(self)
        self.details.setModel(self.proxy)
        self.details.setRootIsDecorated(False)
        self.details.setItemsExpandable(False)
        self.details.setExpandsOnDoubleClick(False)
        self.details.setSortingEnabled(True)
        self.details.setUniformRowHeights(True)
        self.details.setAlternatingRowColors(True)
        self.details.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.details.setEditTriggers(QAbstractItemView.SelectedClicked
                                     | QAbstractItemView.EditKeyPressed)
        self.details.setDragDropMode(QAbstractItemView.DragDrop)
        self.details.setDefaultDropAction(Qt.MoveAction)
        self.details.setItemDelegate(DetailsThumbDelegate(self))
        hdr = self.details.header()
        hdr.setStretchLastSection(False)
        # Explorer-like defaults: Name is a normal, resizable column (a
        # Stretch mode made it swallow all spare width -- field feedback),
        # and user-dragged widths persist.
        widths = self.cfg.get("column_widths") or [300, 90, 130, 150]
        for col in range(4):
            hdr.setSectionResizeMode(col, hdr.Interactive)
            if col < len(widths):
                hdr.resizeSection(col, int(widths[col]))
        # bound methods, NOT lambdas: PyQt calling a lambda off these header
        # signals segfaulted (see the 1.1.0 field notes)
        self._auto_sizing = False        # guards programmatic column resizes
        hdr.sectionResized.connect(self._on_columns_resized)
        hdr.sortIndicatorChanged.connect(self._on_sort_indicator)
        self.details.viewport().installEventFilter(self)   # window-resize fit
        hdr.setContextMenuPolicy(Qt.CustomContextMenu)
        hdr.customContextMenuRequested.connect(self._header_menu)

        # List ---------------------------------------------------------------
        self.listv = QListView(self)
        self.listv.setModel(self.proxy)
        self.listv.setViewMode(QListView.ListMode)
        self.listv.setFlow(QListView.TopToBottom)
        self.listv.setWrapping(True)
        self.listv.setResizeMode(QListView.Adjust)
        self.listv.setUniformItemSizes(True)
        self.listv.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.listv.setEditTriggers(QAbstractItemView.SelectedClicked
                                   | QAbstractItemView.EditKeyPressed)
        self.listv.setDragDropMode(QAbstractItemView.DragDrop)
        self.listv.setDefaultDropAction(Qt.MoveAction)
        self.listv.setItemDelegate(DetailsThumbDelegate(self))

        # Tiles --------------------------------------------------------------
        self.tiles = QListView(self)
        self.tiles.setModel(self.proxy)
        self.tiles.setViewMode(QListView.IconMode)
        self.tiles.setResizeMode(QListView.Adjust)
        self.tiles.setMovement(QListView.Static)
        self.tiles.setUniformItemSizes(True)
        self.tiles.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.tiles.setEditTriggers(QAbstractItemView.SelectedClicked
                                   | QAbstractItemView.EditKeyPressed)
        self.tiles.setDragDropMode(QAbstractItemView.DragDrop)
        self.tiles.setDefaultDropAction(Qt.MoveAction)
        self.tiles.setItemDelegate(TileDelegate(self))
        self.tiles.setGridSize(QSize(TileDelegate.TILE.width() + 8,
                                     TileDelegate.TILE.height() + 6))
        self.tiles.setSpacing(4)

        # Icons --------------------------------------------------------------
        self.icons = QListView(self)
        self.icons.setModel(self.proxy)
        self.icons.setViewMode(QListView.IconMode)
        self.icons.setResizeMode(QListView.Adjust)
        self.icons.setMovement(QListView.Static)
        self.icons.setUniformItemSizes(True)
        self.icons.setWordWrap(True)
        self.icons.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.icons.setEditTriggers(QAbstractItemView.SelectedClicked
                                   | QAbstractItemView.EditKeyPressed)
        self.icons.setDragDropMode(QAbstractItemView.DragDrop)
        self.icons.setDefaultDropAction(Qt.MoveAction)
        self.icons.setItemDelegate(ThumbDelegate(self))
        self._apply_icon_edge()

        self.stack = QStackedWidget(self)
        for v in (self.details, self.listv, self.tiles, self.icons):
            self.stack.addWidget(v)
            v.activated.connect(self._activate_index)
            v.setContextMenuPolicy(Qt.CustomContextMenu)
            v.customContextMenuRequested.connect(self._context_menu)
            v.selectionModel().selectionChanged.connect(self._selection_changed)
            v.viewport().installEventFilter(self)   # Ctrl+wheel, middle-click

        # Search results ------------------------------------------------------
        # Results render in the main view rather than a window of their own, so
        # finding a file and working with it are the same place. The browse
        # views stay bound to the QFileSystemModel proxy and cannot show hits
        # from many folders at once, so results get their own view -- kept OUT
        # of self.stack, because _view()/current_dir() read that stack's current
        # widget and must keep answering about the folder being browsed.
        self.results_view = QTreeView(self)
        self.results_model = QStandardItemModel(self)
        self.results_view.setModel(self.results_model)
        self.results_view.setUniformRowHeights(True)
        self.results_view.setAlternatingRowColors(True)
        self.results_view.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.results_view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.results_view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.results_view.customContextMenuRequested.connect(self._results_menu)
        self.results_view.activated.connect(self._activate_result)

        self.view_stack = QStackedWidget(self)
        self.view_stack.addWidget(self.stack)
        self.view_stack.addWidget(self.results_view)

    def _build_sidebar(self):
        self.sidebar = QListWidget(self)
        self.sidebar.setFrameShape(QFrame.NoFrame)
        self.sidebar.setIconSize(QSize(16, 16))
        self.sidebar.itemActivated.connect(self._sidebar_go)
        self.sidebar.itemClicked.connect(self._sidebar_go)
        self.sidebar.setContextMenuPolicy(Qt.CustomContextMenu)
        self.sidebar.customContextMenuRequested.connect(self._sidebar_menu)
        self._fill_sidebar()

        # folder tree (Explorer's navigation pane)
        self.tree_model = QFileSystemModel(self)
        self.tree_model.setFilter(QDir.AllDirs | QDir.NoDotAndDotDot)
        self.tree_model.setRootPath("/")
        self.tree = QTreeView(self)
        self.tree.setModel(self.tree_model)
        self.tree.setRootIndex(self.tree_model.index("/"))
        for c in (1, 2, 3):
            self.tree.hideColumn(c)
        self.tree.setHeaderHidden(True)
        self.tree.setFrameShape(QFrame.NoFrame)
        self.tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tree.clicked.connect(self._tree_go)

        self.side_split = QSplitter(Qt.Vertical, self)
        self.side_split.addWidget(self.sidebar)
        self.side_split.addWidget(self.tree)
        self.side_split.setStretchFactor(0, 0)
        self.side_split.setStretchFactor(1, 1)
        self.tree.setVisible(bool(self.cfg.get("show_tree", True)))

    def _build_preview(self):
        self.preview = PreviewPane(self)
        self.thumbs.ready.connect(self.preview.refresh_if)

    def _fill_sidebar(self):
        self.sidebar.clear()

        def header(text):
            it = QListWidgetItem(text)
            it.setFlags(Qt.NoItemFlags)
            f = it.font()
            f.setPointSizeF(f.pointSizeF() * 0.85)
            f.setBold(True)
            it.setFont(f)
            it.setForeground(self.palette().color(QPalette.PlaceholderText))
            self.sidebar.addItem(it)

        def entry(pl: places.Place, pinned=False):
            it = QListWidgetItem(QIcon.fromTheme(pl.icon), pl.label)
            it.setData(Qt.UserRole, pl.path)
            it.setData(Qt.UserRole + 1, "pin" if pinned else pl.kind)
            it.setToolTip(pl.path)
            self.sidebar.addItem(it)

        pinned = [p for p in self.cfg.get("pinned", []) if os.path.isdir(p)]
        if pinned:
            header("Pinned")
            for p in pinned:
                entry(places.Place(os.path.basename(p.rstrip("/")) or p, p,
                                   "folder-bookmark", "pin"), pinned=True)
        header("Places")
        for pl in places.standard_places():
            entry(pl)
        vols = places.mounted_volumes()
        fixed = [p for p in vols if p.kind == "device"]
        usb = [p for p in vols if p.kind == "usb"]
        if fixed:
            header("Devices")
            for pl in fixed:
                entry(pl)
        if usb:
            header("USB / Removable")
            for pl in usb:
                entry(pl)
        # network: live SMB mounts + saved-but-disconnected drives
        mounts = netmounts.current_mounts()
        mounted_urls = {m.url for m in mounts}
        saved = self.cfg.get("network_drives", [])
        offline = [d for d in saved
                   if f"smb://{d['server']}/{d['share']}" not in mounted_urls]
        if mounts or offline:
            header("Network")
            for m in mounts:
                it = QListWidgetItem(QIcon.fromTheme("folder-remote"), m.label)
                it.setData(Qt.UserRole, m.path)
                it.setData(Qt.UserRole + 1, "net")
                it.setData(Qt.UserRole + 2, m)
                it.setToolTip(m.url)
                self.sidebar.addItem(it)
            for d in offline:
                it = QListWidgetItem(
                    QIcon.fromTheme("network-disconnect", QIcon.fromTheme("folder-remote")),
                    f"{d['share']} on {d['server']}  (disconnected)")
                it.setData(Qt.UserRole, "")
                it.setData(Qt.UserRole + 1, "net-off")
                it.setData(Qt.UserRole + 2, d)
                it.setToolTip(f"smb://{d['server']}/{d['share']} — click to reconnect")
                self.sidebar.addItem(it)
        header("")
        entry(places.trash_place())

    def _build_menu(self):
        m = self.menuBar()

        filem = m.addMenu("&File")
        filem.addAction("New &Tab", self.new_tab, "Ctrl+T")
        filem.addAction("New &Window", self.new_window, "Ctrl+N")
        filem.addSeparator()
        filem.addAction("New &Folder", self.new_folder, "Ctrl+Shift+N")
        filem.addAction("New Te&xt File", self.new_file)
        filem.addSeparator()
        filem.addAction("Open &Terminal Here", self.open_terminal, "Shift+F4")
        filem.addSeparator()
        filem.addAction("&Map Network Drive…", self.map_network_drive)
        filem.addSeparator()
        filem.addAction("&Empty Trash…", self.empty_trash)
        filem.addSeparator()
        filem.addAction("&Properties", self.show_properties, "Alt+Return")
        filem.addSeparator()
        filem.addAction("Close Ta&b", self.close_current_tab, "Ctrl+W")
        filem.addAction("&Close Window", self.close, QKeySequence.Quit)

        editm = m.addMenu("&Edit")
        self.act_undo = editm.addAction("&Undo", self.undo, QKeySequence.Undo)
        self.act_redo = editm.addAction("&Redo", self.redo, "Ctrl+Y")
        editm.addSeparator()
        editm.addAction("Cu&t", lambda: self._clip(cut=True), QKeySequence.Cut)
        editm.addAction("&Copy", lambda: self._clip(cut=False), QKeySequence.Copy)
        editm.addAction("&Paste", self.paste, QKeySequence.Paste)
        editm.addAction("Copy as Pat&h", self.copy_as_path, "Ctrl+Shift+C")
        editm.addAction("Paste Shortc&ut", self.paste_shortcut)
        editm.addSeparator()
        editm.addAction("Select &All", self._select_all, QKeySequence.SelectAll)
        editm.addAction("&Invert Selection", self._invert_selection)
        editm.addSeparator()
        editm.addAction("&Rename", self.rename_selected, "F2")
        editm.addAction("&Delete", self.delete_selected, "Delete")
        editm.addAction("Delete Per&manently", lambda: self.delete_selected(permanent=True),
                        "Shift+Delete")
        editm.addSeparator()
        editm.addAction("&Search…", self.open_search, "Ctrl+Shift+F")

        self.viewm = m.addMenu("&View")
        grp = QActionGroup(self)
        self.view_acts = {}
        for label, mode, key in (("&Details", "details", "Ctrl+1"),
                                 ("&List", "list", "Ctrl+2"),
                                 ("&Tiles", "tiles", "Ctrl+3"),
                                 ("&Icons", "icons", "Ctrl+4")):
            a = QAction(label, self, checkable=True)
            a.setShortcut(key)
            a.triggered.connect(lambda _, md=mode: self._set_view_mode(md))
            grp.addAction(a)
            self.viewm.addAction(a)
            self.view_acts[mode] = a
        self.viewm.addSeparator()
        szm = self.viewm.addMenu("Icon &Size")
        self.size_acts = {}
        sgrp = QActionGroup(self)
        for i, (label, edge) in enumerate(ICON_SIZES):
            a = QAction(label, self, checkable=True)
            # Explorer: Ctrl+Shift+1 = Extra large ... Ctrl+Shift+4 = Small
            a.setShortcut(f"Ctrl+Shift+{len(ICON_SIZES) - i}")
            a.triggered.connect(lambda _, e=edge: self._icon_size_shortcut(e))
            sgrp.addAction(a)
            szm.addAction(a)
            self.size_acts[edge] = a
        self.viewm.addSeparator()
        self.act_hidden = QAction("Show &Hidden Files", self, checkable=True)
        self.act_hidden.setShortcut("Ctrl+H")
        self.act_hidden.setChecked(bool(self.cfg.get("show_hidden", False)))
        self.act_hidden.triggered.connect(self._toggle_hidden)
        self.viewm.addAction(self.act_hidden)
        self.act_folders_first = QAction("&Folders First", self, checkable=True)
        self.act_folders_first.setChecked(self.proxy.folders_first)
        self.act_folders_first.triggered.connect(self._toggle_folders_first)
        self.viewm.addAction(self.act_folders_first)
        self.viewm.addSeparator()
        self.act_tree = QAction("&Navigation Tree", self, checkable=True)
        self.act_tree.setChecked(bool(self.cfg.get("show_tree", True)))
        self.act_tree.triggered.connect(self._toggle_tree)
        self.viewm.addAction(self.act_tree)
        self.act_preview = QAction("Pre&view Pane", self, checkable=True)
        self.act_preview.setShortcut("Alt+P")
        self.act_preview.setChecked(bool(self.cfg.get("preview_pane", False)))
        self.act_preview.triggered.connect(self._toggle_preview)
        self.viewm.addAction(self.act_preview)
        self.viewm.addSeparator()
        thm = self.viewm.addMenu("&Theme")
        tgrp = QActionGroup(self)
        for label, val in (("&System", "system"), ("&Light", "light"), ("&Dark", "dark")):
            a = QAction(label, self, checkable=True)
            a.setChecked(self.cfg.get("theme", "system") == val)
            a.triggered.connect(lambda _, v=val: self._set_theme(v))
            tgrp.addAction(a)
            thm.addAction(a)
        self.viewm.addSeparator()
        self.act_fullscreen = QAction("F&ull Screen", self, checkable=True)
        self.act_fullscreen.setShortcut("F11")
        self.act_fullscreen.triggered.connect(self._toggle_fullscreen)
        self.viewm.addAction(self.act_fullscreen)
        self.viewm.addAction("&Refresh", self.refresh, "F5")

        gom = m.addMenu("&Go")
        gom.addAction("&Home", lambda: self.navigate(os.path.expanduser("~"), record=True),
                      "Alt+Home")
        gom.addAction("&Up", self.go_up)
        gom.addAction("&Back", self.go_back)
        gom.addAction("&Forward", self.go_forward)
        gom.addSeparator()
        gom.addAction("Edit &Path", self._edit_path, "Ctrl+L")
        gom.addAction("&Filter", self.filter_edit.setFocus, "Ctrl+F")
        gom.addAction("&Search", self.focus_search, "Ctrl+Shift+F")
        gom.addSeparator()
        gom.addAction("Reopen Closed &Tab", self.reopen_tab, "Ctrl+Shift+T")

        helpm = m.addMenu("&Help")
        helpm.addAction("&Keyboard Shortcuts", self._shortcut_help)
        helpm.addAction("&About Quick Files", self._about)

    def _build_statusbar(self):
        self.status = self.statusBar()
        self.status.setSizeGripEnabled(True)
        # Explorer's bottom-right quick toggles: details / large icons
        b1 = QToolButton(self)
        self._glyph(b1, "details")
        b1.setAutoRaise(True)
        b1.setToolTip("Details view")
        b1.clicked.connect(lambda: self._set_view_mode("details"))
        b2 = QToolButton(self)
        self._glyph(b2, "icons")
        b2.setAutoRaise(True)
        b2.setToolTip("Large icons")
        b2.clicked.connect(lambda: self._icon_size_shortcut(160))
        self.status.addPermanentWidget(b1)
        self.status.addPermanentWidget(b2)

    def _build_shortcuts(self):
        for keys, fn in (
                ("Alt+D", self._edit_path),
                ("F4", self._edit_path),
                ("Ctrl+E", self.filter_edit.setFocus),
                ("F3", self.open_search),
                ("Ctrl+D", self.delete_selected),
                ("F6", self._cycle_focus),
                ("Ctrl+Tab", lambda: self._step_tab(1)),
                ("Ctrl+Shift+Tab", lambda: self._step_tab(-1)),
                ("Shift+F10", self._menu_at_current),
                ("Ctrl+Shift+E", self._reveal_in_tree),
                ("Ctrl+Shift+Z", self.redo),
                ("Ctrl++", self._fit_columns),
        ):
            QShortcut(QKeySequence(keys), self, activated=fn)
        # Explorer's Ctrl+Shift+5/6/7: list / details / tiles
        QShortcut(QKeySequence("Ctrl+Shift+5"), self,
                  activated=lambda: self._set_view_mode("list"))
        QShortcut(QKeySequence("Ctrl+Shift+6"), self,
                  activated=lambda: self._set_view_mode("details"))
        QShortcut(QKeySequence("Ctrl+Shift+7"), self,
                  activated=lambda: self._set_view_mode("tiles"))

    # ---- tabs --------------------------------------------------------------

    def _td(self) -> dict:
        d = self.tabbar.tabData(self.tabbar.currentIndex())
        return d if isinstance(d, dict) else {"path": os.path.expanduser("~"),
                                              "history": [], "pos": -1}

    def _add_tab(self, path: str, switch: bool = True):
        self._tab_loading = True
        i = self.tabbar.addTab(os.path.basename(path.rstrip("/")) or "/")
        self.tabbar.setTabData(i, {"path": path, "history": [path], "pos": 0})
        self.tabbar.setTabToolTip(i, path)
        self._tab_loading = False
        if switch:
            if self.tabbar.currentIndex() == i:
                self._tab_changed(i)               # first tab: no signal fires
            else:
                self.tabbar.setCurrentIndex(i)

    def new_tab(self):
        self._add_tab(self.current_dir() or os.path.expanduser("~"))

    def new_window(self):
        subprocess.Popen([sys.executable, os.path.abspath(sys.argv[0]),
                          self.current_dir()],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def close_current_tab(self):
        self._close_tab(self.tabbar.currentIndex())

    def _close_tab(self, idx: int):
        if self.tabbar.count() <= 1:
            self.close()
            return
        d = self.tabbar.tabData(idx)
        if isinstance(d, dict):
            self._closed_tabs.append(d["path"])
            del self._closed_tabs[:-10]
        self.tabbar.removeTab(idx)

    def reopen_tab(self):
        if self._closed_tabs:
            self._add_tab(self._closed_tabs.pop())

    def _step_tab(self, step: int):
        n = self.tabbar.count()
        if n > 1:
            self.tabbar.setCurrentIndex((self.tabbar.currentIndex() + step) % n)

    def _tab_changed(self, idx: int):
        if self._tab_loading or idx < 0:
            return
        d = self.tabbar.tabData(idx)
        if isinstance(d, dict):
            self.navigate(d["path"], record=False)

    # ---- navigation --------------------------------------------------------

    def current_dir(self) -> str:
        return self.fsmodel.filePath(self.proxy.mapToSource(
            self._view().rootIndex()))

    def _view(self):
        return self.stack.currentWidget()

    def navigate(self, path: str, record: bool = False):
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            self.status.showMessage(f"Not a folder: {path}", 4000)
            return
        if self.searching or self.search_edit.text():
            # results belonged to the folder we are leaving
            self.search_edit.blockSignals(True)
            self.search_edit.clear()
            self.search_edit.blockSignals(False)
            self._exit_search()
        if not os.access(path, os.R_OK):
            self.status.showMessage(f"Permission denied: {path}", 4000)
            return
        td = self._td()
        if record:
            del td["history"][td["pos"] + 1:]
            if not td["history"] or td["history"][td["pos"]] != path:
                td["history"].append(path)
                td["pos"] = len(td["history"]) - 1
        td["path"] = path
        i = self.tabbar.currentIndex()
        self.tabbar.setTabData(i, td)
        self.tabbar.setTabText(i, os.path.basename(path.rstrip("/")) or "/")
        self.tabbar.setTabToolTip(i, path)

        src = self.fsmodel.setRootPath(path)
        self.proxy.filter_root = path
        idx = self.proxy.mapFromSource(src)
        for v in (self.details, self.listv, self.tiles, self.icons):
            v.setRootIndex(idx)
        self.crumbs.set_path(path)
        self.addr_stack.setCurrentWidget(self.crumbs)
        self.filter_edit.blockSignals(True)
        self.filter_edit.clear()
        self.filter_edit.blockSignals(False)
        self.proxy.setFilterFixedString("")
        self.setWindowTitle(f"{os.path.basename(path) or '/'} — {APP_TITLE}")
        self._nav_buttons()
        self._update_status()
        recent = [path] + [p for p in self.cfg.get("recent", []) if p != path]
        self._save_cfg(last_dir=path, recent=recent[:15])
        # highlight in sidebar
        for i in range(self.sidebar.count()):
            it = self.sidebar.item(i)
            self.sidebar.setCurrentItem(it if it.data(Qt.UserRole) == path else
                                        self.sidebar.currentItem())
        # sync the navigation tree (programmatic -> no clicked signal)
        if self.tree.isVisible():
            tidx = self.tree_model.index(path)
            if tidx.isValid():
                self.tree.setCurrentIndex(tidx)
                self.tree.scrollTo(tidx)
        if self.preview.isVisible():
            self.preview.show_path(None)

    def select_path(self, path: str):
        idx = self.proxy.mapFromSource(self.fsmodel.index(path))
        if idx.isValid():
            v = self._view()
            v.setCurrentIndex(idx)
            v.scrollTo(idx)

    def _nav_buttons(self):
        td = self._td()
        self.act_back.setEnabled(td["pos"] > 0)
        self.act_fwd.setEnabled(td["pos"] < len(td["history"]) - 1)
        self.act_up.setEnabled(self.current_dir() != "/")

    def go_back(self):
        td = self._td()
        if td["pos"] > 0:
            td["pos"] -= 1
            self.tabbar.setTabData(self.tabbar.currentIndex(), td)
            self.navigate(td["history"][td["pos"]])

    def go_forward(self):
        td = self._td()
        if td["pos"] < len(td["history"]) - 1:
            td["pos"] += 1
            self.tabbar.setTabData(self.tabbar.currentIndex(), td)
            self.navigate(td["history"][td["pos"]])

    def go_up(self):
        parent = os.path.dirname(self.current_dir().rstrip("/")) or "/"
        self.navigate(parent, record=True)

    def _sidebar_go(self, item: QListWidgetItem):
        if item.data(Qt.UserRole + 1) == "net-off":
            self._connect_drive(dict(item.data(Qt.UserRole + 2)))
            return
        p = item.data(Qt.UserRole)
        if p:
            os.makedirs(p, exist_ok=True) if "Trash" in item.text() else None
            self.navigate(p, record=True)

    def _tree_go(self, index: QModelIndex):
        p = self.tree_model.filePath(index)
        if p:
            self.navigate(p, record=True)

    def _reveal_in_tree(self):
        if not self.tree.isVisible():
            self.act_tree.setChecked(True)
            self._toggle_tree(True)
        tidx = self.tree_model.index(self.current_dir())
        if tidx.isValid():
            self.tree.expand(tidx)
            self.tree.setCurrentIndex(tidx)
            self.tree.scrollTo(tidx)

    def _edit_path(self):
        self.path_edit.setText(self.current_dir())
        self.addr_stack.setCurrentWidget(self.path_edit)
        self.path_edit.setFocus()
        self.path_edit.selectAll()

    def _path_entered(self):
        p = os.path.expanduser(self.path_edit.text().strip())
        self.addr_stack.setCurrentWidget(self.crumbs)
        if p:
            self.navigate(p, record=True)

    def _fill_recent_menu(self, menu: QMenu):
        menu.clear()
        entries = [p for p in self.cfg.get("recent", []) if os.path.isdir(p)]
        if not entries:
            menu.addAction("(no recent locations)").setEnabled(False)
        for p in entries:
            menu.addAction(p, lambda pp=p: self.navigate(pp, record=True))

    def _cycle_focus(self):
        ring = [w for w in (self.sidebar, self.tree, self._view())
                if w.isVisible()]
        try:
            i = next(i for i, w in enumerate(ring) if w.hasFocus())
            ring[(i + 1) % len(ring)].setFocus()
        except StopIteration:
            ring[-1].setFocus()

    def eventFilter(self, obj, ev):
        if (obj is getattr(self, "search_edit", None)
                and ev.type() == QEvent.KeyPress
                and ev.key() == Qt.Key_Escape):
            self.clear_search()
            self._view().setFocus()
            return True
        # NB: this filter is installed on path_edit during _build_toolbar,
        # BEFORE the views exist -- so every attribute below must be guarded
        # (the first events arrive mid-construction).
        if obj is getattr(self, "path_edit", None) and ev.type() == QEvent.KeyPress \
                and ev.key() == Qt.Key_Escape:
            self.addr_stack.setCurrentWidget(self.crumbs)
            return True
        # middle-click closes a tab
        if obj is getattr(self, "tabbar", None) \
                and ev.type() == QEvent.MouseButtonRelease \
                and ev.button() == Qt.MiddleButton:
            i = self.tabbar.tabAt(ev.pos())
            if i >= 0:
                self._close_tab(i)
                return True
        details = getattr(self, "details", None)
        if details is not None and obj is details.viewport() \
                and ev.type() == QEvent.Resize:
            self._auto_size_columns()      # columns track the window size
        views = tuple(getattr(self, n, None) for n in
                      ("details", "listv", "tiles", "icons"))
        vp_owner = next((v for v in views
                         if v is not None and obj is v.viewport()), None)
        if vp_owner is not None:
            if ev.type() == QEvent.Wheel and ev.modifiers() & Qt.ControlModifier:
                self._view_zoom(1 if ev.angleDelta().y() > 0 else -1)
                return True
            # middle-click a folder -> background tab (Explorer behaviour)
            if ev.type() == QEvent.MouseButtonRelease \
                    and ev.button() == Qt.MiddleButton:
                idx = vp_owner.indexAt(ev.pos())
                if idx.isValid():
                    p = self.fsmodel.filePath(self.proxy.mapToSource(
                        idx.sibling(idx.row(), 0)))
                    if os.path.isdir(p):
                        self._add_tab(p, switch=False)
                        return True
        return super().eventFilter(obj, ev)

    def keyPressEvent(self, ev):
        if ev.key() == Qt.Key_Backspace and not self._line_edit_focused():
            self.go_up()
            return
        if ev.key() == Qt.Key_Escape and not self._line_edit_focused():
            if self.searching or self.search_edit.text():
                self.clear_search()
            elif self.filter_edit.text():
                self.filter_edit.clear()
            else:
                self._view().clearSelection()
            return
        super().keyPressEvent(ev)

    @staticmethod
    def _line_edit_focused() -> bool:
        # inline-rename editors and the address/filter boxes are all
        # QLineEdits; window-level shortcuts (Delete, Ctrl+Z, Backspace...)
        # must NOT fire while one is being typed in.
        return isinstance(QApplication.focusWidget(), QLineEdit)

    # ---- views -------------------------------------------------------------

    def _set_view_mode(self, mode: str, save: bool = True):
        widget = {"details": self.details, "list": self.listv,
                  "tiles": self.tiles, "icons": self.icons}.get(mode, self.details)
        cur = self._view().rootIndex()
        self.stack.setCurrentWidget(widget)
        widget.setRootIndex(cur)
        self.view_acts[mode].setChecked(True)
        self.view_tb_acts[mode].setChecked(True)
        for e, a in self.size_acts.items():
            a.setChecked(e == self.icon_edge)
        if save:
            self._save_cfg(view_mode=mode)

    def _icon_size_shortcut(self, edge: int):
        """Ctrl+Shift+1..4 / menu: jump to Icons view at that size."""
        self._set_icon_edge(edge)
        self._set_view_mode("icons")

    def _view_zoom(self, direction: int):
        """Ctrl+wheel: cycle Explorer's view levels.
        details -> list -> tiles -> icons(48..256) going up."""
        seq: list[tuple[str, int]] = [("details", 0), ("list", 0), ("tiles", 0)]
        seq += [("icons", e) for _l, e in ICON_SIZES]
        mode = self.cfg.get("view_mode", "details")
        cur = (mode, self.icon_edge if mode == "icons" else 0)
        try:
            i = seq.index(cur)
        except ValueError:
            i = 0
        i = max(0, min(len(seq) - 1, i + direction))
        mode, edge = seq[i]
        if edge:
            self._set_icon_edge(edge)
        self._set_view_mode(mode)

    def _apply_icon_edge(self):
        e = self.icon_edge
        self.icons.setIconSize(QSize(e, e))
        self.icons.setGridSize(QSize(e + 32, e + 40))
        self.icons.setSpacing(6)

    def _set_icon_edge(self, edge: int):
        self.icon_edge = edge
        self._apply_icon_edge()
        for k, a in self.size_acts.items():
            a.setChecked(k == edge)
        self.thumbs.clear_memory()
        self.icons.viewport().update()
        self._save_cfg(icon_size=edge)

    def _thumb_ready(self, path: str):
        self._view().viewport().update()

    def _filter_changed(self, text: str):
        self.proxy.filter_root = self._td().get("path", "")
        self.proxy.setFilterFixedString(text)
        # Filtering re-maps the proxy, so the root index the views hold can go
        # stale -- re-anchor them or the pane shows nothing once the box is
        # cleared.
        self._reanchor_views()
        self._update_status()

    # ---- search (results render in the main view) --------------------------

    @property
    def searching(self) -> bool:
        return self.view_stack.currentWidget() is self.results_view

    def _search_changed(self, text: str):
        text = text.strip()
        if not text:
            self._exit_search()
            return
        # An indexed lookup is a single LIKE scan, so it can keep up with
        # typing; a live walk cannot, and firing one per keystroke on a large
        # tree would spawn a scan the next keystroke immediately cancels.
        if self._index_usable():
            self._run_search(live=False)
        else:
            self._search_timer.start(400)

    def _index_usable(self) -> bool:
        root = self.current_dir()
        return (not self.cfg.get("show_hidden")
                and searchindex.built_at() is not None
                and searchindex.covers(root))

    def _run_search(self, live: bool = True):
        self._stop_search()
        term = self.search_edit.text().strip()
        if not term:
            self._exit_search()
            return
        root = self.current_dir()
        self._search_root = root
        if self._index_usable():
            hits = searchindex.query(term, root)
            if hits or not live:
                self._show_results(hits, root, term, "indexed")
                return
            # Files created since the last index build are invisible to it, so
            # an empty indexed result is not proof of absence -- fall through
            # to the live walk rather than reporting "no matches".
        self._show_results([], root, term, "scanning")
        self._search_worker = SearchWorker(
            root, term, bool(self.cfg.get("show_hidden")), self)
        self._search_hits = []
        self._search_worker.found.connect(self._search_batch)
        self._search_worker.finished_search.connect(
            lambda n, r=root, t=term: self._search_done(r, t))
        self._search_worker.start()

    def _search_done(self, root: str, term: str):
        # drop the QThread reference; the search is over and a stale handle
        # would have _stop_search flagging a thread that already finished
        self._search_worker = None
        self._show_results(self._search_hits, root, term, "scanned")

    def _search_batch(self, paths: list):
        self._search_hits.extend(paths)
        # Progress on long walks, without re-grouping the tree on every batch.
        self._search_summary = f"Searching… {len(self._search_hits)} so far"
        self.status.showMessage(self._search_summary)

    def _stop_search(self):
        self._search_timer.stop()
        w = self._search_worker
        if w is not None:
            w.stopped = True
            self._search_worker = None

    def _show_results(self, paths: list, root: str, term: str, how: str):
        self.results_model.clear()
        self.results_model.setHorizontalHeaderLabels(
            ["Name", "Size", "Modified"])
        groups = searchindex.group_by_folder(paths, root)
        icons = QApplication.style()
        folder_icon = icons.standardIcon(QStyle.SP_DirIcon)
        file_icon = icons.standardIcon(QStyle.SP_FileIcon)
        rootitem = self.results_model.invisibleRootItem()
        for label, folder, entries in groups:
            head = QStandardItem(folder_icon, label)
            head.setData(folder, Qt.UserRole)
            head.setEditable(False)
            head.setToolTip(folder)
            f = head.font()
            f.setBold(True)
            head.setFont(f)
            rootitem.appendRow([head, QStandardItem(""), QStandardItem("")])
            for name, path, is_dir in entries:
                item = QStandardItem(folder_icon if is_dir else file_icon, name)
                item.setData(path, Qt.UserRole)
                item.setEditable(False)
                item.setToolTip(path)
                try:
                    st = os.stat(path)
                    size = "" if is_dir else fileops.human_size(st.st_size)
                    when = time.strftime("%Y-%m-%d %H:%M",
                                         time.localtime(st.st_mtime))
                except OSError:
                    size = when = ""
                cells = [QStandardItem(size), QStandardItem(when)]
                for c in cells:
                    c.setEditable(False)
                head.appendRow([item] + cells)
        self.view_stack.setCurrentWidget(self.results_view)
        self.results_view.expandAll()
        self.results_view.setColumnWidth(0, 320)
        n = len(paths)
        if how == "scanning":
            self._search_summary = f"Searching “{term}”…"
            self.status.showMessage(self._search_summary)
            return
        where = os.path.basename(root.rstrip("/")) or root
        note = {"indexed": "indexed", "scanned": "live scan"}.get(how, how)
        if n:
            self._search_summary = (
                f"{n} result{'s' if n != 1 else ''} for “{term}” in {where}"
                f"  ({note})" + ("  — first 5000 shown" if n >= 5000 else ""))
        else:
            self._search_summary = f"No matches for “{term}” in {where}  ({note})"
        self.status.showMessage(self._search_summary)

    def _exit_search(self):
        """Back to browsing the folder, leaving the view exactly as it was."""
        self._stop_search()
        self.results_model.clear()
        if self.view_stack.currentWidget() is not self.stack:
            self.view_stack.setCurrentWidget(self.stack)
        self._update_status()

    def clear_search(self):
        if self.search_edit.text():
            self.search_edit.clear()      # triggers _search_changed -> exit
        else:
            self._exit_search()

    def focus_search(self):
        self.search_edit.setFocus()
        self.search_edit.selectAll()

    def _result_path(self, index) -> str:
        return self.results_model.itemFromIndex(
            index.sibling(index.row(), 0)).data(Qt.UserRole) or ""

    def _activate_result(self, index):
        path = self._result_path(index)
        if not path:
            return
        if os.path.isdir(path):
            self.search_edit.clear()
            self.navigate(path, record=True)
        else:
            self._open_path(path)

    def _results_menu(self, pos):
        index = self.results_view.indexAt(pos)
        if not index.isValid():
            return
        path = self._result_path(index)
        if not path:
            return
        m = QMenu(self)
        m.addAction("&Open", lambda: self._activate_result(index))
        m.addAction("Open containing &folder", lambda: self._reveal_result(path))
        m.addSeparator()
        m.addAction("Copy &path", lambda: QApplication.clipboard().setText(path))
        m.exec_(self.results_view.viewport().mapToGlobal(pos))

    def _reveal_result(self, path: str):
        folder = path if os.path.isdir(path) else os.path.dirname(path)
        self.search_edit.clear()
        self.navigate(folder, record=True)
        if not os.path.isdir(path):
            self.select_path(path)

    def _reanchor_views(self):
        path = self._td().get("path", "")
        if not path:
            return
        idx = self.proxy.mapFromSource(self.fsmodel.index(path))
        if not idx.isValid():
            return
        for v in (self.details, self.listv, self.tiles, self.icons):
            try:
                if v.rootIndex() != idx:
                    v.setRootIndex(idx)
            except RuntimeError:
                pass

    def _toggle_hidden(self, checked: bool):
        self.cfg["show_hidden"] = bool(checked)
        self._apply_hidden_filter()
        self._save_cfg(show_hidden=bool(checked))

    def _apply_hidden_filter(self):
        f = QDir.AllEntries | QDir.NoDotAndDotDot | QDir.System
        if guiconfig.load().get("show_hidden") if not hasattr(self, "cfg") \
                else self.cfg.get("show_hidden"):
            f |= QDir.Hidden
        self.fsmodel.setFilter(f)
        tm = getattr(self, "tree_model", None)
        if tm is not None:
            tf = QDir.AllDirs | QDir.NoDotAndDotDot
            if self.cfg.get("show_hidden"):
                tf |= QDir.Hidden
            tm.setFilter(tf)

    def _toggle_folders_first(self, checked: bool):
        self.proxy.folders_first = bool(checked)
        self.proxy.invalidate()
        self._save_cfg(folders_first=bool(checked))

    def _toggle_tree(self, checked: bool):
        self.tree.setVisible(bool(checked))
        self._save_cfg(show_tree=bool(checked))
        if checked:
            self._reveal_in_tree()

    def _toggle_preview(self, checked: bool):
        self.preview.setVisible(bool(checked))
        self._save_cfg(preview_pane=bool(checked))
        if checked:
            sizes = self.main_split.sizes()
            if sizes[-1] < 100:
                sizes[-1] = 260
                sizes[1] = max(200, sizes[1] - 260)
                self.main_split.setSizes(sizes)
            sel = self.selected_paths()
            self.preview.show_path(sel[0] if len(sel) == 1 else None)

    def _toggle_fullscreen(self, checked: bool):
        self.showFullScreen() if checked else self.showNormal()

    def _glyph(self, target, kind: str):
        """Set a palette-coloured glyph icon and remember it for re-tinting
        when the theme flips (dark icons on a dark background are the #1
        'invisible chrome' failure)."""
        target.setIcon(glyph_icon(kind, self.palette().color(QPalette.WindowText)))
        self._glyphed.append((target, kind))

    def _retint_glyphs(self):
        color = self.palette().color(QPalette.WindowText)
        for target, kind in self._glyphed:
            target.setIcon(glyph_icon(kind, color))

    def changeEvent(self, ev):
        if ev.type() == QEvent.PaletteChange:
            self._retint_glyphs()
        super().changeEvent(ev)

    def _set_theme(self, val: str):
        self._save_cfg(theme=val)
        apply_theme(QApplication.instance(), val)
        # the palette swap has landed by now; recolour the chrome glyphs and
        # rebuild the sidebar (its section headers bake in the palette colour)
        QTimer.singleShot(0, self._retint_glyphs)
        QTimer.singleShot(0, self._fill_sidebar)

    def refresh(self):
        cur = self.current_dir()
        self.fsmodel.setRootPath("")
        self.fsmodel.setRootPath(cur)
        self._fill_sidebar()
        self.navigate(cur)

    def _header_menu(self, pos: QPoint):
        menu = QMenu(self)
        hidden = set(self.cfg.get("columns_hidden", []))
        for col, label in ((1, "Size"), (2, "Type"), (3, "Date modified")):
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(col not in hidden)
            a.triggered.connect(lambda on, c=col: self._toggle_column(c, on))
        menu.addSeparator()
        menu.addAction("Si&ze All Columns to Fit", self._fit_columns)
        menu.exec_(self.details.header().mapToGlobal(pos))

    def _on_columns_resized(self, *_):
        if self._auto_sizing:
            return                 # keep the USER's ratios as the source
        hdr = self.details.header()
        self._save_cfg(column_widths=[hdr.sectionSize(c) for c in range(4)])

    def _auto_size_columns(self):
        """Scale the visible columns to fill the viewport, preserving the
        user's dragged proportions (columns track the window size)."""
        vw = self.details.viewport().width()
        if vw < 200:
            return
        widths = self.cfg.get("column_widths") or [300, 90, 130, 150]
        hidden = set(self.cfg.get("columns_hidden", []))
        cols = [c for c in range(4) if c not in hidden]
        base = [max(1, int(widths[c])) for c in cols]
        total = sum(base)
        hdr = self.details.header()
        self._auto_sizing = True
        try:
            used = 0
            for i, c in enumerate(cols):
                w = max(60, vw * base[i] // total) if i < len(cols) - 1 \
                    else max(60, vw - used - 2)
                hdr.resizeSection(c, w)
                used += w
        finally:
            self._auto_sizing = False

    def _on_sort_indicator(self, col, order):
        self._save_cfg(sort_column=int(col),
                       sort_desc=(order == Qt.DescendingOrder))

    def _fit_columns(self):
        hdr = self.details.header()
        for col in range(4):
            if not self.details.isColumnHidden(col):
                self.details.resizeColumnToContents(col)
                # keep Name within reason even when one file is absurdly named
                if col == 0:
                    hdr.resizeSection(0, min(hdr.sectionSize(0), 480))
        self._save_cfg(column_widths=[hdr.sectionSize(c) for c in range(4)])

    def _toggle_column(self, col: int, visible: bool):
        hidden = set(self.cfg.get("columns_hidden", []))
        (hidden.discard if visible else hidden.add)(col)
        self._save_cfg(columns_hidden=sorted(hidden))
        self._apply_column_visibility()

    def _apply_column_visibility(self):
        hidden = set(self.cfg.get("columns_hidden", []))
        for col in (1, 2, 3):
            self.details.setColumnHidden(col, col in hidden)
        self._auto_size_columns()

    def _fill_sort_menu(self, menu: QMenu):
        menu.clear()
        cur_col = int(self.cfg.get("sort_column", 0))
        cur_desc = bool(self.cfg.get("sort_desc", False))
        grp = QActionGroup(menu)
        for col, label in ((0, "&Name"), (1, "&Size"), (2, "&Type"),
                           (3, "Date &modified")):
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(col == cur_col)
            grp.addAction(a)
            a.triggered.connect(lambda _, c=col: self._sort_by(c, cur_desc))
        menu.addSeparator()
        ogrp = QActionGroup(menu)
        for desc, label in ((False, "&Ascending"), (True, "&Descending")):
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(desc == cur_desc)
            ogrp.addAction(a)
            a.triggered.connect(lambda _, d=desc: self._sort_by(cur_col, d))
        menu.addSeparator()
        a = menu.addAction("&Folders first")
        a.setCheckable(True)
        a.setChecked(self.proxy.folders_first)
        a.triggered.connect(self._toggle_folders_first)

    def _sort_by(self, col: int, desc: bool):
        self.details.sortByColumn(
            col, Qt.DescendingOrder if desc else Qt.AscendingOrder)

    # ---- selection / status ------------------------------------------------

    def selected_paths(self) -> list:
        # selectedIndexes(), NOT selectedRows(): the QListView-based views
        # (List / Tiles / Icons) select only the column-0 cell of the 4-column
        # QFileSystemModel row, so isRowSelected() -- and with it
        # selectedRows() -- is always false there.  1.0.x shipped with that
        # bug: every selection-driven operation silently no-opped outside
        # the Details view.
        sel = self._view().selectionModel().selectedIndexes()
        return [self.fsmodel.filePath(self.proxy.mapToSource(i))
                for i in sel if i.column() == 0]

    def _select_all(self):
        self._view().selectAll()

    def _invert_selection(self):
        sm = self._view().selectionModel()
        root = self._view().rootIndex()
        for r in range(self.proxy.rowCount(root)):
            idx = self.proxy.index(r, 0, root)
            sm.select(idx, QItemSelectionModel.Toggle | QItemSelectionModel.Rows)

    def _selection_changed(self, *_):
        self._update_status()
        sel = self.selected_paths()
        has = bool(sel)
        for a in (self.act_cut, self.act_copy, self.act_rename, self.act_delete):
            a.setEnabled(has)
        if self.preview.isVisible():
            self.preview.show_path(sel[0] if len(sel) == 1 else None)

    def _update_status(self, *_):
        if self.searching:
            # results are on screen, so folder counts would describe something
            # the user cannot see -- and would overwrite the result summary
            # whenever a browse-view signal happened to fire.
            self.status.showMessage(self._search_summary)
            return
        root = self._view().rootIndex()
        total = self.proxy.rowCount(root)
        sel = self.selected_paths()
        parts = [f"{total} item{'s' if total != 1 else ''}"]
        if sel:
            size = sum(os.path.getsize(p) for p in sel
                       if os.path.isfile(p) and os.access(p, os.R_OK))
            parts.append(f"{len(sel)} selected"
                         + (f"  ({fileops.human_size(size)})" if size else ""))
        try:
            du = shutil.disk_usage(self.current_dir())
            parts.append(f"{fileops.human_size(du.free)} free")
        except OSError:
            pass
        self.status.showMessage("      ".join(parts))

    # ---- opening -----------------------------------------------------------

    def _activate_index(self, index: QModelIndex):
        src = self.proxy.mapToSource(index.sibling(index.row(), 0))
        path = self.fsmodel.filePath(src)
        if os.path.isdir(path):
            self.navigate(path, record=True)
        else:
            self._open_path(path)

    _EXEC_SHAPED = ("application/vnd.appimage", "application/x-iso9660-appimage",
                    "application/x-ms-dos-executable", "application/x-msdownload",
                    "application/vnd.microsoft.portable-executable", "application/x-msi",
                    "application/x-dosexec")

    def _open_path(self, path: str):
        # 1.6.1 (field, E495 2026-08-30): under Plasma xdg-open hands a file to
        # kde-open5, whose KIO job REFUSES every MIME type inheriting
        # application/x-executable ("For security reasons, launching executables
        # is not allowed in this context") -- so a double-click on an AppImage or
        # a Windows .exe did nothing, although Quick OS configures handlers for
        # both (the install gate / the .exe handler, which ask before running).
        # Route those types to their configured handler through GIO instead.
        cmd = ["xdg-open", path]
        try:
            from PyQt5.QtCore import QMimeDatabase
            mt = QMimeDatabase().mimeTypeForFile(path)
            if (mt.name() in self._EXEC_SHAPED or any(mt.inherits(m) for m in self._EXEC_SHAPED)) \
                    and shutil.which("gio"):
                cmd = ["gio", "open", path]
        except Exception:
            pass
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def open_terminal(self, cwd: str | None = None):
        cwd = cwd or self.current_dir()
        for term in ("aiquick-terminal", "konsole", "x-terminal-emulator",
                     "gnome-terminal", "xterm"):
            exe = shutil.which(term)
            if exe:
                subprocess.Popen([exe], cwd=cwd,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return
        self.status.showMessage("No terminal emulator found", 4000)

    def _apps(self) -> apps.AppIndex:
        if self.app_index is None:
            self.app_index = apps.AppIndex()
        return self.app_index

    def _open_with(self, app: apps.DesktopApp, paths: list):
        try:
            apps.AppIndex.launch(app, paths)
        except OSError as e:
            QMessageBox.warning(self, APP_TITLE, f"Could not launch {app.name}:\n{e}")

    def _open_with_dialog(self, paths: list):
        dlg = OpenWithDialog(self._apps(), self)
        if dlg.exec_() != QDialog.Accepted:
            return
        if dlg.custom:
            import shlex
            try:
                subprocess.Popen(shlex.split(dlg.custom) + paths,
                                 stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            except (OSError, ValueError) as e:
                QMessageBox.warning(self, APP_TITLE, f"Could not run:\n{e}")
        elif dlg.selected:
            self._open_with(dlg.selected, paths)

    # ---- clipboard ---------------------------------------------------------

    def _clip(self, cut: bool):
        paths = self.selected_paths()
        if not paths:
            return
        md = QMimeData()
        urls = [QUrl.fromLocalFile(p) for p in paths]
        md.setUrls(urls)
        stanza = ("cut" if cut else "copy") + "".join(
            "\n" + u.toString() for u in urls)
        md.setData(GNOME_CLIP, stanza.encode())
        md.setData(KDE_CUT, b"1" if cut else b"0")
        QApplication.clipboard().setMimeData(md)
        self.status.showMessage(
            f"{'Cut' if cut else 'Copied'} {len(paths)} item{'s' if len(paths) != 1 else ''}", 3000)

    def copy_as_path(self):
        paths = self.selected_paths() or [self.current_dir()]
        QApplication.clipboard().setText(
            "\n".join(f'"{p}"' for p in paths))
        self.status.showMessage("Path copied", 2000)

    def paste(self):
        # Every early return here used to be silent, so a paste that did
        # nothing was indistinguishable from a paste that was still working --
        # reported from the field as "the second copy is not visible".  The
        # clipboard is owned by whichever app last wrote to it, so "no file
        # URLs" is the normal, expected outcome when something else (a browser,
        # a terminal) has taken it since the copy.  Say so.
        md = QApplication.clipboard().mimeData()
        if not md or not md.hasUrls():
            self.status.showMessage(
                "Nothing to paste - the clipboard has no files "
                "(another application may have replaced its contents)", 6000)
            return
        move = False
        if md.hasFormat(GNOME_CLIP):
            move = md.data(GNOME_CLIP).data().split(b"\n", 1)[0] == b"cut"
        elif md.hasFormat(KDE_CUT):
            move = md.data(KDE_CUT).data() == b"1"
        sources = [u.toLocalFile() for u in md.urls() if u.isLocalFile()]
        if not sources:
            self.status.showMessage(
                "Nothing to paste - the clipboard holds remote items, "
                "not local files", 6000)
            return
        # The clipboard is NOT cleared here for a move any more: the transfer is
        # asynchronous, so clearing now threw the source list away before the
        # move had run, and a second paste then silently did nothing.  It is
        # cleared in _transfer_done, once the move has actually succeeded.
        self._start_transfer(sources, self.current_dir(), move)

    def paste_shortcut(self):
        md = QApplication.clipboard().mimeData()
        if not md or not md.hasUrls():
            return
        made = []
        for u in md.urls():
            if not u.isLocalFile():
                continue
            try:
                made.append(fileops.make_shortcut(u.toLocalFile(),
                                                  self.current_dir()))
            except fileops.QuickFilesError as e:
                QMessageBox.warning(self, APP_TITLE, str(e))
                return
        if made:
            self.undo_stack.record({"kind": "create", "label": "create shortcut",
                                    "paths": made,
                                    "link_target": md.urls()[0].toLocalFile()})
            self.status.showMessage(f"Created {len(made)} shortcut"
                                    f"{'s' if len(made) != 1 else ''}", 3000)

    def _start_transfer(self, sources: list, dest: str, move: bool):
        """Scan, then resolve conflicts, then run -- each with real feedback.

        The scan runs on a worker thread because walking a large tree on a
        network share takes seconds, and doing it on the GUI thread is what made
        a big paste look like the app had frozen.
        """
        sources = [os.path.abspath(s) for s in sources]
        scan_dlg = QProgressDialog("Preparing to " +
                                   ("move" if move else "copy") + "…",
                                   "Cancel", 0, 0, self)
        scan_dlg.setWindowTitle(APP_TITLE)
        # NOT modal.  A window-modal progress dialog locked the whole window for
        # the duration of the copy, so the user could not browse, could not open
        # another folder, and could not start a second transfer -- the file
        # manager was unusable for as long as its own copy ran.
        scan_dlg.setWindowModality(Qt.NonModal)
        scan_dlg.setMinimumDuration(0)
        self._stagger(scan_dlg)
        scan_dlg.setValue(0)
        scan_dlg.show()                          # explicit: never rely on auto-show

        s = ScanWorker(sources, dest, self)
        self._scans.append(s)
        s.counted.connect(lambda n: scan_dlg.setLabelText(
            f"Preparing to {'move' if move else 'copy'}… {n:,} items found"))
        s.failed.connect(lambda msg: (scan_dlg.cancel(),
                                      QMessageBox.warning(self, APP_TITLE, msg)))
        s.ready.connect(lambda plan: (scan_dlg.cancel(),
                                      self._plan_ready(plan, dest, move)))
        s.finished.connect(lambda: self._scans.remove(s)
                           if s in self._scans else None)
        scan_dlg.canceled.connect(lambda: setattr(s, "cancelled", True))
        s.start()

    def _plan_ready(self, plan, dest: str, move: bool):
        """Resolve collisions against a file-level plan, then run it."""
        if not plan.ops:
            self.status.showMessage("Nothing to copy", 4000)
            return

        skip: set = set()
        replaced: list[dict] = []

        # ---- top-level collisions ------------------------------------------
        # A folder landing on an existing folder is a MERGE, not a collision,
        # and must not raise the file-oriented dialog: "Skip" there reads as
        # "skip the files that already exist" but meant "skip the whole
        # folder", so choosing it threw away every new file in the tree.
        # Folders merge silently; the collisions that actually need a decision
        # are the individual files inside, handled below.  Only a genuine
        # item-level clash -- file onto file, or a type mismatch -- asks here.
        root_conflicts = [(s, d) for s, d in plan.roots
                          if os.path.lexists(d) and not _is_merge(s, d)]
        sticky = None
        remaining = len(root_conflicts)
        to_replace: list[str] = []
        for src, dst in root_conflicts:
            choice = sticky
            if choice is None:
                dlg = ConflictDialog(src, dst, remaining, self)
                if dlg.exec_() != QDialog.Accepted or not dlg.choice:
                    return                       # Cancel aborts the whole paste
                choice = dlg.choice
                if dlg.apply_all:
                    sticky = choice
            remaining -= 1
            if choice == ConflictDialog.SKIP:
                self._drop_subtree(plan, dst, skip)
            elif choice == ConflictDialog.KEEP_BOTH:
                self._retarget(plan, dst,
                               fileops.unique_name(dest, os.path.basename(dst)))
            else:
                to_replace.append(dst)

        if to_replace:
            try:
                fileops.trash(to_replace)
                replaced = self.locate_trashed(to_replace)
            except fileops.QuickFilesError as e:
                QMessageBox.warning(self, APP_TITLE, f"Could not replace:\n{e}")
                return

        # ---- per-file collisions inside merged folders ----------------------
        # This is the case the old code could not express at all: pasting a
        # folder over one that already exists.  Explorer asks once for the whole
        # batch, so we do too.
        dupes = [d for k, _s, d in plan.ops
                 if k != "dir" and d not in skip and os.path.lexists(d)]
        if dupes:
            mdlg = MergeConflictDialog(len(dupes), self)
            if mdlg.exec_() != QDialog.Accepted or not mdlg.choice:
                return
            if mdlg.choice == ConflictDialog.SKIP:
                skip.update(dupes)
            elif mdlg.choice == ConflictDialog.KEEP_BOTH:
                dupe_set = set(dupes)
                for i, (k, s_, d) in enumerate(plan.ops):
                    if d in dupe_set:
                        plan.ops[i] = (k, s_, fileops.unique_name(
                            os.path.dirname(d), os.path.basename(d)))
            # Replace: run_op overwrites in place, nothing to prepare

        todo = [o for o in plan.ops if o[2] not in skip]
        if not todo:
            self.status.showMessage("Nothing to copy - every item was skipped",
                                    5000)
            return

        # Totals for what is actually queued, not for the whole scan: the user
        # may have skipped a large part of it, and an ETA counting down to work
        # that will never run is worse than none.
        total_files = sum(1 for k, _s, _d in todo if k != "dir")
        total_bytes = sum(plan.sizes.get(d, 0) for _k, _s, d in todo)

        verb = "Moving" if move else "Copying"
        dlg = QProgressDialog(f"{verb}…", "Cancel", 0, 1000, self)
        dlg.setWindowTitle(APP_TITLE)
        # Non-modal, so the window stays usable and several transfers can run
        # at once -- each keeps its own progress window and its own Cancel.
        dlg.setWindowModality(Qt.NonModal)
        dlg.setMinimumDuration(0)
        # Reaching the maximum makes QProgressDialog reset and hide itself, so
        # a last chunk landing exactly on 100% would tear the window down while
        # the move still had sources to remove.  We close it in `done`.
        dlg.setAutoReset(False)
        dlg.setAutoClose(False)
        self._stagger(dlg)
        dlg.setValue(0)
        dlg.show()                               # explicit, so it always appears

        w = TransferWorker(plan, move, skip, self)
        w.plan.ops = todo
        w.total_files, w.total_bytes = total_files, total_bytes
        self._transfers.append(w)                # a list, not one slot: a second
        self._transfer = w                       # copy no longer displaces the first
        w.progress.connect(
            lambda n, b, name, rate, eta: self._transfer_tick(
                dlg, verb, n, b, name, rate, eta, total_files, total_bytes))
        w.error.connect(lambda msg: QMessageBox.warning(self, APP_TITLE, msg))
        w.done.connect(lambda: (dlg.setValue(1000), dlg.close(),
                                self._transfer_done(w, move, replaced)))
        dlg.canceled.connect(lambda: setattr(w, "cancelled", True))
        w.start()

    def _stagger(self, dlg):
        """Offset each concurrent progress window so they do not stack.

        Now that transfers run several at a time, Qt would place every one of
        them at the same spot and only the last would be visible.
        """
        n = len(self._transfers) + len(self._scans)
        if not n:
            return
        g = self.geometry()
        dlg.move(g.x() + 60 + 30 * n, g.y() + 90 + 30 * n)

    @staticmethod
    def _transfer_tick(dlg, verb, files_done, bytes_done, name, rate, eta,
                       total_files, total_bytes):
        if total_bytes > 0:
            pct = int(1000 * bytes_done / total_bytes)
        elif total_files:
            pct = int(1000 * files_done / total_files)
        else:
            pct = 0
        # Clamped at both ends.  A value outside 0..1000 silently renders as 0%,
        # which is how a 32-bit overflow in the byte count used to show up as a
        # bar stuck at zero rather than as an obvious fault.
        pct = max(0, min(1000, pct))
        dlg.setValue(pct)

        # The bar renders whole percent only, so a 356 GB copy shows "0%" for
        # its first 3.5 GB and looks stuck.  Carry a finer figure in the text.
        line = (f"{verb} {files_done:,} of {total_files:,} files  "
                f"({pct / 10:.1f}%)\n"
                f"{fileops.human_size(bytes_done)} of "
                f"{fileops.human_size(total_bytes)}")
        if rate > 0:
            line += f"  ({fileops.human_size(int(rate))}/s)"
        left = fileops.human_duration(None if eta < 0 else eta)
        line += f"\n{left + ' remaining' if left else 'Estimating time…'}\n{name}"
        dlg.setLabelText(line)

    @staticmethod
    def _drop_subtree(plan, root_dst: str, skip: set):
        """Skip *root_dst* and everything the plan would put underneath it."""
        prefix = root_dst + os.sep
        for _k, _s, d in plan.ops:
            if d == root_dst or d.startswith(prefix):
                skip.add(d)

    @staticmethod
    def _retarget(plan, old_dst: str, new_dst: str):
        """Re-point one root (and its whole subtree) at a new destination."""
        prefix = old_dst + os.sep
        for i, (k, s, d) in enumerate(plan.ops):
            if d == old_dst:
                plan.ops[i] = (k, s, new_dst)
            elif d.startswith(prefix):
                plan.ops[i] = (k, s, os.path.join(new_dst, d[len(prefix):]))
        for i, (s, d) in enumerate(plan.roots):
            if d == old_dst:
                plan.roots[i] = (s, new_dst)

    def _transfer_done(self, w: TransferWorker, move: bool, replaced: list):
        if w in self._transfers:
            self._transfers.remove(w)
        if w.completed:
            self.undo_stack.record({
                "kind": "move" if move else "copy",
                "label": f"{'move' if move else 'copy'} "
                         f"{len(w.completed)} item{'s' if len(w.completed) != 1 else ''}",
                "pairs": list(w.completed),
                "replaced": replaced,
            })
            if move:
                # only now that the move has actually run
                QApplication.clipboard().clear()
        if w.errors:
            extra = len(w.errors) - 1
            if extra > 0:
                QMessageBox.warning(self, APP_TITLE,
                                    f"{len(w.errors)} items could not be "
                                    f"{'moved' if move else 'copied'}.\n\n"
                                    + "\n".join(w.errors[:10])
                                    + (f"\n… and {extra - 9} more"
                                       if extra > 9 else ""))
        elif w.cancelled:
            self.status.showMessage(
                f"{'Move' if move else 'Copy'} cancelled after "
                f"{w.files_done:,} file{'s' if w.files_done != 1 else ''}", 6000)
        else:
            self.status.showMessage(
                f"{'Moved' if move else 'Copied'} {w.files_done:,} "
                f"file{'s' if w.files_done != 1 else ''} "
                f"({fileops.human_size(w.bytes_done)})", 6000)
        self._update_status()

    # ---- undo / redo -------------------------------------------------------

    def undo(self):
        if self._line_edit_focused():
            return                    # the line edit's own Ctrl+Z applies
        self.undo_stack.undo()

    def redo(self):
        if self._line_edit_focused():
            return
        self.undo_stack.redo()

    def sync_undo_actions(self):
        u, r = self.undo_stack.undo_ops, self.undo_stack.redo_ops
        self.act_undo.setText(f"&Undo {u[-1]['label']}" if u else "&Undo")
        self.act_undo.setEnabled(bool(u))
        self.act_redo.setText(f"&Redo {r[-1]['label']}" if r else "&Redo")
        self.act_redo.setEnabled(bool(r))

    def locate_trashed(self, origs: list) -> list:
        out = []
        for orig in origs:
            hit = fileops.find_trashed(orig)
            if hit:
                out.append({"orig": orig, "trashed": hit[0], "info": hit[1]})
        return out

    # ---- file ops ----------------------------------------------------------

    def new_folder(self):
        base = fileops.unique_name(self.current_dir(), "New Folder")
        try:
            os.makedirs(base)
        except OSError as e:
            QMessageBox.warning(self, APP_TITLE, f"Could not create folder:\n{e}")
            return
        self.undo_stack.record({"kind": "create", "label": "new folder",
                                "paths": [base], "dir": True})
        self._edit_name(base)

    def new_file(self):
        base = fileops.unique_name(self.current_dir(), "New File.txt")
        try:
            open(base, "x").close()
        except OSError as e:
            QMessageBox.warning(self, APP_TITLE, f"Could not create file:\n{e}")
            return
        self.undo_stack.record({"kind": "create", "label": "new file",
                                "paths": [base]})
        self._edit_name(base)

    def new_from_template(self, template: str):
        try:
            made = fileops.new_from_template(template, self.current_dir())
        except fileops.QuickFilesError as e:
            QMessageBox.warning(self, APP_TITLE, str(e))
            return
        self.undo_stack.record({"kind": "create",
                                "label": f"new {os.path.basename(template)}",
                                "paths": [made], "template": template})
        self._edit_name(made)

    def _edit_name(self, path: str):
        idx = self.proxy.mapFromSource(self.fsmodel.index(path))
        if not idx.isValid():
            return
        self._view().setCurrentIndex(idx)

        def begin():
            # re-resolve by PATH: the captured index can go stale before the
            # timer fires (item removed/moved) and v.edit(stale) segfaults
            i2 = self.proxy.mapFromSource(self.fsmodel.index(path))
            if i2.isValid() and os.path.lexists(path):
                v = self._view()
                v.setCurrentIndex(i2)
                v.edit(i2)
        QTimer.singleShot(120, begin)

    def rename_selected(self):
        sel = self.selected_paths()
        if len(sel) == 1:
            self._edit_name(sel[0])
        elif len(sel) > 1:
            base, ok = QInputDialog.getText(
                self, "Rename", f"Rename {len(sel)} items to:",
                text=os.path.splitext(os.path.basename(sel[0]))[0])
            if not ok or not base.strip():
                return
            try:
                plan = fileops.plan_batch_rename(sorted(sel), base)
                for old, new in plan:
                    fileops.move_one(old, new)
            except fileops.QuickFilesError as e:
                QMessageBox.warning(self, APP_TITLE, str(e))
                return
            if plan:
                self.undo_stack.record({"kind": "rename",
                                        "label": f"rename {len(plan)} items",
                                        "pairs": plan})

    def delete_selected(self, permanent: bool = False):
        if self._line_edit_focused():
            return                     # Delete belongs to the editor
        paths = self.selected_paths()
        if not paths:
            return
        # system files NEVER leave without an explicit, scary confirmation --
        # trash or not (product rule: no silent system-file deletion)
        sysfiles = [p for p in paths if fileops.is_system_path(p)]
        if sysfiles:
            names = "\n".join(sysfiles[:6])
            if len(sysfiles) > 6:
                names += f"\n… and {len(sysfiles) - 6} more"
            if QMessageBox.warning(
                    self, "System Files",
                    f"You are about to delete {len(sysfiles)} SYSTEM file"
                    f"{'s' if len(sysfiles) != 1 else ''} outside your home "
                    "folder.  Removing operating-system files can break this "
                    f"computer.\n\n{names}\n\nDelete anyway?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.No) != QMessageBox.Yes:
                return
        in_trash = self.current_dir() in fileops.trash_files_dirs()
        if permanent or in_trash:
            names = "\n".join(os.path.basename(p) for p in paths[:8])
            if len(paths) > 8:
                names += f"\n… and {len(paths) - 8} more"
            if QMessageBox.warning(
                    self, "Delete Permanently",
                    f"Permanently delete {len(paths)} item"
                    f"{'s' if len(paths) != 1 else ''}?  This cannot be undone.\n\n{names}",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                fileops.delete_permanently(paths)
            except fileops.QuickFilesError as e:
                QMessageBox.warning(self, APP_TITLE, str(e))
        else:
            try:
                fileops.trash(paths)
                entries = self.locate_trashed(paths)
                self.undo_stack.record({
                    "kind": "trash",
                    "label": f"delete {len(paths)} item{'s' if len(paths) != 1 else ''}",
                    "entries": entries})
                self.status.showMessage(
                    f"Moved {len(paths)} item{'s' if len(paths) != 1 else ''} to Trash "
                    f"(Ctrl+Z to undo)", 4000)
            except fileops.QuickFilesError as e:
                QMessageBox.warning(self, APP_TITLE, str(e))

    def restore_selected(self):
        paths = self.selected_paths()
        restored = []
        for p in paths:
            try:
                restored.append(fileops.restore_trashed(p))
            except fileops.QuickFilesError as e:
                QMessageBox.warning(self, APP_TITLE, str(e))
        if restored:
            self.undo_stack.record({"kind": "restore",
                                    "label": f"restore {len(restored)} item"
                                             f"{'s' if len(restored) != 1 else ''}",
                                    "restored": restored})
            self.status.showMessage(f"Restored {len(restored)} item"
                                    f"{'s' if len(restored) != 1 else ''}", 3000)

    def empty_trash(self):
        if QMessageBox.warning(
                self, "Empty Trash",
                "Permanently delete everything in the Trash?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        n = fileops.empty_trash()
        self.undo_stack.undo_ops = [
            op for op in self.undo_stack.undo_ops if op["kind"] != "trash"]
        self.sync_undo_actions()
        self.status.showMessage(f"Trash emptied ({n} items)", 3000)

    def create_shortcut(self):
        made = []
        for p in self.selected_paths():
            try:
                made.append(fileops.make_shortcut(p, self.current_dir()))
            except fileops.QuickFilesError as e:
                QMessageBox.warning(self, APP_TITLE, str(e))
                return
        if made:
            self.undo_stack.record({"kind": "create", "label": "create shortcut",
                                    "paths": made})

    def pin_selected(self, path: str):
        pinned = list(self.cfg.get("pinned", []))
        if path not in pinned:
            pinned.append(path)
            self._save_cfg(pinned=pinned)
            self._fill_sidebar()

    def unpin(self, path: str):
        pinned = [p for p in self.cfg.get("pinned", []) if p != path]
        self._save_cfg(pinned=pinned)
        self._fill_sidebar()

    # ---- network drives ----------------------------------------------------

    def map_network_drive(self):
        dlg = MapDriveDialog(self)
        if dlg.exec_() != QDialog.Accepted:
            return
        v = dlg.values()
        if v["remember"] and v["user"]:
            netmounts.save_credentials(v["server"], v["share"], v["user"],
                                       v["password"], v["domain"])
        if v["reconnect"]:
            saved = [d for d in self.cfg.get("network_drives", [])
                     if not (d["server"] == v["server"] and d["share"] == v["share"])]
            saved.append({"server": v["server"], "share": v["share"],
                          "user": v["user"] if v["remember"] else ""})
            self._save_cfg(network_drives=saved)
        self._connect_drive(v)

    def _connect_drive(self, d: dict, silent: bool = False):
        # fill missing credentials from the saved file, if any
        if not d.get("password"):
            cred = netmounts.load_credentials(d["server"], d["share"])
            d.setdefault("user", "")
            d["user"] = d["user"] or cred["username"]
            d["password"] = cred["password"]
            d.setdefault("domain", cred["domain"])
        if not silent:
            self.status.showMessage(
                f"Connecting to smb://{d['server']}/{d['share']}…")
        w = MountWorker("connect", d, self)
        self._mounters.append(w)
        w.finished_ok.connect(lambda m, s=silent: self._drive_connected(m, s))
        w.failed.connect(lambda msg, s=silent: self._drive_failed(msg, s))
        w.finished.connect(lambda: self._mounters.remove(w)
                           if w in self._mounters else None)
        w.start()

    def _drive_connected(self, m, silent: bool):
        self._fill_sidebar()
        if m is not None and not silent:
            self.status.showMessage(f"Connected {m.label}", 3000)
            self.navigate(m.path, record=True)

    def _drive_failed(self, msg: str, silent: bool):
        if silent:
            self.status.showMessage(f"Network drive reconnect failed: {msg}",
                                    6000)
        else:
            QMessageBox.warning(self, APP_TITLE, msg)

    def disconnect_drive(self, m: netmounts.NetMount):
        w = MountWorker("disconnect", m, self)
        self._mounters.append(w)
        w.finished_ok.connect(lambda _: (self._fill_sidebar(),
                                         self.status.showMessage(
                                             f"Disconnected {m.label}", 3000)))
        w.failed.connect(lambda msg: QMessageBox.warning(self, APP_TITLE, msg))
        w.finished.connect(lambda: self._mounters.remove(w)
                           if w in self._mounters else None)
        w.start()

    def forget_drive(self, server: str, share: str):
        saved = [d for d in self.cfg.get("network_drives", [])
                 if not (d["server"] == server and d["share"] == share)]
        self._save_cfg(network_drives=saved)
        netmounts.forget_credentials(server, share)
        self._fill_sidebar()

    def _reconnect_saved(self):
        """Startup 'reconnect at sign-in': quietly mount saved drives."""
        mounted = {m.url for m in netmounts.current_mounts()}
        for d in self.cfg.get("network_drives", []):
            if f"smb://{d['server']}/{d['share']}" not in mounted:
                self._connect_drive(dict(d), silent=True)

    def compress_selected(self):
        paths = self.selected_paths()
        if not paths:
            return
        self._run_archive("zip", paths, self.current_dir())

    def extract_selected(self, into_subdir: bool):
        paths = self.selected_paths()
        if len(paths) == 1 and fileops.is_archive(paths[0]):
            self._run_archive("extract", paths, self.current_dir(), into_subdir)

    def _run_archive(self, job: str, paths: list, dest: str,
                     into_subdir: bool = True):
        dlg = QProgressDialog("Compressing…" if job == "zip" else "Extracting…",
                              "Cancel", 0, 0, self)
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(400)
        w = ArchiveWorker(job, paths, dest, into_subdir, self)
        self._archiver = w
        w.finished_ok.connect(lambda out: (
            dlg.reset(),
            self.undo_stack.record({"kind": "create",
                                    "label": "compress" if job == "zip" else "extract",
                                    "paths": [out]}) if job == "zip" else None,
            self.status.showMessage(f"Created {os.path.basename(out)}"
                                    if job == "zip" else
                                    f"Extracted to {os.path.basename(out) or out}", 4000),
            self.select_path(out)))
        w.failed.connect(lambda msg: (dlg.reset(),
                                      QMessageBox.warning(self, APP_TITLE, msg)))
        dlg.canceled.connect(lambda: setattr(w, "stopped", True))
        w.start()

    def show_properties(self):
        paths = self.selected_paths() or [self.current_dir()]
        PropertiesDialog(paths, self).exec_()

    def open_search(self):
        self.focus_search()

    def _index_if_stale(self):
        if self._bg_indexer is None and searchindex.is_stale():
            self._bg_indexer = IndexWorker(self)
            self._bg_indexer.built.connect(self._index_done)
            self._bg_indexer.start()

    def _index_done(self, n: int):
        self._bg_indexer = None
        if n:
            self.status.showMessage(f"Search index updated ({n:,} entries)",
                                    4000)

    # ---- context menus -----------------------------------------------------

    def _menu_at_current(self):
        v = self._view()
        idx = v.currentIndex()
        pos = v.visualRect(idx).center() if idx.isValid() else QPoint(8, 8)
        self._context_menu(pos)

    def _context_menu(self, pos: QPoint):
        v = self._view()
        index = v.indexAt(pos)
        in_trash = self.current_dir() in fileops.trash_files_dirs()
        menu = QMenu(self)
        if index.isValid():
            src = self.proxy.mapToSource(index.sibling(index.row(), 0))
            path = self.fsmodel.filePath(src)
            sel = self.selected_paths()
            if path not in sel:
                sel = [path]
            isdir = os.path.isdir(path)

            if in_trash:
                menu.addAction("&Restore", self.restore_selected)
                menu.addAction("Delete Per&manently\tShift+Del",
                               lambda: self.delete_selected(permanent=True))
                menu.addSeparator()
                menu.addAction("P&roperties\tAlt+Enter", self.show_properties)
                menu.exec_(v.viewport().mapToGlobal(pos))
                return

            menu.addAction("&Open", lambda: self._activate_index(index))
            if isdir:
                menu.addAction("Open in New &Tab",
                               lambda: self._add_tab(path, switch=False))
                menu.addAction("Open in New &Window",
                               lambda: subprocess.Popen(
                                   [sys.executable, os.path.abspath(sys.argv[0]),
                                    path],
                                   stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL))
                menu.addAction("Open &Terminal Here",
                               lambda: self.open_terminal(path))
            else:
                owm = menu.addMenu("Open &With")
                mime = _MIMEDB.mimeTypeForFile(path).name()
                for app in self._apps().apps_for(mime)[:12]:
                    owm.addAction(_theme_icon(app.icon), app.name,
                                  lambda a=app, s=sel: self._open_with(a, s))
                if not owm.isEmpty():
                    owm.addSeparator()
                owm.addAction("&Choose Application…",
                              lambda s=sel: self._open_with_dialog(s))
            menu.addSeparator()
            menu.addAction("Cu&t\tCtrl+X", lambda: self._clip(cut=True))
            menu.addAction("&Copy\tCtrl+C", lambda: self._clip(cut=False))
            menu.addAction("Copy as Pat&h\tCtrl+Shift+C", self.copy_as_path)
            menu.addSeparator()
            menu.addAction("Create &Shortcut", self.create_shortcut)
            menu.addAction("Co&mpress to ZIP", self.compress_selected)
            if len(sel) == 1 and fileops.is_archive(path):
                menu.addAction("&Extract Here",
                               lambda: self.extract_selected(False))
                menu.addAction(f"E&xtract to {fileops.archive_stem(path)}/",
                               lambda: self.extract_selected(True))
            if isdir:
                if path in self.cfg.get("pinned", []):
                    menu.addAction("Unpin from Side&bar",
                                   lambda: self.unpin(path))
                else:
                    menu.addAction("Pin to Side&bar",
                                   lambda: self.pin_selected(path))
            menu.addSeparator()
            menu.addAction("&Rename\tF2", self.rename_selected)
            menu.addAction("&Delete\tDel", self.delete_selected)
            menu.addAction("Delete Per&manently\tShift+Del",
                           lambda: self.delete_selected(permanent=True))
            menu.addSeparator()
            menu.addAction("P&roperties\tAlt+Enter", self.show_properties)
        else:
            viewm = menu.addMenu("&View")
            vgrp = QActionGroup(viewm)
            for label, mode in (("Details", "details"), ("List", "list"),
                                ("Tiles", "tiles"), ("Icons", "icons")):
                a = viewm.addAction(label)
                a.setCheckable(True)
                a.setChecked(self.cfg.get("view_mode") == mode)
                vgrp.addAction(a)
                a.triggered.connect(lambda _, md=mode: self._set_view_mode(md))
            viewm.addSeparator()
            for label, edge in ICON_SIZES:
                viewm.addAction(f"{label} icons",
                                lambda e=edge: self._icon_size_shortcut(e))
            sortm = menu.addMenu("S&ort By")
            self._fill_sort_menu(sortm)
            menu.addAction("&Refresh\tF5", self.refresh)
            menu.addSeparator()
            act_paste = menu.addAction("&Paste\tCtrl+V", self.paste)
            act_pastel = menu.addAction("Paste Shortc&ut", self.paste_shortcut)
            md = QApplication.clipboard().mimeData()
            has_urls = bool(md and md.hasUrls())
            act_paste.setEnabled(has_urls)
            act_pastel.setEnabled(has_urls)
            if self.undo_stack.undo_ops:
                menu.addAction(
                    f"&Undo {self.undo_stack.undo_ops[-1]['label']}\tCtrl+Z",
                    self.undo)
            menu.addSeparator()
            newm = menu.addMenu("&New")
            newm.addAction("&Folder\tCtrl+Shift+N", self.new_folder)
            newm.addAction("&Text File", self.new_file)
            tpls = fileops.list_templates()
            if tpls:
                newm.addSeparator()
                for t in tpls[:20]:
                    newm.addAction(os.path.basename(t),
                                   lambda tt=t: self.new_from_template(tt))
            menu.addSeparator()
            if in_trash:
                menu.addAction("&Empty Trash", self.empty_trash)
            menu.addAction("Open &Terminal Here\tShift+F4", self.open_terminal)
            menu.addSeparator()
            menu.addAction("Select &All\tCtrl+A", self._select_all)
            menu.addAction("&Invert Selection", self._invert_selection)
            menu.addSeparator()
            menu.addAction("P&roperties", self.show_properties)
        menu.exec_(v.viewport().mapToGlobal(pos))

    def _sidebar_menu(self, pos: QPoint):
        it = self.sidebar.itemAt(pos)
        menu = QMenu(self)
        if not it or (not it.data(Qt.UserRole)
                      and it.data(Qt.UserRole + 1) != "net-off"):
            menu.addAction("&Map Network Drive…", self.map_network_drive)
            menu.addAction("&Refresh", self._fill_sidebar)
            menu.exec_(self.sidebar.mapToGlobal(pos))
            return
        path = it.data(Qt.UserRole)
        kind = it.data(Qt.UserRole + 1)
        if kind == "net-off":
            d = dict(it.data(Qt.UserRole + 2))
            menu.addAction("&Connect", lambda: self._connect_drive(d))
            menu.addAction("&Forget This Drive",
                           lambda: self.forget_drive(d["server"], d["share"]))
            menu.exec_(self.sidebar.mapToGlobal(pos))
            return
        menu.addAction("Open in New &Tab",
                       lambda: self._add_tab(path, switch=False))
        menu.addAction("Open in New &Window",
                       lambda: subprocess.Popen(
                           [sys.executable, os.path.abspath(sys.argv[0]), path],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        if kind == "pin":
            menu.addSeparator()
            menu.addAction("&Unpin", lambda: self.unpin(path))
        if kind == "net":
            m = it.data(Qt.UserRole + 2)
            menu.addSeparator()
            # An fstab share is the system's to manage, not ours: it remounts
            # on the next access, and "Forget" would offer to delete
            # credentials this app never stored.  Either would be a menu entry
            # that lies about what it does.
            if m.via != "fstab":
                menu.addAction("&Disconnect", lambda: self.disconnect_drive(m))
            saved = m.via != "fstab" and any(
                f"smb://{d['server']}/{d['share']}" == m.url
                for d in self.cfg.get("network_drives", []))
            if saved:
                server, share = m.url[len("smb://"):].split("/", 1)
                menu.addAction("&Forget This Drive",
                               lambda: self.forget_drive(server, share))
        if kind == "trash":
            menu.addSeparator()
            menu.addAction("&Empty Trash", self.empty_trash)
        menu.addSeparator()
        menu.addAction("P&roperties",
                       lambda: PropertiesDialog([path], self).exec_())
        menu.exec_(self.sidebar.mapToGlobal(pos))

    # ---- misc --------------------------------------------------------------

    def _shortcut_help(self):
        rows = (
            ("Ctrl+T / Ctrl+W", "New / close tab"),
            ("Ctrl+Tab", "Next tab"),
            ("Ctrl+N", "New window"),
            ("Alt+Left / Alt+Right / Alt+Up", "Back / Forward / Up"),
            ("Backspace", "Up"),
            ("Ctrl+L, Alt+D, F4", "Edit the path"),
            ("Ctrl+F / Ctrl+E", "Filter this folder"),
            ("F3, Ctrl+Shift+F", "Search subfolders (results in main view)"),
            ("Esc", "Clear the search / filter"),
            ("Ctrl+1..4", "Details / List / Tiles / Icons"),
            ("Ctrl+Shift+1..4", "Extra large … small icons"),
            ("Ctrl+wheel", "Zoom through the view levels"),
            ("F2", "Rename (multi-select for batch rename)"),
            ("Ctrl+Z / Ctrl+Y", "Undo / redo file operations"),
            ("Ctrl+Shift+C", "Copy as path"),
            ("Delete / Shift+Delete", "Trash / delete permanently"),
            ("Ctrl+Shift+N", "New folder"),
            ("Alt+Enter", "Properties"),
            ("Alt+P", "Preview pane"),
            ("Ctrl+H", "Show hidden files"),
            ("Ctrl+Shift+E", "Reveal in the folder tree"),
            ("F5 / F6 / F11", "Refresh / cycle panes / full screen"),
            ("Shift+F4", "Open terminal here"),
        )
        html = "<table>" + "".join(
            f"<tr><td><b>{k}</b>&nbsp;&nbsp;</td><td>{v}</td></tr>"
            for k, v in rows) + "</table>"
        QMessageBox.information(self, "Keyboard Shortcuts", html)

    def _about(self):
        QMessageBox.about(
            self, "About Quick Files",
            f"<b>Quick Files {__version__}</b><br>"
            "The Quick OS file manager — fast, neutral, familiar.<br><br>"
            "100% AI-built, open source, published on "
            "<a href='https://quickopen.ai'>quickopen.ai</a>.")

    def _save_cfg(self, **kw):
        self.cfg.update(kw)
        guiconfig.save(self.cfg)

    def closeEvent(self, ev):
        self._stop_search()
        self._save_cfg(window=[self.width(), self.height()])
        super().closeEvent(ev)


# ---------------------------------------------------------------------------
# theme: neutral grays, light + dark
# ---------------------------------------------------------------------------

def _neutral_palette(dark: bool) -> QPalette:
    p = QPalette()
    if dark:
        bg, base, alt = QColor(37, 37, 38), QColor(30, 30, 30), QColor(34, 34, 35)
        text, dim = QColor(220, 220, 220), QColor(140, 140, 140)
        hl = QColor(64, 64, 66)
        hltext = QColor(240, 240, 240)
    else:
        bg, base, alt = QColor(243, 243, 243), QColor(255, 255, 255), QColor(249, 249, 249)
        text, dim = QColor(32, 32, 32), QColor(120, 120, 120)
        hl = QColor(210, 210, 210)
        hltext = QColor(16, 16, 16)
    p.setColor(QPalette.Window, bg)
    p.setColor(QPalette.WindowText, text)
    p.setColor(QPalette.Base, base)
    p.setColor(QPalette.AlternateBase, alt)
    p.setColor(QPalette.Text, text)
    p.setColor(QPalette.Button, bg)
    p.setColor(QPalette.ButtonText, text)
    p.setColor(QPalette.Highlight, hl)
    p.setColor(QPalette.HighlightedText, hltext)
    p.setColor(QPalette.PlaceholderText, dim)
    p.setColor(QPalette.ToolTipBase, base)
    p.setColor(QPalette.ToolTipText, text)
    p.setColor(QPalette.Disabled, QPalette.Text, dim)
    p.setColor(QPalette.Disabled, QPalette.ButtonText, dim)
    return p


_QSS = """
QToolBar { border: 0; padding: 2px; spacing: 2px; }
QLineEdit { padding: 3px 6px; }
QListWidget { outline: 0; }
QTreeView, QListView { outline: 0; }
QStatusBar { border-top: 1px solid palette(mid); }
QSplitter::handle { width: 1px; background: palette(mid); }
QTabBar::tab { padding: 4px 12px; }
"""


_PLATFORM_STYLE: str | None = None   # the style the session gave us (breeze under Plasma)
_KDEGLOBALS = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kdeglobals")


def _kde_scheme_groups() -> dict | None:
    """The active KDE colour scheme as {group: {key: 'r,g,b'}} — from the inline
    [Colors:*] groups of kdeglobals (what the Colours KCM and the Quick OS theme
    toggle write), else from the named scheme's file. None when there is none."""
    import configparser
    def read(path):
        cp = configparser.RawConfigParser(strict=False, interpolation=None)
        cp.optionxform = str
        try:
            cp.read(path, encoding="utf-8")
        except (OSError, configparser.Error):
            return None
        groups = {sec: dict(cp.items(sec)) for sec in cp.sections() if sec.startswith("Colors:")}
        return groups or None, cp
    res = read(_KDEGLOBALS)
    if res is None:
        return None
    groups, cp = res
    if groups and "Colors:Window" in groups and "Colors:View" in groups:
        return groups
    name = cp.get("General", "ColorScheme", fallback="") if cp.has_section("General") else ""
    if name:
        for base in (os.path.expanduser("~/.local/share/color-schemes"), "/usr/share/color-schemes"):
            r = read(os.path.join(base, name + ".colors"))
            if r and r[0] and "Colors:Window" in r[0]:
                return r[0]
    return None


def _kde_palette() -> QPalette | None:
    """Build a QPalette from the KDE colour scheme (the roles the KDE platform
    theme derives), so the window follows the scheme whether or not a platform
    theme plugin is loaded — and follows it LIVE (see _watch_scheme)."""
    g = _kde_scheme_groups()
    if not g:
        return None
    def col(group, key, default):
        try:
            r, gg, b = [int(x) for x in g[group][key].split(",")[:3]]
            return QColor(r, gg, b)
        except (KeyError, ValueError):
            return QColor(default)
    win_bg, win_fg = col("Colors:Window", "BackgroundNormal", "#f5f7fa"), col("Colors:Window", "ForegroundNormal", "#141820")
    view_bg, view_fg = col("Colors:View", "BackgroundNormal", "#ffffff"), col("Colors:View", "ForegroundNormal", "#141820")
    view_alt = col("Colors:View", "BackgroundAlternate", view_bg.name())
    btn_bg, btn_fg = col("Colors:Button", "BackgroundNormal", win_bg.name()), col("Colors:Button", "ForegroundNormal", win_fg.name())
    sel_bg, sel_fg = col("Colors:Selection", "BackgroundNormal", "#3d7bd9"), col("Colors:Selection", "ForegroundNormal", "#ffffff")
    tip_bg, tip_fg = col("Colors:Tooltip", "BackgroundNormal", view_bg.name()), col("Colors:Tooltip", "ForegroundNormal", view_fg.name())
    dim = col("Colors:View", "ForegroundInactive", "#7a8190")
    link = col("Colors:View", "ForegroundLink", "#2a6fd6")
    p = QPalette()
    p.setColor(QPalette.Window, win_bg); p.setColor(QPalette.WindowText, win_fg)
    p.setColor(QPalette.Base, view_bg); p.setColor(QPalette.AlternateBase, view_alt)
    p.setColor(QPalette.Text, view_fg)
    p.setColor(QPalette.Button, btn_bg); p.setColor(QPalette.ButtonText, btn_fg)
    p.setColor(QPalette.Highlight, sel_bg); p.setColor(QPalette.HighlightedText, sel_fg)
    p.setColor(QPalette.ToolTipBase, tip_bg); p.setColor(QPalette.ToolTipText, tip_fg)
    p.setColor(QPalette.PlaceholderText, dim); p.setColor(QPalette.Link, link)
    # derived shades the way Qt/KDE do them: Fusion-style light/mid/dark from the window colour
    p.setColor(QPalette.Light, win_bg.lighter(150 if win_bg.lightness() < 128 else 110))
    p.setColor(QPalette.Midlight, win_bg.lighter(125 if win_bg.lightness() < 128 else 105))
    p.setColor(QPalette.Mid, win_bg.darker(130) if win_bg.lightness() >= 128 else win_bg.lighter(130))
    p.setColor(QPalette.Dark, win_bg.darker(160) if win_bg.lightness() >= 128 else win_bg.lighter(160))
    p.setColor(QPalette.Shadow, QColor(0, 0, 0))
    for role in (QPalette.Text, QPalette.ButtonText, QPalette.WindowText):
        p.setColor(QPalette.Disabled, role, dim)
    return p


def apply_theme(app: QApplication, mode: str):
    """system = follow the KDE colour scheme (live); light/dark = neutral Fusion.

    1.6.1 (field, E495 2026-08-29: Quick Files showed DARK components in LIGHT
    mode, once): in "system" mode the palette used to be pinned at launch with
    app.setPalette(style().standardPalette()) — an EXPLICIT application palette,
    which makes Qt ignore every later platform-theme palette change. A Quick OS
    light/dark toggle while the window was open therefore re-coloured only what
    re-reads the palette and left the rest on the old scheme. Now the scheme is
    read from kdeglobals, applied, and re-applied whenever kdeglobals changes."""
    global _PLATFORM_STYLE
    if _PLATFORM_STYLE is None:
        _PLATFORM_STYLE = app.style().objectName() or "Fusion"
    if mode in ("light", "dark"):
        app.setStyle("Fusion")
        app.setPalette(_neutral_palette(mode == "dark"))
    else:
        if app.style().objectName().lower() != _PLATFORM_STYLE.lower():
            app.setStyle(_PLATFORM_STYLE)
        pal = _kde_palette()
        app.setPalette(pal if pal is not None else app.style().standardPalette())
    app.setStyleSheet(_QSS)


def _watch_scheme(app: QApplication, on_change):
    """Re-apply the system palette when kdeglobals changes (KConfig writes it
    atomically via rename, so watch the directory and re-arm the file)."""
    from PyQt5.QtCore import QFileSystemWatcher
    w = QFileSystemWatcher(app)
    d = os.path.dirname(_KDEGLOBALS)
    if os.path.isdir(d):
        w.addPath(d)
    if os.path.exists(_KDEGLOBALS):
        w.addPath(_KDEGLOBALS)
    timer = QTimer(app); timer.setSingleShot(True); timer.setInterval(300)
    def rearm(*_):
        if os.path.exists(_KDEGLOBALS) and _KDEGLOBALS not in w.files():
            w.addPath(_KDEGLOBALS)
        timer.start()
    timer.timeout.connect(on_change)
    w.directoryChanged.connect(rearm); w.fileChanged.connect(rearm)
    app._quickfiles_scheme_watch = w
    return w


# ---------------------------------------------------------------------------

def main() -> int:
    if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
        print("quick-files: no display available; nothing to do.")
        return 0
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    app = QApplication(sys.argv)
    # applicationName IS the X11 WM_CLASS res_class Qt reports, and the panel
    # matches a running window to its pinned launcher by that string against
    # the .desktop's StartupWMClass. With "quick-files" here the window
    # reported ("quick_files_app.py", "quick-files") and matched NOTHING —
    # the pin stayed dark and a second, unpinned task button appeared
    # (measured on the hardware box, xprop WM_CLASS).
    app.setApplicationName(DESKTOP_NAME)
    app.setApplicationDisplayName(APP_TITLE)
    QGuiApplication.setDesktopFileName(DESKTOP_NAME)
    icon = QIcon.fromTheme(DESKTOP_NAME)
    if not icon.isNull():
        app.setWindowIcon(icon)
    apply_theme(app, guiconfig.load().get("theme", "system"))
    win = MainWindow()
    def _scheme_changed():
        if guiconfig.load().get("theme", "system") == "system":
            apply_theme(app, "system")
            win._retint_glyphs(); win._fill_sidebar()
    _watch_scheme(app, _scheme_changed)
    # open a directory passed on the command line (the OS's inode/directory
    # handler invokes us as `quickopen-quick-files %f`)
    for arg in sys.argv[1:]:
        if os.path.isdir(arg):
            win.navigate(os.path.abspath(arg), record=True)
            break
    win.show()
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
