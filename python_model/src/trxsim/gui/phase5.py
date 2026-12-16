"""Phase 5 GUI entries (PLAN.md §12.8): tone-plan tab, Compare, Monte Carlo, Sensitivity,
Interface check. Each one calls only the public engine functions; slow work runs in a
:class:`TaskWorker`."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QGridLayout, QHBoxLayout,
    QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox, QSplitter, QTableWidget,
    QVBoxLayout, QWidget,
)

from trxsim.analysis import compute_budget, evaluate
from trxsim.analysis import filters, montecarlo, sensitivity, tone_plan
from trxsim.analysis.interfaces import check_interfaces
from trxsim.analysis.sweep import y_choices
from trxsim.gui.budget_view import _fill, _table
from trxsim.gui.widgets import EngSpinBox
from trxsim.gui.workers import TaskWorker
from trxsim.params import io
from trxsim.params.schema import ParamSet, effective_set
from trxsim.report.latex_export import changelog

RED = QColor("#c62828")
AMBER = QColor("#8a6d00")
GREEN = QColor("#1a7f37")
GREY = QColor("#777777")
_KIND_HEIGHT = {"fund": 1.0, "im3": 0.7, "im2": 0.55, "hd2": 0.45, "hd3": 0.4, "dc": 0.3,
                "image": 0.6, "lo": 0.8, "sideband": 0.9}


def _left(t: QTableWidget, *cols: int) -> None:
    """Left-align text columns (``_fill`` right-aligns every column after the first)."""
    for i in range(t.rowCount()):
        for j in cols:
            it = t.item(i, j)
            if it is not None:
                it.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)


def _colour_row(t: QTableWidget, row: int, colour: QColor) -> None:
    for j in range(t.columnCount()):
        it = t.item(row, j)
        if it is not None:
            it.setForeground(colour)


# =========================================================================================
# Tone plan (tab)
# =========================================================================================

class TonePlanView(QWidget):
    """Two-tone product map with collision flags and a frequency ruler (F8)."""

    #: ``(mode, f1_hz, f2_hz)`` when the user asks to use the pair for the simulation.
    useForSimulation = Signal(str, float, float)

    def __init__(self, ps_provider, parent: QWidget | None = None) -> None:  # noqa: ANN001
        super().__init__(parent)
        self._ps_provider = ps_provider
        self.plan: tone_plan.TonePlan | None = None
        self.mode = QComboBox()
        self.mode.addItems(["RX (Δ1, Δ2 from the LO)", "TX (baseband tones)"])
        self.f1 = EngSpinBox("Hz", minimum=0.0)
        self.f2 = EngSpinBox("Hz", minimum=0.0)
        self.t_meas = EngSpinBox("s", minimum=1e-9)
        self.f1.setValue(tone_plan.DEFAULT_PAIR_HZ[0])
        self.f2.setValue(tone_plan.DEFAULT_PAIR_HZ[1])
        ps, _ = ps_provider()
        self.t_meas.setValue(ps.sim.t_meas_s)
        self.use_btn = QPushButton("Use for simulation")
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.table = _table(["Product", "f [MHz]", "Kind", "Domain"])
        self.flags = QPlainTextEdit()
        self.flags.setReadOnly(True)
        self.flags.setMaximumHeight(110)
        self.ruler = pg.PlotWidget()
        self.ruler.setLabel("bottom", "f", units="Hz")
        self.ruler.hideAxis("left")
        self.ruler.showGrid(x=True, alpha=0.3)

        form = QFormLayout()
        form.addRow("Mode", self.mode)
        form.addRow("Δ1 / f1", self.f1)
        form.addRow("Δ2 / f2", self.f2)
        form.addRow("t_meas (sets the bin)", self.t_meas)
        left = QVBoxLayout()
        left.addLayout(form)
        left.addWidget(self.use_btn)
        left.addWidget(self.summary)
        left.addWidget(self.table, 1)
        lw = QWidget()
        lw.setLayout(left)
        right = QVBoxLayout()
        right.addWidget(self.ruler, 1)
        right.addWidget(QLabel("Flags"))
        right.addWidget(self.flags)
        rw = QWidget()
        rw.setLayout(right)
        split = QSplitter()
        split.addWidget(lw)
        split.addWidget(rw)
        split.setSizes([420, 800])
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

        for w in (self.f1, self.f2, self.t_meas):
            w.valueChanged.connect(lambda _v: self.update_plan())
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.use_btn.clicked.connect(
            lambda: self.useForSimulation.emit(self.mode_key(), self.f1.value(), self.f2.value()))
        self.update_plan()

    def mode_key(self) -> str:
        """``"rx"`` or ``"tx"``."""
        return "rx" if self.mode.currentIndex() == 0 else "tx"

    def _mode_changed(self, _i: int) -> None:
        a, b = tone_plan.DEFAULT_PAIR_HZ if self.mode_key() == "rx" else (1.0e6, 1.5e6)
        self.f1.setValue(a)
        self.f2.setValue(b)
        self.update_plan()

    def set_pair(self, mode: str, f1_hz: float, f2_hz: float) -> None:
        """Set mode and frequencies programmatically and recompute."""
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(0 if mode == "rx" else 1)
        self.mode.blockSignals(False)
        self.f1.setValue(f1_hz)
        self.f2.setValue(f2_hz)
        self.update_plan()

    def update_plan(self) -> None:
        """Recompute the product map (analytic, instant)."""
        ps, _ = self._ps_provider()
        try:
            fn = tone_plan.rx_tone_plan if self.mode_key() == "rx" else tone_plan.tx_tone_plan
            plan = fn(ps, self.f1.value(), self.f2.value(), self.t_meas.value())
        except (ValueError, ZeroDivisionError) as err:
            self.summary.setText(f"invalid: {err}")
            return
        self.plan = plan
        flagged = {n for f in plan.flags for n in f.products}
        _fill(self.table, [[p.name, f"{p.f_hz / 1e6:.6g}", p.kind, p.domain] for p in plan.products])
        _left(self.table, 2, 3)
        for i, p in enumerate(plan.products):
            if p.name in flagged:
                _colour_row(self.table, i, RED)
        self.flags.setPlainText("\n".join(f"{f.kind}: {f.message}" for f in plan.flags) or "no collisions")
        self.summary.setText(("OK: no collisions" if plan.ok else f"{len(plan.flags)} flag(s)")
                             + f" · bin {plan.bin_hz / 1e3:g} kHz")
        self.summary.setStyleSheet(f"color: {(GREEN if plan.ok else RED).name()}")
        self._draw_ruler(plan, flagged, ps)

    def _draw_ruler(self, plan: tone_plan.TonePlan, flagged: set[str], ps: ParamSet) -> None:
        self.ruler.clear()
        f_lo = effective_set(ps).lo.f_hz
        self.ruler.setLabel("bottom", "f (BB)  /  f − f_LO (RF products)", units="Hz")
        for p in plan.products:
            x = p.f_hz - f_lo if p.domain == "rf" else p.f_hz     # one MHz-scale axis for both
            h = _KIND_HEIGHT.get(p.kind, 0.5)
            col = RED if p.name in flagged else (QColor("#1f77b4") if p.kind == "fund" else GREY)
            style = Qt.PenStyle.DotLine if p.domain == "rf" else Qt.PenStyle.SolidLine
            self.ruler.plot([x, x], [0, h], pen=pg.mkPen(col, width=3 if p.kind == "fund" else 2, style=style))
            t = pg.TextItem(p.name, color=col, anchor=(0.5, 1.0), angle=0)
            t.setPos(x, h + 0.02)
            self.ruler.addItem(t)
        if self.mode_key() == "rx":
            eff = effective_set(ps)
            for f, label in ((filters.ac_fc_hz(eff.rx.ac), "AC corner"), (eff.rx.lpf.fc_hz, "LPF fc")):
                if f:
                    self.ruler.addItem(pg.InfiniteLine(pos=f, angle=90, label=label,
                                                       pen=pg.mkPen(AMBER, style=Qt.PenStyle.DashLine),
                                                       labelOpts={"position": 0.95, "color": AMBER}))
        self.ruler.setYRange(0, 1.25)


# =========================================================================================
# Compare
# =========================================================================================

class CompareDialog(QDialog):
    """Two sets → diff table, side-by-side requirements and ``\\change{}`` lines (F9)."""

    def __init__(self, current: ParamSet, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Compare parameter sets")
        self.resize(1100, 750)
        self.a: ParamSet = current.model_copy(deep=True)
        self.b: ParamSet = io.load_default()
        self.a_label = QLabel("A: current set")
        self.b_label = QLabel("B: LaTeX defaults (latex_v0_4)")
        a_btn, b_btn = QPushButton("A from file…"), QPushButton("B from file…")
        a_cur = QPushButton("A = current")
        self.reason = QLineEdit()
        self.reason.setPlaceholderText("reason for \\change{} (optional)")
        self.diff_table = _table(["Parameter", "A", "B"])
        self.req_table = _table(["ID", "Requirement", "A", "B", "Status A", "Status B"])
        self.change_text = QPlainTextEdit()
        self.change_text.setReadOnly(True)
        copy_btn = QPushButton("Copy as \\change{}")
        self._current = current

        top = QGridLayout()
        top.addWidget(self.a_label, 0, 0)
        top.addWidget(a_btn, 0, 1)
        top.addWidget(a_cur, 0, 2)
        top.addWidget(self.b_label, 1, 0)
        top.addWidget(b_btn, 1, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.diff_table)
        split.addWidget(self.req_table)
        split.addWidget(self.change_text)
        lay.addWidget(split, 1)
        row = QHBoxLayout()
        row.addWidget(self.reason, 1)
        row.addWidget(copy_btn)
        lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        a_btn.clicked.connect(lambda: self._pick("a"))
        b_btn.clicked.connect(lambda: self._pick("b"))
        a_cur.clicked.connect(lambda: self.set_sets(self._current.model_copy(deep=True), self.b, "current set", None))
        self.reason.textChanged.connect(lambda _t: self._update_changes())
        copy_btn.clicked.connect(lambda: QGuiApplication.clipboard().setText(self.change_text.toPlainText()))
        self.set_sets(self.a, self.b, "current set", "LaTeX defaults (latex_v0_4)")

    def _pick(self, which: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self, f"Set {which.upper()}", "", "YAML (*.yaml *.yml)")
        if not path:
            return
        try:
            ps = io.load(path)
        except (io.ParamsError, OSError, ValueError) as err:
            self.change_text.setPlainText(f"cannot open {path}: {err}")
            return
        if which == "a":
            self.set_sets(ps, self.b, Path(path).name, None)
        else:
            self.set_sets(self.a, ps, None, Path(path).name)

    def set_sets(self, a: ParamSet, b: ParamSet, a_name: str | None, b_name: str | None) -> None:
        """Compare ``a`` with ``b`` and fill the tables."""
        self.a, self.b = a, b
        if a_name:
            self.a_label.setText(f"A: {a_name}")
        if b_name:
            self.b_label.setText(f"B: {b_name}")
        self.diff = io.diff(a, b)
        _fill(self.diff_table, [[p, str(x), str(y)] for p, x, y in self.diff])
        _left(self.diff_table, 1, 2)
        ra = {r.id: r for r in evaluate(a, compute_budget(a))}
        rb = {r.id: r for r in evaluate(b, compute_budget(b))}

        def f(v: float | None) -> str:
            return "–" if v is None else f"{v:.4g}"

        rows, changed = [], []
        for k, r in ra.items():
            s = rb[k]
            rows.append([k, r.text, f(r.value), f(s.value), r.status, s.status])
            changed.append(r.status != s.status)
        _fill(self.req_table, rows)
        _left(self.req_table, 1, 4, 5)
        for i, ch in enumerate(changed):
            if ch:
                _colour_row(self.req_table, i, RED)
        self._update_changes()

    def _update_changes(self) -> None:
        self.change_text.setPlainText(changelog(self.diff, reason=self.reason.text()) or "% no differences")


# =========================================================================================
# Monte Carlo
# =========================================================================================

MC_METRICS = (("rx.nf_selected_db_maxgain", "NF max gain [dB]"), ("rx.iip3_dbm_mingain", "IIP3 min gain [dBm]"),
              ("tx.pout_dbm", "Pout [dBm]"), ("tx.backoff_db", "Back-off [dB]"))


class MonteCarloDialog(QDialog):
    """N, distribution, seed → histograms and a yield table (F10)."""

    def __init__(self, ps: ParamSet, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Tolerance Monte Carlo")
        self.resize(1100, 750)
        self.ps = ps.model_copy(deep=True)
        self.mc_result: montecarlo.MonteCarloResult | None = None
        self.worker: TaskWorker | None = None
        self.n = QSpinBox()
        self.n.setRange(10, 100000)
        self.n.setSingleStep(500)
        self.n.setValue(2000)
        self.dist = QComboBox()
        self.dist.addItems(["uniform", "gauss"])
        self.seed = QSpinBox()
        self.seed.setRange(0, 2**31 - 1)
        self.seed.setValue(1)
        self.run_btn, self.cancel_btn = QPushButton("Run"), QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.status = QLabel(f"{len(montecarlo.tolerance_pairs(self.ps))} toleranced parameters")
        self.yield_table = _table(["Requirement", "Yield [%]"])
        self.hists: list[pg.PlotWidget] = []
        grid = QGridLayout()
        for i, (_m, label) in enumerate(MC_METRICS):
            p = pg.PlotWidget(title=label)
            p.showGrid(x=True, y=True, alpha=0.3)
            self.hists.append(p)
            grid.addWidget(p, i // 2, i % 2)
        gw = QWidget()
        gw.setLayout(grid)

        top = QHBoxLayout()
        for lbl, w in (("N", self.n), ("Distribution", self.dist), ("Seed", self.seed)):
            top.addWidget(QLabel(lbl))
            top.addWidget(w)
        top.addWidget(self.run_btn)
        top.addWidget(self.cancel_btn)
        top.addWidget(self.status, 1)
        split = QSplitter()
        split.addWidget(self.yield_table)
        split.addWidget(gw)
        split.setSizes([300, 800])
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.run_btn.clicked.connect(self.run)
        self.cancel_btn.clicked.connect(lambda: self.worker and self.worker.cancel())

    def run(self) -> TaskWorker:
        """Start the Monte Carlo in a worker."""
        ps, n, dist, seed = self.ps, self.n.value(), self.dist.currentText(), self.seed.value()
        w = TaskWorker(lambda progress, cancel: montecarlo.run(ps, n=n, distribution=dist, seed=seed,
                                                               progress=progress, cancel=cancel), self)
        w.progress.connect(lambda d, t: self.status.setText(f"{d}/{t} runs"))
        w.succeeded.connect(self.show_result)
        w.failed.connect(lambda msg: self.status.setText(f"failed: {msg.splitlines()[0]}"))
        w.finished.connect(lambda: (self.run_btn.setEnabled(True), self.cancel_btn.setEnabled(False)))
        self.worker = w
        self.run_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        w.start()
        return w

    def show_result(self, r: montecarlo.MonteCarloResult) -> None:
        """Fill the yield table and the histograms."""
        self.mc_result = r
        rows = sorted(r.yield_by_req.items(), key=lambda kv: kv[1])
        _fill(self.yield_table, [["ALL", f"{100 * r.yield_all:.1f}"]] + [[k, f"{100 * v:.1f}"] for k, v in rows])
        for i, (k, v) in enumerate(rows, start=1):
            _colour_row(self.yield_table, i, GREEN if v >= 0.999 else (RED if v < 0.5 else AMBER))
        self.status.setText(f"{r.n} runs, {r.distribution}, seed {r.seed}: overall yield {100 * r.yield_all:.1f} %")
        for p, (m, _label) in zip(self.hists, MC_METRICS):
            p.clear()
            s = r.samples.get(m)
            if s is None or s.size == 0:
                continue
            s = s[np.isfinite(s)]
            counts, edges = np.histogram(s, bins=40)
            p.addItem(pg.BarGraphItem(x0=edges[:-1], x1=edges[1:], height=counts, brush="#1f77b480"))


# =========================================================================================
# Sensitivity (tornado)
# =========================================================================================

class SensitivityDialog(QDialog):
    """Metric picker → tornado bar chart and table (F10)."""

    def __init__(self, ps: ParamSet, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sensitivity (tornado)")
        self.resize(1000, 700)
        self.ps = ps.model_copy(deep=True)
        self.rows: list[sensitivity.TornadoRow] = []
        self.worker: TaskWorker | None = None
        self.metric_box = QComboBox()
        self.metric_box.setEditable(True)
        self.metric_box.addItems(y_choices(self.ps))
        self.metric_box.setCurrentText("rx.iip3_dbm_mingain")
        self.top = QSpinBox()
        self.top.setRange(3, 60)
        self.top.setValue(15)
        self.run_btn = QPushButton("Run")
        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.setEnabled(False)
        self.status = QLabel("step: 1 % of the value, or ±0.1 for dB fields")
        self.plot = pg.PlotWidget()
        self.plot.showGrid(x=True, alpha=0.3)
        self.table = _table(["Parameter", "± step", "Low", "High", "Δ"])
        top = QHBoxLayout()
        for lbl, w in (("Metric", self.metric_box), ("Top", self.top)):
            top.addWidget(QLabel(lbl))
            top.addWidget(w)
        top.addWidget(self.run_btn)
        top.addWidget(self.cancel_btn)
        top.addWidget(self.status, 1)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.plot)
        split.addWidget(self.table)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(split, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.run_btn.clicked.connect(self.run)
        self.cancel_btn.clicked.connect(lambda: self.worker and self.worker.cancel())

    def run(self) -> TaskWorker:
        """Compute the tornado in a worker."""
        ps, m = self.ps, self.metric_box.currentText().strip()
        w = TaskWorker(lambda progress, cancel: sensitivity.tornado(ps, [m], progress=progress, cancel=cancel), self)
        w.progress.connect(lambda d, t: self.status.setText(f"{d}/{t} parameters"))
        w.succeeded.connect(self.show_rows)
        w.failed.connect(lambda msg: self.status.setText(f"failed: {msg.splitlines()[0]}"))
        w.finished.connect(lambda: (self.run_btn.setEnabled(True), self.cancel_btn.setEnabled(False)))
        self.worker = w
        self.run_btn.setEnabled(False)
        self.cancel_btn.setEnabled(True)
        w.start()
        return w

    def show_rows(self, rows: list[sensitivity.TornadoRow]) -> None:
        """Draw the tornado: one horizontal bar per parameter, low and high side."""
        self.rows = rows[: self.top.value()]
        _fill(self.table, [[r.param, f"{r.step:.3g}", f"{r.low:.4g}", f"{r.high:.4g}", f"{r.delta:+.3g}"]
                           for r in self.rows])
        self.table.horizontalHeader().setStretchLastSection(False)
        self.plot.clear()
        n = len(self.rows)
        cancelled = self.worker is not None and self.worker.is_cancelled()
        if not n:
            self.status.setText("cancelled" if cancelled else "no parameter changes this metric")
            return
        mid = [(r.low + r.high) / 2.0 for r in self.rows]
        ys = np.arange(n)[::-1].astype(float)
        lo = np.array([r.low - m for r, m in zip(self.rows, mid)])
        hi = np.array([r.high - m for r, m in zip(self.rows, mid)])
        self.plot.addItem(pg.BarGraphItem(x0=np.zeros(n), x1=lo, y=ys, height=0.6, brush="#1f77b4"))
        self.plot.addItem(pg.BarGraphItem(x0=np.zeros(n), x1=hi, y=ys, height=0.6, brush="#d62728"))
        self.plot.hideAxis("left")
        for y, r in zip(ys, self.rows):                 # parameter name above its bar
            label = pg.TextItem(r.param, color="k", anchor=(0.5, 1.0), fill=pg.mkBrush(255, 255, 255, 200))
            label.setPos(0.0, float(y) + 0.32)
            self.plot.addItem(label)
        self.plot.setYRange(-0.6, n - 0.2)
        self.plot.getAxis("bottom").enableAutoSIPrefix(False)
        self.plot.setLabel("bottom", f"Δ {self.rows[0].metric} (blue: −step, red: +step)")
        partial = " (cancelled: partial result)" if cancelled else ""
        self.status.setText(f"{len(rows)} parameters affect the metric; top {n} shown{partial}")


# =========================================================================================
# Interface check
# =========================================================================================

class InterfaceDialog(QDialog):
    """One row per check of I1…I10 (F12). Warnings only."""

    def __init__(self, ps: ParamSet, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Interface contracts I1…I10")
        self.resize(1000, 650)
        self.table = _table(["I/F", "Node", "Driver → receiver", "Status", "Check"])
        self.summary = QLabel()
        lay = QVBoxLayout(self)
        lay.addWidget(self.summary)
        lay.addWidget(self.table, 1)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.set_paramset(ps)

    def set_paramset(self, ps: ParamSet) -> None:
        """Run the checker and fill the table."""
        self.rows = check_interfaces(ps)
        out, colours = [], []
        for r in self.rows:
            for i, c in enumerate(r.checks):
                out.append([r.iface if i == 0 else "", r.node if i == 0 else "",
                            f"{r.driver} → {r.receiver}" if i == 0 else "", c.status, c.message])
                colours.append({"warn": RED, "open": GREY}.get(c.status, GREEN))
        _fill(self.table, out)
        _left(self.table, 1, 2, 3, 4)
        for i, col in enumerate(colours):
            it = self.table.item(i, 3)
            it.setForeground(col)
        n_warn = sum(r.status == "warn" for r in self.rows)
        self.summary.setText(f"{n_warn} interface(s) with warnings; 'open' = data not in the parameter set "
                             "(contracts from integrator.tex v0.4)")
