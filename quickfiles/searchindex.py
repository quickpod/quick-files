#!/usr/bin/env python3
"""File-name index for instant search (the Windows-Search analogue).

A flat SQLite table of (name, path, is_dir) under the user's indexed roots
(home by default), rebuilt in the background when stale.  Queries are a
single indexed LIKE scan -- instant against hundreds of thousands of rows,
versus a live os.walk that can take minutes on a big home.

Rebuilds write to a temp database and os.replace() it in, so a reader never
sees a half-built index.  Hidden directories are skipped (searching hidden
files falls back to the live walker in the GUI).

GUI-free and unit-tested; the GUI owns *when* to rebuild (staleness policy)
and runs :func:`build` on a worker thread.
"""

from __future__ import annotations

import os
import sqlite3
import time
from typing import Callable, Optional

_MAX_AGE = 24 * 3600          # default staleness horizon for auto-rebuilds


def db_path() -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
    d = os.path.join(base, "quickopen", "quick-files")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, "name-index.db")


def default_roots() -> list[str]:
    return [os.path.expanduser("~")]


def build(roots: Optional[list[str]] = None,
          should_stop: Optional[Callable[[], bool]] = None) -> int:
    """(Re)build the index; returns the number of entries.  Atomic: the old
    index keeps serving until the new one is complete."""
    roots = [os.path.abspath(r) for r in (roots or default_roots())
             if os.path.isdir(r)]
    tmp = db_path() + ".build"
    try:
        os.unlink(tmp)
    except OSError:
        pass
    con = sqlite3.connect(tmp)
    try:
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("PRAGMA synchronous=OFF")
        con.execute("CREATE TABLE files (name TEXT, path TEXT, is_dir INT)")
        con.execute("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)")
        n = 0
        batch: list[tuple[str, str, int]] = []
        for root in roots:
            for cur, dnames, fnames in os.walk(root, onerror=lambda e: None):
                if should_stop and should_stop():
                    con.close()
                    os.unlink(tmp)
                    return 0
                dnames[:] = [d for d in dnames if not d.startswith(".")]
                for name in dnames:
                    batch.append((name.casefold(), os.path.join(cur, name), 1))
                for name in fnames:
                    if name.startswith("."):
                        continue
                    batch.append((name.casefold(), os.path.join(cur, name), 0))
                if len(batch) >= 5000:
                    con.executemany("INSERT INTO files VALUES (?,?,?)", batch)
                    n += len(batch)
                    batch = []
        if batch:
            con.executemany("INSERT INTO files VALUES (?,?,?)", batch)
            n += len(batch)
        con.execute("CREATE INDEX idx_name ON files(name)")
        con.execute("INSERT INTO meta VALUES ('built_at', ?)",
                    (str(time.time()),))
        con.execute("INSERT INTO meta VALUES ('roots', ?)",
                    ("\n".join(roots),))
        con.commit()
    finally:
        con.close()
    os.replace(tmp, db_path())
    return n


def built_at() -> Optional[float]:
    try:
        con = sqlite3.connect(db_path())
        try:
            row = con.execute(
                "SELECT value FROM meta WHERE key='built_at'").fetchone()
        finally:
            con.close()
        return float(row[0]) if row else None
    except (sqlite3.Error, ValueError, OSError):
        return None


def indexed_roots() -> list[str]:
    try:
        con = sqlite3.connect(db_path())
        try:
            row = con.execute(
                "SELECT value FROM meta WHERE key='roots'").fetchone()
        finally:
            con.close()
        return row[0].split("\n") if row and row[0] else []
    except (sqlite3.Error, OSError):
        return []


def is_stale(max_age: float = _MAX_AGE) -> bool:
    ts = built_at()
    return ts is None or (time.time() - ts) > max_age


def covers(root: str) -> bool:
    """Is *root* inside one of the indexed roots?"""
    root = os.path.abspath(root)
    for r in indexed_roots():
        if root == r or root.startswith(r.rstrip("/") + "/"):
            return True
    return False


def query(term: str, under: str, limit: int = 5000,
          verify: bool = True) -> list[str]:
    """Paths whose NAME contains *term* (case-insensitive) under *under*.
    ``verify`` drops entries deleted since the index was built."""
    term = term.casefold()
    if not term:
        return []
    esc = (term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_"))
    under = os.path.abspath(under).rstrip("/")
    upat = (under.replace("\\", "\\\\").replace("%", r"\%")
            .replace("_", r"\_")) + "/%"
    try:
        con = sqlite3.connect(db_path())
        try:
            rows = con.execute(
                r"SELECT path FROM files WHERE name LIKE ? ESCAPE '\' "
                r"AND path LIKE ? ESCAPE '\' LIMIT ?",
                (f"%{esc}%", upat, limit)).fetchall()
        finally:
            con.close()
    except (sqlite3.Error, OSError):
        return []
    paths = [r[0] for r in rows]
    if verify:
        paths = [p for p in paths if os.path.lexists(p)]
    return paths


def group_by_folder(paths: list[str], root: str) -> list[tuple]:
    """Group result *paths* under their containing folder, for a results tree.

    Returns ``[(label, folder_abspath, [(name, abspath, is_dir), ...]), ...]``.
    Folders are ordered shallowest-first then alphabetically, so the tree reads
    top-down like the filesystem does; entries within a folder sort by name.
    ``label`` is the folder's path relative to *root* -- the root itself is
    labelled with its own basename rather than ``"."``, which tells a user
    nothing about where the hit lives.

    Kept here rather than in the GUI because it is the part worth testing: the
    view that renders it is a QStandardItemModel with no logic of its own.
    """
    root = os.path.abspath(root).rstrip("/") or "/"
    groups: dict[str, list[str]] = {}
    for p in paths:
        groups.setdefault(os.path.dirname(os.path.abspath(p)), []).append(p)

    def label_for(folder: str) -> str:
        rel = os.path.relpath(folder, root)
        if rel == ".":
            return os.path.basename(root) or root
        return rel

    def order(folder: str):
        # the root's own hits always head the tree; below it, shallower first
        rel = os.path.relpath(folder, root)
        if rel == ".":
            return (0, 0, "")
        return (1, rel.count("/"), rel.casefold())

    out = []
    for folder in sorted(groups, key=order):
        entries = []
        for p in sorted(groups[folder], key=lambda q: os.path.basename(q).casefold()):
            entries.append((os.path.basename(p), p, os.path.isdir(p)))
        out.append((label_for(folder), folder, entries))
    return out
