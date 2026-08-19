# Quick Files

The Quick OS file manager — a from-scratch replacement for Dolphin,
benchmarked against Windows File Explorer, feature for feature.

* **Tabs** — Ctrl+T / Ctrl+W / Ctrl+Tab, middle-click a folder for a
  background tab, Ctrl+Shift+T reopens the last closed tab.
* **Views**: Details (sortable; columns toggleable and resizable, widths
  persist, "Size All Columns to Fit"), List, **Tiles**, and Icons with live
  image **and video** thumbnails at Small / Medium / Large / Extra-large.
  One-click view switcher buttons in the toolbar and status bar; Ctrl+wheel
  cycles the view levels exactly like Explorer; Ctrl+1..4 and
  Ctrl+Shift+1..7 jump directly.
* **Navigation**: Back / Forward / Up, breadcrumbs with per-crumb chevron
  menus, editable path (Ctrl+L / Alt+D / F4) with autocompletion, a
  recent-locations dropdown, a real folder tree (the Explorer navigation
  pane), per-folder filter (Ctrl+F).
* **Search**: recursive search (F3 / Ctrl+Shift+F) backed by a background
  **name index** (SQLite) — results are instant, per-keystroke, on indexed
  folders; live scan everywhere else. The index rebuilds itself when stale.
* **File operations**: cut / copy / paste interoperating with other Linux
  file managers, Explorer-style conflict dialog (Replace / Skip / Keep
  both — apply to all), **multi-level undo/redo** (Ctrl+Z / Ctrl+Y), drag &
  drop, inline F2 rename that pre-selects the stem, batch rename, Open
  With, Compress to ZIP, Extract Here / Extract to folder, Create shortcut,
  Copy as path (Ctrl+Shift+C), New-from-Templates, properties with
  permissions editing, Open Terminal Here. Deleting system files outside
  your home always warns first.
* **Trash**: Delete → trash with undo, Restore from the trash view, Empty
  Trash (File menu, trash view, sidebar).
* **Network**: SMB shares appear in the sidebar (both gvfs and kernel cifs
  mounts); **Map Network Drive** connects `smb://server/share` with
  optional saved credentials (mode-0600 files) and reconnects persistent
  drives at startup — gvfs when available, `pkexec mount.cifs` as the
  fallback.
* **Panes**: preview pane (Alt+P) for images, video stills and text;
  pinnable sidebar folders.
* **Neutral by design**: quiet grays, hairline separators, hand-drawn
  monochrome toolbar glyphs tinted from the palette so they stay clearly
  visible in both the light and dark themes.

Run from source: `python3 quick_files_app.py` (needs `python3-pyqt5`;
`ffmpegthumbnailer` enables video thumbnails, `gvfs-backends` /
`cifs-utils` enable network drives).

100% AI-built, open source, published on [QuickOpen](https://quickopen.ai).
