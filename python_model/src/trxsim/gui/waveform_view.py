"""Waveforms tab: time, spectrum and constellation views of the probed nodes (PLAN.md §12.5)."""

from __future__ import annotations

import csv
import math

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)
from scipy.signal import find_peaks, hilbert

from trxsim.sim.signal import Signal, SimResult

PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf",
           "#7f7f7f", "#bcbd22"]
#: Nodes that are 50 Ω ports: the spectrum is shown in dBm.
DBM_NODES = ("rx_in", "tx_out")
SPANS = ("Auto", "BB 0 - 30 MHz", "RF 0 - 24 GHz", "LO +/- 50 MHz")


# ----------------------------------------------------------------------------------------
# Pure helpers (tested without Qt)
# ----------------------------------------------------------------------------------------

def amplitude_spectrum(data: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray]:
    """One-sided peak-amplitude spectrum with a Hann window (a tone of amplitude A reads A).

    The mean is removed from the window gain only through the window; DC is shown as is.
    """
    n = data.size
    w = np.hanning(n)
    spec = np.fft.rfft(data * w)
    amp = 2.0 * np.abs(spec) / np.sum(w)
    amp[0] *= 0.5
    f = np.fft.rfftfreq(n, 1.0 / fs)
    return f, amp


def amp_to_db(amp: np.ndarray, node: str, unit: str = "V") -> tuple[np.ndarray, str]:
    """Amplitude to dB. 50 Ω nodes: dBm; codes: dB re 1 code; others: dBV pk."""
    a = np.maximum(amp, 1e-30)
    if node in DBM_NODES and unit == "V":
        return 10.0 * np.log10(a**2 / (2.0 * 50.0) / 1e-3), "dBm"
    if unit == "code":
        return 20.0 * np.log10(a), "dB re 1 code"
    return 20.0 * np.log10(a), "dBV pk"


def pick_markers(f: np.ndarray, db: np.ndarray, n: int = 8, span_db: float = 70.0,
                 f_range: tuple[float, float] | None = None) -> list[tuple[float, float, float]]:
    """The ``n`` strongest spectral peaks as ``(f_hz, level_db, dbc)``, ``dbc`` relative to the largest."""
    if f_range is not None:
        sel = (f >= f_range[0]) & (f <= f_range[1])
        f, db = f[sel], db[sel]
    if db.size < 3:
        return []
    top = float(np.max(db))
    idx, _ = find_peaks(np.concatenate(([db[0] - 1], db, [db[-1] - 1])), height=top - span_db)
    idx = idx - 1
    idx = idx[(idx >= 0) & (idx < db.size)]
    idx = idx[np.argsort(db[idx])[::-1]][:n]
    return [(float(f[i]), float(db[i]), float(db[i] - top)) for i in idx]


def envelope(sig: Signal) -> np.ndarray:
    """|analytic signal| of a waveform."""
    return np.abs(hilbert(sig.data))


def span_range(preset: str, f_lo_hz: float) -> tuple[float, float] | None:
    """Frequency range of a span preset, ``None`` for Auto."""
    return {
        "BB 0 - 30 MHz": (0.0, 30e6),
        "RF 0 - 24 GHz": (0.0, 24e9),
        "LO +/- 50 MHz": (f_lo_hz - 50e6, f_lo_hz + 50e6),
    }.get(preset)


# ----------------------------------------------------------------------------------------
# Widget
# ----------------------------------------------------------------------------------------

