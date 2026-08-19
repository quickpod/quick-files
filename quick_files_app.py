#!/usr/bin/env python3
"""Quick Files launcher (the deb's /usr/bin wrapper Exec's this)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from quickfiles.gui import main   # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
