"""Several copies can run at once, and the window stays usable while they do.

Reported against 1.4.0: "the whole quick files window gets blocked if a copy is
running", and a second copy started from another window sat at "Preparing to
copy".  The progress dialogs were window-modal, which locked the file manager
for exactly as long as its own transfer took.
"""

from __future__ import annotations

import os
import tempfile
import time

import pytest

pytest.importorskip("PyQt5.QtWidgets")

_SANDBOX = tempfile.mkdtemp()
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XDG_CONFIG_HOME"] = os.path.join(_SANDBOX, "cfg")
os.environ["XDG_CACHE_HOME"] = os.path.join(_SANDBOX, "cache")

from PyQt5.QtCore import Qt, QMimeData, QUrl               # noqa: E402
from PyQt5.QtWidgets import QApplication, QProgressDialog  # noqa: E402

from quickfiles.gui import MainWindow                      # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def _make_tree(root, name, n=60, size=64 * 1024):
    d = os.path.join(root, name)
    os.makedirs(d, exist_ok=True)
    for i in range(n):
        with open(os.path.join(d, f"f{i}.bin"), "wb") as f:
            f.write(b"x" * size)
    return d


def _paste_from(win, src, dest):
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(src)])
    QApplication.clipboard().setMimeData(md)
    win.navigate(dest)
    win.paste()


def _settle(app, win, timeout=60):
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if not win._transfers and not win._scans:
            return True
        time.sleep(0.02)
    return False


def test_progress_dialogs_are_not_modal(app, tmp_path):
    """A modal progress window is what blocked the whole file manager."""
    src = _make_tree(str(tmp_path), "src")
    dest = str(tmp_path / "dest")
    os.makedirs(dest)

    win = MainWindow()
    _paste_from(win, src, dest)
    for _ in range(40):
        app.processEvents()
        time.sleep(0.01)

    dialogs = win.findChildren(QProgressDialog)
    assert dialogs, "no progress window was created"
    for dlg in dialogs:
        assert dlg.windowModality() == Qt.NonModal
    _settle(app, win)


def test_two_copies_run_concurrently_in_one_window(app, tmp_path):
    a = _make_tree(str(tmp_path), "alpha")
    b = _make_tree(str(tmp_path), "beta")
    dest_a = str(tmp_path / "dest_a")
    dest_b = str(tmp_path / "dest_b")
    os.makedirs(dest_a)
    os.makedirs(dest_b)

    win = MainWindow()
    _paste_from(win, a, dest_a)
    _paste_from(win, b, dest_b)          # second paste while the first is live

    assert _settle(app, win), "transfers did not finish"

    landed_a = os.listdir(os.path.join(dest_a, "alpha"))
    landed_b = os.listdir(os.path.join(dest_b, "beta"))
    assert len(landed_a) == 60, f"first copy lost files: {len(landed_a)}"
    assert len(landed_b) == 60, f"second copy lost files: {len(landed_b)}"


def test_a_second_transfer_does_not_displace_the_first(app, tmp_path):
    """_transfer was a single slot; the second copy overwrote the reference."""
    a = _make_tree(str(tmp_path), "one")
    b = _make_tree(str(tmp_path), "two")
    dest = str(tmp_path / "dest")
    os.makedirs(dest)

    win = MainWindow()
    _paste_from(win, a, dest)
    _paste_from(win, b, dest)

    # both must be tracked at once, not one clobbering the other
    deadline = time.time() + 10
    both = False
    while time.time() < deadline:
        app.processEvents()
        if len(win._transfers) + len(win._scans) >= 2:
            both = True
            break
        time.sleep(0.01)
    assert both, "the two transfers were never in flight together"

    assert _settle(app, win)
    assert len(os.listdir(os.path.join(dest, "one"))) == 60
    assert len(os.listdir(os.path.join(dest, "two"))) == 60