class WaveformView(QWidget):
    """Node list, time / spectrum / constellation plots, CSV and PNG export."""

    def __init__(self) -> None:
        super().__init__()
        self.result: SimResult | None = None
        self.f_lo_hz = 6e9
        self._curves: dict[str, list[tuple[str, np.ndarray, np.ndarray]]] = {"time": [], "spectrum": []}

        self.node_list = QListWidget()
        self.node_list.itemChanged.connect(lambda _i: self.redraw())
        self.node_list.setMaximumWidth(180)

        self.time_plot = pg.PlotWidget()
        self.spec_plot = pg.PlotWidget()
        self.const_plot = pg.PlotWidget()
        for p in (self.time_plot, self.spec_plot):
            p.showGrid(x=True, y=True, alpha=0.3)
            p.addLegend(offset=(5, 5))
        self.time_plot.setLabel("bottom", "Time", units="s")
        self.spec_plot.setLabel("bottom", "Frequency", units="Hz")
        self.const_plot.setAspectLocked(True)
        self.const_plot.showGrid(x=True, y=True, alpha=0.3)
        self.const_label = QLabel("The constellation is shown for modulated stimuli only.")
        self.const_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.env_check = QCheckBox("Envelope (RF nodes)")
        self.env_check.toggled.connect(lambda _on: self.redraw())
        self.span_combo = QComboBox()
        self.span_combo.addItems(SPANS)
        self.span_combo.currentIndexChanged.connect(lambda _i: self.redraw())
        self.marker_check = QCheckBox("Markers")
        self.marker_check.setChecked(True)
        self.marker_check.toggled.connect(lambda _on: self.redraw())
        self.csv_btn = QPushButton("Export CSV")
        self.png_btn = QPushButton("Export PNG")
        self.csv_btn.clicked.connect(lambda: self.export_csv())
        self.png_btn.clicked.connect(lambda: self.export_png())
        bar = QHBoxLayout()
        bar.addWidget(self.env_check)
        bar.addWidget(QLabel("Span:"))
        bar.addWidget(self.span_combo)
        bar.addWidget(self.marker_check)
        bar.addStretch(1)
        bar.addWidget(self.csv_btn)
        bar.addWidget(self.png_btn)

        self.tabs = QTabWidget()
        self.tabs.addTab(self.time_plot, "Time")
        self.tabs.addTab(self.spec_plot, "Spectrum")
        cwrap = QWidget()
        cl = QVBoxLayout(cwrap)
        cl.addWidget(self.const_label)
        cl.addWidget(self.const_plot, 1)
        self.tabs.addTab(cwrap, "Constellation")
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addLayout(bar)
        rl.addWidget(self.tabs, 1)
        split = QSplitter()
        split.addWidget(self.node_list)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(split)

    # -- data ------------------------------------------------------------------------------
    def set_result(self, res: SimResult, f_lo_hz: float, check: list[str] | None = None) -> None:
        """Show a result. ``check`` = nodes ticked at first (default: the first two)."""
        self.result = res
        self.f_lo_hz = f_lo_hz
        self.node_list.blockSignals(True)
        self.node_list.clear()
        names = list(res.signals)
        ticked = set(check if check is not None else names[:2])
        for n in names:
            it = QListWidgetItem(n)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if n in ticked else Qt.CheckState.Unchecked)
            self.node_list.addItem(it)
        self.node_list.blockSignals(False)
        self.redraw()

    def selected_nodes(self) -> list[str]:
        """Ticked nodes, in list order."""
        return [self.node_list.item(i).text() for i in range(self.node_list.count())
                if self.node_list.item(i).checkState() == Qt.CheckState.Checked]

    def set_checked(self, nodes: list[str]) -> None:
        """Tick exactly these nodes."""
        self.node_list.blockSignals(True)
        for i in range(self.node_list.count()):
            it = self.node_list.item(i)
            it.setCheckState(Qt.CheckState.Checked if it.text() in nodes else Qt.CheckState.Unchecked)
        self.node_list.blockSignals(False)
        self.redraw()

    # -- drawing ---------------------------------------------------------------------------
    def redraw(self) -> None:
        """Redraw the three views."""
        self.time_plot.clear()
        self.spec_plot.clear()
        self.const_plot.clear()
        self._curves = {"time": [], "spectrum": []}
        res = self.result
        if res is None:
            return
        nodes = self.selected_nodes()
        span = span_range(self.span_combo.currentText(), self.f_lo_hz)
        spec_unit = ""
        for k, node in enumerate(nodes):
            sig = res.signals[node]
            colour = PALETTE[k % len(PALETTE)]
            pen = pg.mkPen(colour, width=1)
            t = sig.t
            c = self.time_plot.plot(t, sig.data, pen=pen, name=node)
            c.setDownsampling(auto=True, method="peak")
            c.setClipToView(True)
            self._curves["time"].append((node, t, sig.data))
            if self.env_check.isChecked() and sig.domain == "rf":
                env = envelope(sig)
                ce = self.time_plot.plot(t, env, pen=pg.mkPen(colour, width=1, style=Qt.PenStyle.DashLine),
                                         name=f"{node} env")
                ce.setDownsampling(auto=True, method="peak")
                ce.setClipToView(True)
                self._curves["time"].append((f"{node} env", t, env))
            f, amp = amplitude_spectrum(sig.data, sig.fs)
            db, spec_unit = amp_to_db(amp, node, sig.unit)
            if span is not None:
                keep = (f >= span[0]) & (f <= span[1])
                f_p, db_p = f[keep], db[keep]
            else:
                f_p, db_p = f, db
            cs = self.spec_plot.plot(f_p, db_p, pen=pen, name=node)
            cs.setDownsampling(auto=True, method="peak")
            cs.setClipToView(True)
            self._curves["spectrum"].append((node, f_p, db_p))
            if self.marker_check.isChecked() and k == 0:
                for fm, lv, dbc in pick_markers(f_p, db_p, n=6):
                    txt = pg.TextItem(f"{_si(fm)}Hz\n{lv:.1f} dB\n{dbc:.1f} dBc", color=colour, anchor=(0.5, 1.0))
                    txt.setPos(fm, lv)
                    self.spec_plot.addItem(txt)
                    self.spec_plot.plot([fm], [lv], pen=None, symbol="t1", symbolSize=7,
                                        symbolBrush=colour)
        self.spec_plot.setLabel("left", spec_unit or "level")
        unit = "V"
        if nodes and res.signals[nodes[0]].unit == "code":
            unit = "code"
        self.time_plot.setLabel("left", "Amplitude", units=unit if unit == "V" else None)
        if span is not None:
            self.spec_plot.setXRange(*span, padding=0)
        self._draw_constellation(res)

    def _draw_constellation(self, res: SimResult) -> None:
        sym = res.meta.get("constellation")
        if sym is None:
            self.const_label.setText("The constellation is shown for modulated stimuli only.")
            return
        sym = np.asarray(sym)
        evm = res.meta.get("evm_pct")
        self.const_label.setText(f"EVM = {evm:.2f} %" if evm is not None else "Constellation")
        self.const_plot.plot(sym.real, sym.imag, pen=None, symbol="o", symbolSize=4,
                             symbolBrush=(31, 119, 180, 140), symbolPen=None)

    # -- export ----------------------------------------------------------------------------
    def current_curves(self) -> list[tuple[str, np.ndarray, np.ndarray]]:
        """Visible traces of the active tab (long format: name, x, y)."""
        idx = self.tabs.currentIndex()
        return self._curves["time" if idx == 0 else "spectrum"]

    def write_csv(self, path: str) -> None:
        """Write the visible traces of the active tab to a CSV (long format)."""
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["trace", "x", "y"])
            for name, x, y in self.current_curves():
                for xi, yi in zip(x, y):
                    w.writerow([name, f"{xi:.9g}", f"{yi:.9g}"])

    def export_csv(self) -> None:
        """Ask for a file name and write the CSV."""
        path, _ = QFileDialog.getSaveFileName(self, "Export CSV", "waveforms.csv", "CSV (*.csv)")
        if path:
            self.write_csv(path)

    def export_png(self) -> None:
        """Ask for a file name and save the active plot as PNG."""
        from pyqtgraph.exporters import ImageExporter

        path, _ = QFileDialog.getSaveFileName(self, "Export PNG", "waveforms.png", "PNG (*.png)")
        if not path:
            return
        plot = [self.time_plot, self.spec_plot, self.const_plot][self.tabs.currentIndex()]
        ImageExporter(plot.plotItem).export(path)


def _si(f: float) -> str:
    if f == 0:
        return "0 "
    exp3 = max(min(int(math.floor(math.log10(abs(f)) / 3) * 3), 9), 0)
    pre = {0: "", 3: "k", 6: "M", 9: "G"}[exp3]
    return f"{f / 10.0**exp3:.4g} {pre}"
