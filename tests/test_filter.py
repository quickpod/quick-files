r"""Name filter behaviour.

The filter is applied through a QSortFilterProxyModel over a QFileSystemModel.
A file system model is a tree, so the proxy is asked about rows at every level
-- including the ancestors leading to the folder on screen. Filtering those
removes the current folder itself, the view's root index goes invalid, and the
pane blanks; clearing the box then leaves it blank because the view still
points at a root that no longer exists.
"""

from __future__ import annotations

import os

import pytest

pytest.importorskip("PyQt5.QtWidgets")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt5.QtCore import QDir                      # noqa: E402
from PyQt5.QtWidgets import QApplication           # noqa: E402
from PyQt5.QtWidgets import QFileSystemModel       # noqa: E402

from quickfiles.gui import FsProxy                 # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def tree(tmp_path, app):
    for name in ("alpha.txt", "beta.txt", "gamma.md", "report-alpha.pdf"):
        (tmp_path / name).write_text("x")
    (tmp_path / "subdir").mkdir()

    fs = QFileSystemModel()
    fs.setFilter(QDir.AllEntries | QDir.NoDotAndDotDot)
    fs.setRootPath(str(tmp_path))
    proxy = FsProxy(fs)
    proxy.filter_root = str(tmp_path)

    # QFileSystemModel populates asynchronously.
    import time
    deadline = time.time() + 10
    while time.time() < deadline:
        app.processEvents()
        if fs.rowCount(fs.index(str(tmp_path))) >= 5:
            break
        time.sleep(0.05)
    return app, fs, proxy, str(tmp_path)


def visible(app, fs, proxy, path):
    app.processEvents()
    root = proxy.mapFromSource(fs.index(path))
    return sorted(
        proxy.data(proxy.index(r, 0, root))
        for r in range(proxy.rowCount(root))
    )


def test_unfiltered_shows_everything(tree):
    app, fs, proxy, path = tree
    assert len(visible(app, fs, proxy, path)) == 5


def test_filter_matches_by_name(tree):
    app, fs, proxy, path = tree
    proxy.setFilterFixedString("alpha")
    got = visible(app, fs, proxy, path)
    assert got == ["alpha.txt", "report-alpha.pdf"]


def test_the_root_index_survives_filtering(tree):
    """If the root is filtered away the pane goes blank -- the reported bug."""
    app, fs, proxy, path = tree
    proxy.setFilterFixedString("alpha")
    app.processEvents()
    assert proxy.mapFromSource(fs.index(path)).isValid(), \
        "current folder was filtered out of the proxy"


def test_clearing_the_filter_restores_every_entry(tree):
    """The second half of the report: clearing left the folder empty."""
    app, fs, proxy, path = tree
    proxy.setFilterFixedString("alpha")
    assert len(visible(app, fs, proxy, path)) == 2
    proxy.setFilterFixedString("")
    assert len(visible(app, fs, proxy, path)) == 5


def test_a_filter_matching_nothing_still_keeps_the_folder(tree):
    app, fs, proxy, path = tree
    proxy.setFilterFixedString("zzzznomatch")
    assert visible(app, fs, proxy, path) == []
    assert proxy.mapFromSource(fs.index(path)).isValid()
    proxy.setFilterFixedString("")
    assert len(visible(app, fs, proxy, path)) == 5


def test_filter_is_case_insensitive(tree):
    app, fs, proxy, path = tree
    proxy.setFilterFixedString("ALPHA")
    assert visible(app, fs, proxy, path) == ["alpha.txt", "report-alpha.pdf"]


def test_folders_are_filtered_like_files(tree):
    app, fs, proxy, path = tree
    proxy.setFilterFixedString("subdir")
    assert visible(app, fs, proxy, path) == ["subdir"]
