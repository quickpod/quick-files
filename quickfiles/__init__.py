"""quickfiles -- the Quick OS file manager.

A from-scratch replacement for Dolphin, benchmarked against **Windows File
Explorer**: the daily-use feature set (navigation history, breadcrumb address
bar, Details / List / Icons views, auto thumbnails with size options, cut /
copy / paste that interoperates with other file managers, drag and drop,
inline rename, trash, properties) in a deliberately **neutral** dress -- the
chrome stays quiet grays so the emphasis lands on the files and folders, not
on the application around them.

Package layout:

    fileops.py    pure file-system logic (sizes, trash+restore, unique names,
                  archives, search, templates, batch rename)
    places.py     XDG user directories + mounted volumes for the sidebar
    netmounts.py  SMB network drives (list / mount / persist / credentials)
    apps.py       installed-application index for 'Open with'
    guiconfig.py  persisted UI state (view mode, thumbnail size, sort, ...)
    thumbs.py     threaded thumbnail loader with a disk cache
    gui.py        the PyQt5 application (imports the above, never re-implements)

The GUI degrades gracefully: ``main()`` prints a note and returns 0 when
PyQt5 or a display is unavailable, so importing the package never crashes a
headless machine.  Every core operation raises :class:`QuickFilesError` (and
only that) on failure.

100% AI-built, open source, published on QuickOpen (quickopen.ai).
"""

from __future__ import annotations

__version__ = "1.6.1"


class QuickFilesError(Exception):
    """The only exception the quickfiles core raises."""
