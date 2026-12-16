"""Waveforms tab: time, spectrum and constellation views of the probed nodes (PLAN.md §12.5).

Spectra come from :func:`trxsim.sim.measure.spectrum` over the last ``meta["t_meas_s"]`` of
each record (rect window by default, 4-term Blackman-Harris optional).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)
from scipy.signal import find_peaks, hilbert

from trxsim.sim import measure
from trxsim.sim.dsp import is_int
from trxsim.sim.signal import Signal, SimResult
from trxsim.sim.stimulus import RRC_SPAN, rrc_taps

PALETTE = ["#1f77b4", "#d62728", "#2ca02c", "#ff7f0e", "#9467bd", "#8c564b", "#e377c2", "#17becf",
           "#7f7f7f", "#bcbd22"]
#: Nodes that are 50 Ω ports: the spectrum is shown in dBm (``dBm50``).
DBM_NODES = ("rx_in", "tx_out")
SPANS = ("Auto", "BB 0 - 30 MHz", "RF 0 - 24 GHz", "LO +/- 50 MHz")
WINDOWS = (("rect (coherent)", "rect"), ("Blackman-Harris 4", "bh4"))
REAL_MIXER_CAVEAT = (
    "Real mixer (PLAN §2): the unwanted sideband falls inside the demodulated band, so EVM ≈ 100 % "
    "by construction. This is not a modulation-quality figure. An ideal I/Q drive comes in Phase 6."
)
UNIT_TEXT = {"dBV": "dBV pk", "dBm50": "dBm (50 Ω)"}


# ----------------------------------------------------------------------------------------
# Pure helpers (tested without Qt)
# ----------------------------------------------------------------------------------------

def spectrum_unit(node: str) -> str:
    """``dBm50`` at the 50 Ω ports, ``dBV`` elsewhere (ADC codes are converted to volts first)."""
    return "dBm50" if node in DBM_NODES else "dBV"


def wanted_frequency(meta: dict[str, Any], node: str, domain: str) -> float | None:
    """Frequency [Hz] of the wanted tone at a node, from ``meta["snapped"]``.

    RX: ``offset_hz`` at baseband nodes, ``f_lo_hz + offset_hz`` at RF nodes. TX: ``f_bb_hz``
    at baseband, ``f_lo_hz + f_bb_hz`` at RF (the wanted sideband). The LO nodes give
    ``f_lo_hz``. ``None`` when the run has no wanted tone (``noise_only``).
    """
    sn = meta.get("snapped", {})
    f_lo = sn.get("f_lo_hz", meta.get("f_lo_hz"))
    if node in ("lo_rx", "lo_tx"):
        return f_lo
    key = "offset_hz" if meta.get("mode") == "rx" else "f_bb_hz"
    f = sn.get(key)
    if f is None:
        return None
    if domain == "rf":
        return None if f_lo is None else f_lo + f
    return abs(f)


def level_at(f: np.ndarray, db: np.ndarray, f0: float, tol_bins: int = 1) -> float | None:
    """Level of the spectrum at ``f0`` (maximum within ``tol_bins`` bins); ``None`` if out of range."""
    if f.size < 2 or f0 < f[0] - (f[1] - f[0]) or f0 > f[-1] + (f[1] - f[0]):
        return None
    k = int(np.argmin(np.abs(f - f0)))
    lo, hi = max(k - tol_bins, 0), min(k + tol_bins + 1, db.size)
    return float(np.max(db[lo:hi]))


def pick_markers(f: np.ndarray, db: np.ndarray, n: int = 8, span_db: float = 70.0,
                 f_range: tuple[float, float] | None = None,
                 ref_db: float | None = None) -> list[tuple[float, float, float]]:
    """The ``n`` strongest peaks as ``(f_hz, level_db, dbc)``.

    ``dbc`` is relative to ``ref_db`` (the wanted tone); without it, to the largest peak.
    """
    if f_range is not None:
        sel = (f >= f_range[0]) & (f <= f_range[1])
        f, db = f[sel], db[sel]
    if db.size < 3:
        return []
    top = float(np.max(db))
    ref = top if ref_db is None else ref_db
    idx, _ = find_peaks(np.concatenate(([db[0] - 1], db, [db[-1] - 1])), height=top - span_db)
    idx = idx - 1
    idx = idx[(idx >= 0) & (idx < db.size)]
    idx = idx[np.argsort(db[idx])[::-1]][:n]
    return [(float(f[i]), float(db[i]), float(db[i] - ref)) for i in idx]


def evm_caveat(meta: dict[str, Any]) -> str | None:
    """Caveat text for the EVM of a run (``None`` for an ideal I/Q drive, ``meta["quadrature"]``)."""
    return None if meta.get("quadrature") is True else REAL_MIXER_CAVEAT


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


def tx_constellation(res: SimResult, rrc_alpha: float) -> dict[str, Any] | None:
    """EVM and constellation of a modulated single-carrier TX run, or ``None``.

    Returns ``evm`` (:class:`measure.Evm`), ``rx`` (matched-filtered symbols sampled at the
    best phase, normalised to the reference power) and ``ideal`` (the reference constellation
    points from ``meta["ref"]["symbols"]``). ``rx`` and ``ideal`` are ``None`` for OFDM or when
    ``fs_bb / symbol_rate`` is not an integer (only the EVM is available then).
    """
    if res.meta.get("mode") != "tx" or "ref_bb" not in res.meta or "tx_out" not in res.signals:
        return None
    ev = measure.tx_evm(res)
    out: dict[str, Any] = {"evm": ev, "rx": None, "ideal": None}
    ref = res.meta.get("ref") or {}
    sym = np.asarray(ref.get("symbols", []))
    rate = ref.get("symbol_rate_hz")
    if sym.ndim != 1 or sym.size == 0 or not rate:
        return out
    ratio = res.meta["ref_fs_hz"] / rate
    if not is_int(ratio):
        return out
    sps = int(round(ratio))
    n = int(round(res.meta["t_meas_s"] * res.meta["ref_fs_hz"]))
    z = measure.tx_downconvert(res)[-n:] / ev.gain
    h = rrc_taps(rrc_alpha, sps)
    mf = np.convolve(z, h, mode="same")
    guard = 2 * RRC_SPAN * sps
    mf = mf[guard:mf.size - guard]
    ideal = np.unique(np.round(sym, 6))
    p_ideal = float(np.mean(np.abs(sym) ** 2))
    mf = mf * math.sqrt(p_ideal / float(np.mean(np.abs(mf) ** 2)))
    best, best_err = None, math.inf
    for ph in range(sps):
        pts = mf[ph::sps]
        err = float(np.mean(np.min(np.abs(pts[:, None] - ideal[None, :]) ** 2, axis=1)))
        if err < best_err:
            best, best_err = pts, err
    out["rx"], out["ideal"] = best, ideal
    return out


# ----------------------------------------------------------------------------------------
# Widget
# ----------------------------------------------------------------------------------------

class WaveformView(QWidget):
    """Node list, time / spectrum / constellation plots, CSV and PNG export."""

    def __init__(self) -> None:
        super().__init__()
        self.result: SimResult | None = None
        self.f_lo_hz = 6e9
        self.rrc_alpha = 0.25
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
        self.time_plot.setLabel("left", "Amplitude", units="V")
        self.spec_plot.setLabel("bottom", "Frequency", units="Hz")
        self.const_plot.setAspectLocked(True)
        self.const_plot.showGrid(x=True, y=True, alpha=0.3)
        self.const_label = QLabel("")
        self.const_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.rbw_label = QLabel("")

        self.env_check = QCheckBox("Envelope (RF nodes)")
        self.env_check.toggled.connect(lambda _on: self.redraw())
        self.span_combo = QComboBox()
        self.span_combo.addItems(SPANS)
        self.span_combo.currentIndexChanged.connect(lambda _i: self.redraw())
        self.win_combo = QComboBox()
        for text, key in WINDOWS:
            self.win_combo.addItem(text, key)
        self.win_combo.currentIndexChanged.connect(lambda _i: self.redraw())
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
        bar.addWidget(QLabel("Window:"))
        bar.addWidget(self.win_combo)
        bar.addWidget(self.marker_check)
        bar.addWidget(self.rbw_label)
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
        self.tabs.addTab(cwrap, "Constellation / EVM")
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
    def set_result(self, res: SimResult, f_lo_hz: float, check: list[str] | None = None,
                   rrc_alpha: float = 0.25) -> None:
        """Show a result. ``check`` = nodes ticked at first (default: the first two)."""
        self.result = res
        self.f_lo_hz = float(res.meta.get("f_lo_hz", f_lo_hz))
        self.rrc_alpha = rrc_alpha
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
        t_meas = float(res.meta["t_meas_s"])
        wkind = self.win_combo.currentData()
        span = span_range(self.span_combo.currentText(), self.f_lo_hz)
        units_used: set[str] = set()
        rbw = None
        for k, node in enumerate(self.selected_nodes()):
            sig = measure.volts(res, node)  # ADC codes -> volts
            colour = PALETTE[k % len(PALETTE)]
            pen = pg.mkPen(colour, width=1)
            t = sig.t
            c = self.time_plot.plot(t, sig.data, pen=pen, name=f"{node} (V)")
            c.setDownsampling(auto=True, method="peak")
            self._curves["time"].append((node, t, sig.data))
            if self.env_check.isChecked() and sig.domain == "rf":
                env = envelope(sig)
                ce = self.time_plot.plot(t, env, pen=pg.mkPen(colour, width=1, style=Qt.PenStyle.DashLine),
                                         name=f"{node} env (V)")
                ce.setDownsampling(auto=True, method="peak")
                self._curves["time"].append((f"{node} env", t, env))
            unit = spectrum_unit(node)
            units_used.add(unit)
            sp = measure.spectrum(sig, t_meas, wkind, unit)
            rbw = sp.rbw_hz
            f_p, db_p = sp.f_hz, sp.value
            if span is not None:
                keep = (f_p >= span[0]) & (f_p <= span[1])
                f_p, db_p = f_p[keep], db_p[keep]
            name = f"{node} ({UNIT_TEXT[unit]})"
            cs = self.spec_plot.plot(f_p, db_p, pen=pen, name=name)
            cs.setDownsampling(auto=True, method="peak")
            self._curves["spectrum"].append((name, f_p, db_p))
            if self.marker_check.isChecked() and k == 0:
                self._add_markers(node, sig, f_p, db_p, colour)
        self.spec_plot.setLabel("left", "level" if len(units_used) != 1 else UNIT_TEXT[next(iter(units_used))])
        self.rbw_label.setText(f"RBW {rbw:.4g} Hz" if rbw else "")
        self._fit_x(self.time_plot, [(x, y) for _n, x, y in self._curves["time"]])
        if span is not None:
            self.spec_plot.setXRange(*span, padding=0)
            self.spec_plot.enableAutoRange(axis="y")
        else:
            self._fit_x(self.spec_plot, [(x, y) for _n, x, y in self._curves["spectrum"]])
        self._draw_constellation(res)

    @staticmethod
    def _fit_x(plot: pg.PlotWidget, curves: list[tuple[np.ndarray, np.ndarray]]) -> None:
        """Set the X range to the data, then auto-range Y.

        Auto-downsampling picks its factor from the current view. With a view far wider than the
        data (the [0, 1] s start-up view vs a µs record) the factor exceeds the point count, no
        point is drawn and auto-range never recovers, so X is set from the data, not the view.
        No ``setClipToView`` for the same reason.
        """
        xs = [x for x, _y in curves if x.size]
        if xs:
            lo, hi = min(float(np.min(x)) for x in xs), max(float(np.max(x)) for x in xs)
            if hi > lo:
                plot.setXRange(lo, hi, padding=0)
        plot.enableAutoRange(axis="y")

    def _add_markers(self, node: str, sig: Signal, f_p: np.ndarray, db_p: np.ndarray, colour: str) -> None:
        assert self.result is not None
        f0 = wanted_frequency(self.result.meta, node, sig.domain)
        ref = level_at(f_p, db_p, f0) if f0 is not None else None
        unit = "dBc" if ref is not None else "dBr (top)"  # no wanted tone: relative to the strongest peak
        for fm, lv, dbc in pick_markers(f_p, db_p, n=6, ref_db=ref):
            txt = pg.TextItem(f"{_si(fm)}Hz\n{lv:.1f} dB\n{dbc:+.1f} {unit}", color=colour, anchor=(0.5, 1.0))
            txt.setPos(fm, lv)
            self.spec_plot.addItem(txt)
            self.spec_plot.plot([fm], [lv], pen=None, symbol="t1", symbolSize=7, symbolBrush=colour)

    def _draw_constellation(self, res: SimResult) -> None:
        self.const_label.setStyleSheet("")
        self.const_plot.setTitle(None)
        if res.meta.get("mode") == "rx":
            self.const_label.setText("RX EVM not available (Phase 6)")
            return
        info = tx_constellation(res, self.rrc_alpha) if res.meta.get("kind") == "modulated" else None
        if info is None:
            self.const_label.setText("EVM and constellation are shown for modulated TX runs (probe tx_out).")
            return
        ev = info["evm"]
        text = f"EVM = {ev.evm_pct:.2f} % ({ev.evm_db:.1f} dB) at tx_out"
        caveat = evm_caveat(res.meta)
        if caveat:
            text += "\n" + caveat
        self.const_label.setText(text)
        self.const_label.setWordWrap(True)
        if caveat:
            self.const_label.setStyleSheet("color: #a05a00; font-weight: bold;")
        if info["rx"] is not None:
            rx = info["rx"]
            brush = (150, 150, 150, 90) if caveat else (31, 119, 180, 120)  # greyed when not meaningful
            self.const_plot.plot(rx.real, rx.imag, pen=None, symbol="o", symbolSize=4,
                                 symbolBrush=brush, symbolPen=None)
            if caveat:
                self.const_plot.setTitle("not a modulation-quality figure (real mixer)")
            ideal = info["ideal"]
            self.const_plot.plot(ideal.real, ideal.imag, pen=None, symbol="+", symbolSize=12,
                                 symbolPen=pg.mkPen("#d62728", width=2))

    # -- export ----------------------------------------------------------------------------
    def current_curves(self) -> list[tuple[str, np.ndarray, np.ndarray]]:
        """Visible traces of the active tab (long format: name, x, y)."""
        return self._curves["time" if self.tabs.currentIndex() == 0 else "spectrum"]

    def write_csv(self, path: str) -> None:
        """Write the visible traces of the active tab to a CSV (``trace,x,y``; numpy, no row loop)."""
        curves = self.current_curves()
        dt = np.dtype([("trace", "U40"), ("x", "f8"), ("y", "f8")])
        parts = []
        for name, x, y in curves:
            a = np.empty(x.size, dtype=dt)
            a["trace"], a["x"], a["y"] = name, x, y
            parts.append(a)
        data = np.concatenate(parts) if parts else np.empty(0, dtype=dt)
        np.savetxt(path, data, fmt=["%s", "%.9g", "%.9g"], delimiter=",", header="trace,x,y", comments="")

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
