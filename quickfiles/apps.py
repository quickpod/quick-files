#!/usr/bin/env python3
"""Installed-application index for the 'Open with' menu.

Parses freedesktop .desktop entries (no external deps), honours
mimeapps.list defaults/associations, and launches apps with the selected
files substituted into the Exec field codes.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from typing import NamedTuple, Optional


class DesktopApp(NamedTuple):
    app_id: str          # 'org.kde.gwenview.desktop'
    name: str
    exec_line: str
    icon: str
    mimes: frozenset
    terminal: bool


def _data_dirs() -> list[str]:
    dirs = [os.environ.get("XDG_DATA_HOME")
            or os.path.expanduser("~/.local/share")]
    dirs += (os.environ.get("XDG_DATA_DIRS")
             or "/usr/local/share:/usr/share").split(":")
    return [d for d in dirs if d]


def _config_dirs() -> list[str]:
    dirs = [os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")]
    dirs += (os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg").split(":")
    return [d for d in dirs if d]


def _parse_desktop(path: str) -> Optional[dict]:
    """The [Desktop Entry] group as a dict (localized keys ignored)."""
    entry: dict = {}
    in_entry = False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if line.startswith("["):
                    in_entry = line == "[Desktop Entry]"
                    continue
                if not in_entry or "=" not in line or line.startswith("#"):
                    continue
                key, _, val = line.partition("=")
                key = key.strip()
                if "[" in key:                       # Name[de] etc.
                    continue
                entry.setdefault(key, val.strip())
    except OSError:
        return None
    return entry or None


class AppIndex:
    """Scan once, query many times.  Call :meth:`refresh` to rescan."""

    def __init__(self):
        self._apps: dict[str, DesktopApp] = {}
        self._defaults: dict[str, list[str]] = {}    # mime -> [app ids]
        self._added: dict[str, list[str]] = {}
        self.refresh()

    def refresh(self) -> None:
        self._apps.clear()
        # LAST dir wins in XDG precedence order reversed -> scan system first,
        # user last, so user entries override system ones with the same id.
        for base in reversed(_data_dirs()):
            appdir = os.path.join(base, "applications")
            try:
                names = os.listdir(appdir)
            except OSError:
                continue
            for name in sorted(names):
                if not name.endswith(".desktop"):
                    continue
                e = _parse_desktop(os.path.join(appdir, name))
                if not e or e.get("Type", "Application") != "Application":
                    continue
                if e.get("NoDisplay") == "true" or e.get("Hidden") == "true":
                    continue
                ex = e.get("Exec", "")
                if not ex:
                    continue
                tryexec = e.get("TryExec")
                if tryexec and not _which(tryexec):
                    continue
                mimes = frozenset(m for m in e.get("MimeType", "").split(";") if m)
                self._apps[name] = DesktopApp(
                    name, e.get("Name", name[:-len(".desktop")]), ex,
                    e.get("Icon", ""), mimes, e.get("Terminal") == "true")
        self._defaults.clear()
        self._added.clear()
        for base in reversed(_config_dirs()):
            self._read_mimeapps(os.path.join(base, "mimeapps.list"))
        # legacy location
        for base in reversed(_data_dirs()):
            self._read_mimeapps(os.path.join(base, "applications", "mimeapps.list"))

    def _read_mimeapps(self, path: str) -> None:
        section = ""
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if line.startswith("["):
                        section = line
                        continue
                    if "=" not in line or line.startswith("#"):
                        continue
                    mime, _, ids = line.partition("=")
                    ids = [i for i in ids.strip().split(";") if i]
                    if section == "[Default Applications]":
                        self._defaults[mime.strip()] = ids
                    elif section == "[Added Associations]":
                        self._added.setdefault(mime.strip(), []).extend(ids)
        except OSError:
            pass

    # -- queries -------------------------------------------------------------

    def all_apps(self) -> list[DesktopApp]:
        return sorted(self._apps.values(), key=lambda a: a.name.lower())

    def default_for(self, mime: str) -> Optional[DesktopApp]:
        for app_id in self._defaults.get(mime, []):
            if app_id in self._apps:
                return self._apps[app_id]
        return None

    def apps_for(self, mime: str) -> list[DesktopApp]:
        """Default first, then associated, then any handler that declares the
        mime (or its 'major/*' wildcard)."""
        out: list[DesktopApp] = []
        seen: set[str] = set()

        def add(app: Optional[DesktopApp]):
            if app and app.app_id not in seen:
                seen.add(app.app_id)
                out.append(app)

        add(self.default_for(mime))
        for app_id in self._added.get(mime, []):
            add(self._apps.get(app_id))
        major = mime.partition("/")[0] + "/*"
        for app in self.all_apps():
            if mime in app.mimes or major in app.mimes:
                add(app)
        return out

    # -- launching -----------------------------------------------------------

    @staticmethod
    def launch(app: DesktopApp, paths: list[str]) -> None:
        subprocess.Popen(build_command(app, paths),
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def build_command(app: DesktopApp, paths: list[str]) -> list[str]:
    """Expand the Exec field codes (%f/%F/%u/%U; %i/%c/%k dropped)."""
    from urllib.request import pathname2url
    argv = shlex.split(app.exec_line)
    out: list[str] = []
    consumed = False
    for a in argv:
        if a in ("%f", "%F"):
            out.extend(paths if a == "%F" else paths[:1])
            consumed = True
        elif a in ("%u", "%U"):
            uris = ["file://" + pathname2url(p) for p in paths]
            out.extend(uris if a == "%U" else uris[:1])
            consumed = True
        elif a in ("%i", "%c", "%k", "%d", "%D", "%n", "%N", "%v", "%m"):
            continue
        else:
            out.append(a.replace("%%", "%"))
    if not consumed and paths:
        out.extend(paths)
    if app.terminal:
        term = _which("aiquick-terminal") or _which("konsole") \
            or _which("x-terminal-emulator") or _which("xterm")
        if term:
            out = [term, "-e"] + out
    return out


def _which(prog: str) -> Optional[str]:
    import shutil
    return shutil.which(prog)
