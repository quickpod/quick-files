"""Search results render in the main view, not a separate window.

These drive the real MainWindow offscreen, because the parts worth checking
are the ones that only exist once the widgets are wired together: that a
search swaps the main view over to results and back, that clearing restores
the folder the user was browsing, and that the browse views keep answering
about that folder while results are on screen.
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

from PyQt5.QtCore import Qt                     # noqa: E402
from PyQt5.QtWidgets import QApplication        # noqa: E402

from quickfiles import searchindex              # noqa: E402
from quickfiles.gui import MainWindow           # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(scope="module")
def win(app):
    w = MainWindow()
    yield w
    w._stop_search()


@pytest.fixture
def tree(tmp_path):
    for sub in ("web", "docs", "src/lib"):
        (tmp_path / sub).mkdir(parents=True, exist_ok=True)
    for rel in ("alpha.txt", "web/alpha.js", "docs/alpha.md", "src/lib/beta.py"):
        (tmp_path / rel).write_text("x")
    return str(tmp_path)


def run_search(app, win, term, timeout=20):
    win.search_edit.setText(term)
    win._run_search(live=True)
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if win._search_worker is None:
            break
        time.sleep(0.02)
    app.processEvents()
    return rendered(win)


def rendered(win):
    m = win.results_model
    out = []
    for r in range(m.rowCount()):
        g = m.item(r, 0)
        out.append((g.text(), [g.child(k, 0).text() for k in range(g.rowCount())]))
    return out


def test_results_appear_in_the_main_view(app, win, tree):
    win.navigate(tree)
    assert not win.searching
    got = run_search(app, win, "alpha")
    assert win.searching, "main view did not switch to results"
    assert got == [("proj", ["alpha.txt"])] or dict(got) == {
        os.path.basename(tree): ["alpha.txt"],
        "docs": ["alpha.md"],
        "web": ["alpha.js"],
    }


def test_hits_are_grouped_by_folder_shallowest_first(app, win, tree):
    win.navigate(tree)
    labels = [label for label, _ in run_search(app, win, "alpha")]
    assert labels[0] == os.path.basename(tree)      # the folder's own hits lead
    assert labels[1:] == ["docs", "web"]


def test_clearing_the_search_restores_the_folder(app, win, tree):
    win.navigate(tree)
    run_search(app, win, "alpha")
    assert win.searching
    win.search_edit.clear()
    app.processEvents()
    assert not win.searching, "still showing results after clearing"
    assert win.current_dir() == tree


def test_browsing_views_keep_reporting_the_folder_during_a_search(app, win, tree):
    """_view()/current_dir() must not start answering about the results view."""
    win.navigate(tree)
    run_search(app, win, "alpha")
    assert win.searching
    assert win.current_dir() == tree


def test_a_search_matching_nothing_says_so(app, win, tree):
    win.navigate(tree)
    assert run_search(app, win, "zzzznomatch") == []
    assert "No matches" in win.status.currentMessage()


def test_navigating_away_ends_the_search(app, win, tree, tmp_path):
    win.navigate(tree)
    run_search(app, win, "alpha")
    assert win.searching
    other = tmp_path.parent / "elsewhere"
    other.mkdir(exist_ok=True)
    win.navigate(str(other))
    app.processEvents()
    assert not win.searching
    assert win.search_edit.text() == ""


def test_activating_a_folder_hit_navigates_into_it(app, win, tree):
    win.navigate(tree)
    run_search(app, win, "web")
    m = win.results_model
    idx = m.item(0, 0).child(0, 0).index()
    win._activate_result(idx)
    app.processEvents()
    assert win.current_dir() == os.path.join(tree, "web")
    assert not win.searching


def test_the_index_serves_results_when_it_covers_the_folder(app, win, tree):
    searchindex.build([tree])
    assert searchindex.covers(tree)
    win.navigate(tree)
    win.search_edit.setText("alpha")
    win._run_search(live=True)
    app.processEvents()
    assert win.searching
    assert "indexed" in win.status.currentMessage()
    assert len(rendered(win)) == 3
    win.search_edit.clear()
    app.processEvents()
