"""Pasting a folder onto an existing folder merges; Skip skips files, not all.

These drive the real MainWindow offscreen, because the behaviour worth pinning
down only exists once the paste path, the conflict dialogs and the transfer
worker are wired together.

The regression these guard against: a folder landing on an existing folder was
treated as one item-level collision and offered Replace / Keep both / Skip.
Choosing Skip -- which reads as "skip the files that already exist" -- dropped
the entire subtree, so a paste of 5 files into a folder holding 2 of them
copied nothing at all and reported success.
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

from PyQt5.QtCore import QMimeData, QUrl        # noqa: E402
from PyQt5.QtWidgets import QApplication, QDialog  # noqa: E402

from quickfiles import gui                      # noqa: E402
from quickfiles.gui import MainWindow           # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def stub_dialogs(monkeypatch):
    """Auto-answer both conflict dialogs and record which ones were raised."""
    raised: list[str] = []
    box: dict = {"top": None, "merge": None}

    class FakeConflict(QDialog):
        REPLACE, KEEP_BOTH, SKIP = "replace", "keep", "skip"

        def __init__(self, src, dst, remaining, parent=None):
            super().__init__(parent)
            self.choice = box["top"]
            self.apply_all = True
            raised.append("top")

        def exec_(self):
            return QDialog.Accepted

    class FakeMerge(QDialog):
        def __init__(self, count, parent=None):
            super().__init__(parent)
            self.choice = box["merge"]
            self.count = count
            raised.append("merge")

        def exec_(self):
            return QDialog.Accepted

    monkeypatch.setattr(gui, "ConflictDialog", FakeConflict)
    monkeypatch.setattr(gui, "MergeConflictDialog", FakeMerge)
    return raised, box


def _paste(app, win, src, dest, timeout=20):
    md = QMimeData()
    md.setUrls([QUrl.fromLocalFile(src)])
    QApplication.clipboard().setMimeData(md)
    win.navigate(dest)
    win.paste()
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if not win._transfers and not win._scans:
            time.sleep(0.05)
            app.processEvents()
            if not win._transfers and not win._scans:
                break
        time.sleep(0.02)


@pytest.fixture
def folders(tmp_path):
    """A source folder of 5 files pasted at a destination already holding 2."""
    src = tmp_path / "Photos"
    src.mkdir()
    for name in ("old1.txt", "old2.txt", "NEW1.txt", "NEW2.txt", "NEW3.txt"):
        (src / name).write_text("source")
    dest = tmp_path / "dest"
    (dest / "Photos").mkdir(parents=True)
    for name in ("old1.txt", "old2.txt"):
        (dest / "Photos" / name).write_text("EXISTING")
    return str(src), str(dest), dest / "Photos"


def test_skip_skips_only_the_clashing_files(app, stub_dialogs, folders):
    raised, box = stub_dialogs
    box["merge"] = "skip"
    src, dest, landed = folders

    _paste(app, MainWindow(), src, dest)

    # the folder itself must NOT have raised the item-level dialog
    assert "top" not in raised
    assert "merge" in raised
    assert sorted(p.name for p in landed.iterdir()) == [
        "NEW1.txt", "NEW2.txt", "NEW3.txt", "old1.txt", "old2.txt"]
    # the two that already existed are untouched ...
    assert (landed / "old1.txt").read_text() == "EXISTING"
    # ... and the three new ones actually arrived
    assert (landed / "NEW1.txt").read_text() == "source"


def test_replace_overwrites_the_clashing_files(app, stub_dialogs, folders):
    raised, box = stub_dialogs
    box["merge"] = "replace"
    src, dest, landed = folders

    _paste(app, MainWindow(), src, dest)

    assert "top" not in raised
    assert (landed / "old1.txt").read_text() == "source"
    assert (landed / "NEW1.txt").read_text() == "source"


def test_merge_without_clashes_asks_nothing(app, stub_dialogs, tmp_path):
    raised, _box = stub_dialogs
    src = tmp_path / "Docs"
    src.mkdir()
    (src / "a.txt").write_text("source")
    dest = tmp_path / "dest"
    (dest / "Docs").mkdir(parents=True)
    (dest / "Docs" / "untouched.txt").write_text("keep me")

    _paste(app, MainWindow(), str(src), str(dest))

    assert raised == []                       # nothing to decide, so no prompt
    assert (dest / "Docs" / "a.txt").read_text() == "source"
    assert (dest / "Docs" / "untouched.txt").read_text() == "keep me"
