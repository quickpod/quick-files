#!/usr/bin/env python3
"""Persisted UI state for Quick Files (~/.config/quickopen/quick-files.json).

Plain JSON, read once at startup, written on change.  Unknown keys are
preserved so downgrades never destroy a newer version's settings.
"""

from __future__ import annotations

import json
import os
from typing import Any

_DEFAULTS: dict[str, Any] = {
    "view_mode": "details",       # details | list | icons | tiles
    "icon_size": 96,              # icons-view thumbnail edge, px (48..256)
    "show_hidden": False,
    "sort_column": 0,             # 0 name, 1 size, 2 type, 3 modified
    "sort_desc": False,
    "folders_first": True,
    "sidebar_width": 180,
    "window": [1100, 700],
    "theme": "system",            # system | light | dark
    "show_tree": True,            # folder tree under Places (Explorer nav pane) — ON by default (owner, 2026-08-19)
    "preview_pane": False,        # Alt+P
    "columns_hidden": [],         # details columns toggled off (1 size, 2 type, 3 modified)
    "column_widths": [300, 90, 130, 150],   # details column widths, px
    "pinned": [],                 # user-pinned sidebar folders
    "recent": [],                 # recent locations (address-bar dropdown)
    "network_drives": [],         # persistent SMB drives: {server, share, user}
}


def _path() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "quickopen", "quick-files.json")


def load() -> dict[str, Any]:
    cfg = dict(_DEFAULTS)
    try:
        with open(_path(), encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            cfg.update(data)
    except (OSError, ValueError):
        pass
    return cfg


def save(cfg: dict[str, Any]) -> None:
    p = _path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, sort_keys=True)
        os.replace(tmp, p)
    except OSError:
        pass                      # settings are a convenience, never an error
