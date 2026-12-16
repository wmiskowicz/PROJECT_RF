"""Helpers shared by the GUI tests."""

import time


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
