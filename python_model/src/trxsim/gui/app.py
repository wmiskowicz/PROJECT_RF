"""GUI entry point (``trxsim-gui``)."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    """Start the GUI. An optional first argument is a parameter file to open."""
    import pyqtgraph as pg
    from PySide6.QtWidgets import QApplication

    from trxsim.gui.main_window import MainWindow

    args = list(sys.argv if argv is None else argv)
    app = QApplication.instance() or QApplication(args)
    app.setOrganizationName("trxsim")
    app.setApplicationName("trxsim-gui")
    pg.setConfigOptions(antialias=False, background="w", foreground="k")
    win = MainWindow()
    if len(args) > 1:
        win.open_path(args[1])
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
