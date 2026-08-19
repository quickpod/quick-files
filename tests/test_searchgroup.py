"""Grouping search hits into the results tree."""

from __future__ import annotations

import os

from quickfiles import searchindex


def test_hits_are_grouped_under_their_folder():
    root = "/home/u/proj"
    groups = searchindex.group_by_folder(
        [f"{root}/web/alpha.js", f"{root}/web/alpha.css", f"{root}/docs/alpha.md"],
        root)
    assert [g[0] for g in groups] == ["docs", "web"]
    assert [e[0] for e in groups[1][2]] == ["alpha.css", "alpha.js"]


def test_root_level_hits_are_labelled_with_the_folder_name():
    """'.' would tell the user nothing about where the hit lives."""
    groups = searchindex.group_by_folder(["/home/u/proj/alpha.txt"], "/home/u/proj")
    assert groups[0][0] == "proj"


def test_shallower_folders_come_first():
    root = "/r"
    groups = searchindex.group_by_folder(
        [f"{root}/a/b/c/deep.txt", f"{root}/top.txt", f"{root}/a/mid.txt"], root)
    assert [g[0] for g in groups] == ["r", "a", "a/b/c"]


def test_ordering_is_case_insensitive():
    root = "/r"
    groups = searchindex.group_by_folder(
        [f"{root}/Zeta/x.txt", f"{root}/alpha/y.txt"], root)
    assert [g[0] for g in groups] == ["alpha", "Zeta"]


def test_entries_report_whether_they_are_directories(tmp_path):
    (tmp_path / "sub").mkdir()
    (tmp_path / "file.txt").write_text("x")
    groups = searchindex.group_by_folder(
        [str(tmp_path / "sub"), str(tmp_path / "file.txt")], str(tmp_path))
    kinds = {name: is_dir for name, _p, is_dir in groups[0][2]}
    assert kinds == {"sub": True, "file.txt": False}


def test_a_trailing_slash_on_root_does_not_change_labels():
    a = searchindex.group_by_folder(["/r/web/x.txt"], "/r")
    b = searchindex.group_by_folder(["/r/web/x.txt"], "/r/")
    assert a[0][0] == b[0][0] == "web"


def test_empty_input_gives_no_groups():
    assert searchindex.group_by_folder([], "/r") == []
