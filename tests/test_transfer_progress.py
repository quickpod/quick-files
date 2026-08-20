"""Progress reporting survives large copies.

The regression here was visible rather than subtle: a 356 GB copy reported
"-343035993 B of 356 GB" with the bar pinned at 0%.  PyQt maps a bare ``int``
in a signal signature onto C++ ``int``, so every byte count wrapped at 2 GiB.
"""

from __future__ import annotations

import os
import re
import tempfile

import pytest

pytest.importorskip("PyQt5.QtWidgets")

_SANDBOX = tempfile.mkdtemp()
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["XDG_CONFIG_HOME"] = os.path.join(_SANDBOX, "cfg")
os.environ["XDG_CACHE_HOME"] = os.path.join(_SANDBOX, "cache")

from PyQt5.QtWidgets import QApplication, QProgressDialog  # noqa: E402

from quickfiles import fileops                             # noqa: E402
from quickfiles.gui import MainWindow, TransferWorker      # noqa: E402

TWO_GIB = 2 ** 31


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_byte_counts_past_2gib_survive_the_signal(app):
    """The exact failure from the field: 3.95 GB arriving as -343035993."""
    w = TransferWorker(fileops.TransferPlan(), False)
    seen = []
    w.progress.connect(lambda *a: seen.append(a))

    big = 3_951_931_303                       # what "-343035993" really was
    w.progress.emit(1167, big, "20151119_154227000_iOS.MOV", 0.0, -1.0)
    app.processEvents()

    assert seen, "no progress signal delivered"
    files_done, bytes_done, name, _rate, _eta = seen[0]
    assert bytes_done == big
    assert bytes_done > 0
    assert files_done == 1167


def test_a_356gb_total_stays_positive(app):
    w = TransferWorker(fileops.TransferPlan(), False)
    seen = []
    w.progress.connect(lambda *a: seen.append(a))
    for mult in (1, 10, 100, 356):
        w.progress.emit(1, mult * (1024 ** 3), "big.bin", 0.0, -1.0)
    app.processEvents()
    assert all(b > 0 for _f, b, _n, _r, _e in seen)
    assert seen[-1][1] == 356 * 1024 ** 3


def test_tick_clamps_and_never_shows_a_negative_bar(app):
    """A bad count must not silently render as a bar sitting at zero."""
    dlg = QProgressDialog("", "Cancel", 0, 1000, None)
    dlg.setAutoReset(False)          # as _plan_ready configures it
    dlg.setAutoClose(False)
    total = 356 * 1024 ** 3

    MainWindow._transfer_tick(dlg, "Copying", 10, -343035993,
                              "x.MOV", 0.0, -1.0, 4992, total)
    assert dlg.value() == 0                   # clamped, not negative

    MainWindow._transfer_tick(dlg, "Copying", 2496, total // 2,
                              "x.MOV", 0.0, -1.0, 4992, total)
    assert 495 <= dlg.value() <= 505          # ~50% of 1000

    MainWindow._transfer_tick(dlg, "Copying", 4992, total * 2,
                              "x.MOV", 0.0, -1.0, 4992, total)
    assert dlg.value() == 1000                # clamped at the top too


def test_tick_shows_sub_one_percent_progress(app):
    """A 356 GB copy is 'stuck at 0%' for its first 3.5 GB without this."""
    dlg = QProgressDialog("", "Cancel", 0, 1000, None)
    total = 356 * 1024 ** 3
    MainWindow._transfer_tick(dlg, "Copying", 40, int(total * 0.004),
                              "x.MOV", 0.0, -1.0, 4992, total)
    assert re.search(r"\(0\.\d%\)", dlg.labelText()), dlg.labelText()


def test_tick_reports_rate_and_eta(app):
    dlg = QProgressDialog("", "Cancel", 0, 1000, None)
    total = 1000 * 1024 ** 2
    MainWindow._transfer_tick(dlg, "Copying", 5, 100 * 1024 ** 2,
                              "x.bin", 10 * 1024 ** 2, 90.0, 50, total)
    text = dlg.labelText()
    assert "/s" in text
    assert "remaining" in text

    MainWindow._transfer_tick(dlg, "Copying", 1, 1024, "x.bin",
                              0.0, -1.0, 50, total)
    assert "Estimating time" in dlg.labelText()
