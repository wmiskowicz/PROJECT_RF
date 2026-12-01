"""Sweeps tab (PLAN.md §12.7, F7): X = any numeric parameter, Pin or VGA code; Y = analytic
metrics or one simulated measurement. Runs in a :class:`TaskWorker`; limit lines dashed."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QCompleter, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QSpinBox, QSplitter, QVBoxLayout, QWidget,
)

from trxsim.analysis import sweep as asw
from trxsim.analysis.sweep import SweepResult
from trxsim.gui.widgets import EngSpinBox
from trxsim.gui.workers import TaskWorker
from trxsim.params import paths
from trxsim.params.schema import ParamSet

DEFAULT_Y = ("rx.iip3_dbm_mingain", "rx.nf_selected_db_maxgain")
COLOURS = ("#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf")


def _row(*widgets: QWidget) -> QWidget:
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    for x in widgets:
        h.addWidget(x)
    return w


class SweepView(QWidget):
    """The Sweeps tab. ``ps_provider() -> (ParamSet, pin_dbm)`` gives the current set."""

    sweepFinished = Signal(object)        # SweepResult or None

    def __init__(self, ps_provider: Callable[[], tuple[ParamSet, float]], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ps_provider = ps_provider
        self.result: SweepResult | None = None
        self.worker: TaskWorker | None = None

        ps, _ = ps_provider()
        self.x_combo = QComboBox()
        self.x_combo.setEditable(True)
        self.x_combo.addItems(asw.x_choices(ps))
        self.x_combo.completer().setFilterMode(Qt.MatchFlag.MatchContains)
        self.x_combo.completer().setCompletionMode(QCompleter.CompletionMode.PopupCompletion)
        self.start = EngSpinBox()
        self.stop = EngSpinBox()
        self.points = QSpinBox()
        self.points.setRange(2, 501)
        self.points.setValue(21)
        self.log_scale = QCheckBox("log")
        self.simulated = QCheckBox("Simulated (behavioural, slower)")
        from trxsim.analysis.tone_plan import DEFAULT_PAIR_HZ
        self.quadrature = QCheckBox("ideal I/Q TX (quadrature)")
        self.quadrature.setToolTip("TX measurements with an ideal I/Q up-mixer (one sideband). "
                                   "With the real mixer of PLAN §2, EVM ≈ 100 % by construction.")
        self.d1 = EngSpinBox("Hz", minimum=0.0)
        self.d2 = EngSpinBox("Hz", minimum=0.0)
        self.d1.setValue(DEFAULT_PAIR_HZ[0])
        self.d2.setValue(DEFAULT_PAIR_HZ[1])
        self.sim_opts = QWidget()
        so = QFormLayout(self.sim_opts)
        so.setContentsMargins(0, 0, 0, 0)
        so.addRow(self.quadrature)
        so.addRow("RX Δ1 / Δ2", _row(self.d1, self.d2))
        self.sim_opts.setVisible(False)
        self.y_filter = QLineEdit()
        self.y_filter.setPlaceholderText("filter metrics…")
        self.y_list = QListWidget()
        self.run_btn = QPushButton("Run sweep")
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.csv_btn = QPushButton("Export CSV…")
        self.csv_btn.setEnabled(False)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, y=True, alpha=0.3)
        self.plot.addLegend(offset=(5, 5))

        form = QFormLayout()
        form.addRow("X", self.x_combo)
        rng = QHBoxLayout()
        for w in (self.start, QLabel("…"), self.stop, QLabel("points"), self.points, self.log_scale):
            rng.addWidget(w)
        form.addRow("Range", rng)
        left = QVBoxLayout()
        left.addLayout(form)
        left.addWidget(self.simulated)
        left.addWidget(self.sim_opts)
        left.addWidget(QLabel("Y (check one or more)"))
        left.addWidget(self.y_filter)
        left.addWidget(self.y_list, 1)
        btns = QHBoxLayout()
        for b in (self.run_btn, self.cancel_btn, self.csv_btn):
            btns.addWidget(b)
        left.addLayout(btns)
        left.addWidget(self.status)
        lw = QWidget()
        lw.setLayout(left)
        split = QSplitter()
        split.addWidget(lw)
        split.addWidget(self.plot)
        split.setSizes([360, 900])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

        self.x_combo.currentTextChanged.connect(self._x_changed)
        self.simulated.toggled.connect(self._fill_y)
        self.simulated.toggled.connect(self.sim_opts.setVisible)
        self.y_filter.textChanged.connect(self._filter_y)
        self.run_btn.clicked.connect(self.run)
        self.cancel_btn.clicked.connect(self.cancel)
        self.csv_btn.clicked.connect(self._export_dialog)
        self._fill_y()
        self.x_combo.setCurrentText("rx.dmix.iip3_vpk")
        self._x_changed(self.x_combo.currentText())

    # ------------------------------------------------------------------------------------
    def _fill_y(self) -> None:
        ps, _ = self._ps_provider()
        self.y_list.clear()
        if self.simulated.isChecked():
            from trxsim.sim.sweep import SIM_MEASUREMENTS
            names, default = list(SIM_MEASUREMENTS), {"rx_gain_db"}
        else:
            names, default = asw.y_choices(ps), set(DEFAULT_Y)
        for n in names:
            it = QListWidgetItem(n)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if n in default else Qt.CheckState.Unchecked)
            self.y_list.addItem(it)
        self._filter_y(self.y_filter.text())

    def _filter_y(self, text: str) -> None:
        t = text.strip().lower()
        for i in range(self.y_list.count()):
            it = self.y_list.item(i)
            it.setHidden(bool(t) and t not in it.text().lower())

    def checked_y(self) -> list[str]:
        """The checked Y names."""
        return [self.y_list.item(i).text() for i in range(self.y_list.count())
                if self.y_list.item(i).checkState() == Qt.CheckState.Checked]

    def set_checked_y(self, names: list[str]) -> None:
        """Check exactly these Y names (tests, presets)."""
        for i in range(self.y_list.count()):
            it = self.y_list.item(i)
            it.setCheckState(Qt.CheckState.Checked if it.text() in names else Qt.CheckState.Unchecked)

    def _x_changed(self, x: str) -> None:
        ps, pin = self._ps_provider()
        if x == asw.X_PIN:
            a, b, unit = -82.0, -30.0, "dBm"
        elif x == asw.X_CODE:
            a, b, unit = 0.0, float(ps.rx.vga.code_max), ""
        else:
            try:
                v = float(paths.get(ps, x))
                unit = paths.meta(x).get("unit", "")
            except (KeyError, AttributeError, TypeError, ValueError):
                return
            a, b = (0.5 * v, 1.5 * v) if v != 0 else (-1.0, 1.0)
            if unit in ("dB", "dBm", "dBc", "dBc/Hz"):
                a, b = v - 3.0, v + 3.0
        for w, val in ((self.start, a), (self.stop, b)):
            w.setUnit(unit)
            w.setValue(val)
        self.points.setValue(int(b - a) + 1 if asw.x_is_int(ps, x) and b - a < 60 else 21)

    # ------------------------------------------------------------------------------------
    def run(self) -> TaskWorker | None:
        """Start the sweep in a worker thread. Returns the worker (None when nothing to do)."""
        if self.worker is not None and self.worker.isRunning():
            return None
        ps, pin = self._ps_provider()
        ps = ps.model_copy(deep=True)
        x, ys = self.x_combo.currentText().strip(), self.checked_y()
        if not ys:
            self.status.setText("check at least one Y")
            return None
        try:
            vals = asw.sweep_points(self.start.value(), self.stop.value(), self.points.value(),
                                    "log" if self.log_scale.isChecked() else "lin", asw.x_is_int(ps, x))
            if x not in (asw.X_PIN, asw.X_CODE):
                paths.get(ps, x)
        except (KeyError, ValueError) as err:
            self.status.setText(f"invalid sweep: {err}")
            return None
        sim = self.simulated.isChecked()
        quad, d1, d2 = self.quadrature.isChecked(), self.d1.value(), self.d2.value()

        def task(progress, cancel):  # noqa: ANN001, ANN202
            if sim:
                from trxsim.sim.sweep import sim_sweep
                return sim_sweep(ps, x, vals, ys, pin_dbm=pin, offset_hz=d1, offset2_hz=d2,
                                 quadrature=quad, progress=progress, cancel=cancel)
            return asw.analytic_sweep(ps, x, vals, ys, pin_dbm=pin, progress=progress, cancel=cancel)

        w = TaskWorker(task, self)
        w.progress.connect(lambda d, t: self.status.setText(f"running… {d}/{t}"))
        w.succeeded.connect(self._done)
        w.failed.connect(lambda msg: (self.status.setText(f"failed: {msg.splitlines()[0]}"), self.sweepFinished.emit(None)))
        w.finished.connect(lambda: (self.run_btn.setEnabled(True), self.cancel_btn.setEnabled(False)))
        self.worker = w
        self.run_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        self.status.setText("running…")
        w.start()
        return w

    def cancel(self) -> None:
        """Stop the running sweep (partial results are kept)."""
        if self.worker is not None:
            self.worker.cancel()

    def _done(self, res: SweepResult) -> None:
        self.result = res
        self.csv_btn.setEnabled(True)
        self.plot_result(res)
        msg = f"{res.x.size} points"
        if res.errors:
            msg += f"; {len(res.errors)} warning(s): {res.errors[0]}"
        for n in res.notes:
            msg += f"\nNote: {n}"
        self.status.setText(msg)
        self.status.setStyleSheet("color: #8a6d00" if res.notes else "")
        self.sweepFinished.emit(res)

    def plot_result(self, res: SweepResult) -> None:
        """Curves per Y and the requirement limits as dashed lines."""
        self.plot.clear()
        self.plot.addLegend(offset=(5, 5))
        self.plot.setLogMode(x=self.log_scale.isChecked(), y=False)
        self.plot.setLabel("bottom", res.x_name, units=None if not res.x_unit else res.x_unit)
        for k, (name, y) in enumerate(res.y.items()):
            col = COLOURS[k % len(COLOURS)]
            ok = np.isfinite(y)
            self.plot.plot(res.x[ok], y[ok], pen=pg.mkPen(col, width=2), symbol="o", symbolSize=5,
                           symbolBrush=col, name=name)
            for ln in res.limits.get(name, ()):
                levels = ln.limit if isinstance(ln.limit, tuple) else (ln.limit,)
                for lv in levels:
                    line = pg.InfiniteLine(pos=float(lv), angle=0, pen=pg.mkPen(col, width=1, style=Qt.PenStyle.DashLine),
                                           label=f"{ln.req_id} {ln.op} {lv:g}",
                                           labelOpts={"position": 0.05, "color": col})
                    self.plot.addItem(line)

    def _export_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export sweep", "sweep.csv", "CSV (*.csv)")
        if path:
            self.export_csv(path)

    def export_csv(self, path: str | Path) -> None:
        """Write the last result as CSV."""
        if self.result is not None:
            Path(path).write_text(self.result.to_csv(), encoding="utf-8")
