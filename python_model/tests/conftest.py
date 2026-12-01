"""Shared pytest setup: Qt runs headless for the GUI tests (no pytest-qt needed)."""

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402


@pytest.fixture(scope="session")
def qapp():
    """One QApplication for the whole session."""
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


def wait_until(cond, timeout_s: float = 10.0) -> bool:
    """Process Qt events until ``cond()`` is true (or the timeout). Returns the final value."""
    from PySide6.QtWidgets import QApplication

    t0 = time.monotonic()
    while time.monotonic() - t0 < timeout_s:
        QApplication.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    QApplication.processEvents()
    return bool(cond())
