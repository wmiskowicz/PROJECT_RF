"""Budget tabs: Requirements, RX budget, TX budget, Level plan (PLAN.md §12.4)."""

from __future__ import annotations

import math

import numpy as np
import pyqtgraph as pg
from PySide6.QtCore import QAbstractTableModel, QModelIndex, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QAction, QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QMenu,
    QRadioButton, QTableView, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from trxsim.analysis.results import BudgetResults, ReqResult
from trxsim.analysis.rx_cascade import nf_vs_code
from trxsim.gui.status import format_limit, format_value, req_domain
from trxsim.params.schema import ParamSet

STATUS_BG = {"met": QColor("#d9f2de"), "not met": QColor("#f6d3d3"), "open": QColor("#e6e6e6"),
             "waived": QColor("#f5ecc2")}
BLOCK_COLOURS = {"source": "#888888", "lna": "#1f77b4", "dmix": "#ff7f0e", "vga": "#2ca02c",
                 "adc": "#d62728", "umix": "#9467bd", "drv": "#8c564b", "pa": "#e377c2"}


def _inf(v: float | None, fmt: str = "{:.3g}") -> str:
    if v is None:
        return "-"
    return "inf" if math.isinf(v) else fmt.format(v)


# ----------------------------------------------------------------------------------------
# Requirements
# ----------------------------------------------------------------------------------------

HEADERS = ["ID", "Parameter", "Value", "Limit", "Margin", "Status", "Ref"]


class ReqTableModel(QAbstractTableModel):
    """Table model of the evaluated requirements."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[ReqResult] = []

    def set_rows(self, rows: list[ReqResult]) -> None:
        """Replace the rows."""
        self.beginResetModel()
        self.rows = list(rows)
        self.endResetModel()

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return 0 if parent.isValid() else len(self.rows)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: N802
        return len(HEADERS)

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole):  # noqa: N802
        if role == Qt.ItemDataRole.DisplayRole and orientation == Qt.Orientation.Horizontal:
            return HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        r = self.rows[index.row()]
        c = index.column()
        if role == Qt.ItemDataRole.DisplayRole:
            return (
                r.id, r.parameter or r.text, format_value(r.value, r.unit),
                format_limit(r.op, r.limit, r.unit),
                "-" if r.margin is None else f"{r.margin:+.3g}", r.status, r.ref,
            )[c]
        if role == Qt.ItemDataRole.BackgroundRole:
            return QBrush(STATUS_BG.get(r.status, STATUS_BG["open"]))
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{r.id}: {r.text}\nmetric: {r.metric}"
        if role == Qt.ItemDataRole.UserRole:
            return r
        return None


class ReqFilterProxy(QSortFilterProxyModel):
    """Filter: all / not met / RX / TX."""

    def __init__(self) -> None:
        super().__init__()
        self.mode = "all"

    def set_mode(self, mode: str) -> None:
        """One of ``all``, ``not met``, ``rx``, ``tx``."""
        if hasattr(self, "beginFilterChange"):  # Qt >= 6.9
            self.beginFilterChange()
            self.mode = mode
            self.endFilterChange()
        else:
            self.mode = mode
            self.invalidateFilter()

    def filterAcceptsRow(self, row: int, parent: QModelIndex) -> bool:  # noqa: N802
        r: ReqResult = self.sourceModel().rows[row]  # type: ignore[attr-defined]
        if self.mode == "all":
            return True
        if self.mode == "not met":
            return r.status == "not met"
        return req_domain(r) == self.mode


class RequirementsTab(QWidget):
    """Colour-coded requirement table with a filter and a right-click waive."""

    waiveToggled = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.model = ReqTableModel()
        self.proxy = ReqFilterProxy()
        self.proxy.setSourceModel(self.model)
        self.view = QTableView()
        self.view.setModel(self.proxy)
        self.view.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.view.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.view.verticalHeader().setVisible(False)
        self.view.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.view.horizontalHeader().setStretchLastSection(True)
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        self.filter = QComboBox()
        for text, key in (("All", "all"), ("Not met", "not met"), ("RX", "rx"), ("TX", "tx")):
            self.filter.addItem(text, key)
        self.filter.currentIndexChanged.connect(lambda _i: self.proxy.set_mode(self.filter.currentData()))
        self.summary = QLabel()
        top = QHBoxLayout()
        top.addWidget(QLabel("Show:"))
        top.addWidget(self.filter)
        top.addStretch(1)
        top.addWidget(self.summary)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(self.view)

    def set_results(self, rows: list[ReqResult]) -> None:
        """Show evaluated requirements."""
        self.model.set_rows(rows)
        n = {s: sum(1 for r in rows if r.status == s) for s in ("met", "not met", "open", "waived")}
        self.summary.setText(f"{n['met']} met, {n['not met']} not met, {n['open']} open, {n['waived']} waived")

    def row_for(self, req_id: str) -> ReqResult | None:
        """The result row of an ID (tests, panel links)."""
        return next((r for r in self.model.rows if r.id == req_id), None)

    def select_id(self, req_id: str) -> None:
        """Scroll to and select a requirement row."""
        for i in range(self.proxy.rowCount()):
            if self.proxy.index(i, 0).data() == req_id:
                self.view.selectRow(i)
                self.view.scrollTo(self.proxy.index(i, 0))
                return

    def _menu(self, pos) -> None:
        idx = self.view.indexAt(pos)
        if not idx.isValid():
            return
        r: ReqResult = self.proxy.index(idx.row(), 0).data(Qt.ItemDataRole.UserRole)
        m = QMenu(self)
        act = QAction("Unwaive" if r.status == "waived" else "Waive", m)
        act.triggered.connect(lambda: self.waiveToggled.emit(r.id))
        m.addAction(act)
        m.exec(self.view.viewport().mapToGlobal(pos))


# ----------------------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------------------

def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.verticalHeader().setVisible(False)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    return t


def _fill(t: QTableWidget, rows: list[list[str]]) -> None:
    t.setRowCount(len(rows))
    for i, row in enumerate(rows):
        for j, txt in enumerate(row):
            it = QTableWidgetItem(txt)
            if j > 0:
                it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            t.setItem(i, j, it)
    t.resizeRowsToContents()


def stacked_bars(plot: pg.PlotWidget, columns: list[tuple[str, dict[str, float]]]) -> None:
    """Stacked bars: one bar per ``(label, {block: share_pct})``."""
    plot.clear()
    plot.addLegend(offset=(5, 5))
    blocks: list[str] = []
    for _, d in columns:
        for b in d:
            if b not in blocks:
                blocks.append(b)
    base = np.zeros(len(columns))
    for b in blocks:
        h = np.array([d.get(b, 0.0) for _, d in columns])
        item = pg.BarGraphItem(x=np.arange(len(columns)), height=h, y0=base, width=0.6,
                               brush=BLOCK_COLOURS.get(b, "#444444"), name=b)
        plot.addItem(item)
        base = base + h
    plot.getAxis("bottom").setTicks([[(i, lab) for i, (lab, _) in enumerate(columns)]])
    plot.setYRange(0, 100)
    plot.setLabel("left", "share", units="%")


# ----------------------------------------------------------------------------------------
# RX budget
# ----------------------------------------------------------------------------------------

class RxBudgetTab(QWidget):
    """Noise and IIP3 tables, share bars and NF / IIP3 versus VGA code."""

    conventionChanged = Signal(str)

    CONVENTIONS = (("project", "Project (SSB)"), ("ssb_folded", "SSB folded"), ("dsb", "DSB"))

    def __init__(self) -> None:
        super().__init__()
        self._radios: dict[str, QRadioButton] = {}
        top = QHBoxLayout()
        top.addWidget(QLabel("NF convention for the checks:"))
        for key, text in self.CONVENTIONS:
            rb = QRadioButton(text)
            rb.toggled.connect(lambda on, k=key: on and self._radio(k))
            self._radios[key] = rb
            top.addWidget(rb)
        top.addStretch(1)
        self.summary = QLabel()
        top.addWidget(self.summary)

        self.noise_table = _table(["Block", "Gain before [dB]", "Own v_n [nV/rtHz]",
                                   "Pin-referred [nV/rtHz]", "Share project [%]", "Share folded/DSB [%]"])
        self.ip_table = _table(["Block", "Local IIP3 [V pk]", "At the pin [dBm]", "Share [%]"])
        self.share_plot = pg.PlotWidget()
        self.share_plot.setMinimumHeight(180)
        self.nf_plot = pg.PlotWidget(title="NF vs VGA code")
        self.iip_plot = pg.PlotWidget(title="IIP3 vs VGA code")
        for p in (self.nf_plot, self.iip_plot):
            p.setLabel("bottom", "VGA code")
            p.showGrid(x=True, y=True, alpha=0.3)
            p.setMinimumHeight(160)
        self.nf_plot.setLabel("left", "NF", units="dB")
        self.iip_plot.setLabel("left", "IIP3", units="dBm")

        grid = QGridLayout()
        grid.addWidget(self.noise_table, 0, 0)
        grid.addWidget(self.ip_table, 0, 1)
        grid.addWidget(self.share_plot, 1, 0)
        sub = QHBoxLayout()
        sub.addWidget(self.nf_plot)
        sub.addWidget(self.iip_plot)
        grid.addLayout(sub, 1, 1)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addLayout(grid, 1)

    def _radio(self, key: str) -> None:
        if not getattr(self, "_setting", False):
            self.conventionChanged.emit(key)

    def convention(self) -> str:
        """The selected convention."""
        return next(k for k, rb in self._radios.items() if rb.isChecked())

    def set_data(self, ps: ParamSet, res: BudgetResults) -> None:
        """Fill the tables and plots."""
        self._setting = True
        self._radios[ps.system.noise_convention].setChecked(True)
        self._setting = False
        nb = res.rx.noise
        _fill(self.noise_table, [
            [c.block, f"{c.gain_before_db:.1f}", f"{c.own_vn_nv_rthz:.3g}", f"{c.pin_vn_nv_rthz:.3g}",
             f"{c.share_project_pct:.1f}", f"{c.share_folded_pct:.1f}"] for c in nb.contributions])
        lin = res.rx.linearity
        _fill(self.ip_table, [
            [c.block, _inf(c.local_vpk), _inf(c.referred_dbm, "{:.1f}"), f"{c.share_pct:.1f}"]
            for c in lin.iip3_contributions])
        self.summary.setText(
            f"code {nb.code} (VGA {nb.vga_gain_db:.0f} dB, RX gain {nb.rx_gain_db:.1f} dB): "
            f"NF {nb.nf_project_db:.2f} / {nb.nf_ssb_folded_db:.2f} / {nb.nf_dsb_db:.2f} dB, "
            f"IIP3 {lin.iip3_dbm:.1f} dBm")
        stacked_bars(self.share_plot, [
            ("NF project", {c.block: c.share_project_pct for c in nb.contributions}),
            ("NF folded", {c.block: c.share_folded_pct for c in nb.contributions}),
            ("IIP3", {c.block: c.share_pct for c in lin.iip3_contributions}),
        ])
        codes, nf, iip3 = nf_vs_code(ps)
        self.nf_plot.clear()
        self.nf_plot.addLegend(offset=(5, 5))
        for (key, text), colour in zip(self.CONVENTIONS, ("#1f77b4", "#ff7f0e", "#2ca02c")):
            self.nf_plot.plot(codes, nf[key], pen=pg.mkPen(colour, width=2), name=text)
        self.iip_plot.clear()
        finite = np.isfinite(iip3)
        self.iip_plot.plot(codes[finite], iip3[finite], pen=pg.mkPen("#d62728", width=2))
        self.iip_plot.addItem(pg.InfiniteLine(res.rx.code, angle=90, pen=pg.mkPen("k", style=Qt.PenStyle.DashLine)))
        self.nf_plot.addItem(pg.InfiniteLine(res.rx.code, angle=90, pen=pg.mkPen("k", style=Qt.PenStyle.DashLine)))


# ----------------------------------------------------------------------------------------
# TX budget
# ----------------------------------------------------------------------------------------

class TxBudgetTab(QWidget):
    """Level table, OP1dB shares, spur summary, power and PAE."""

    def __init__(self) -> None:
        super().__init__()
        self.level_table = _table(["Node", "Gain [dB]", "Level [V pk (diff; SE at tx_out)]", "Level [dBm]",
                                   "OP1dB local [V pk]", "Back-off [dB]"])
        self.op_table = _table(["Block", "Local OP1dB [V pk]", "At the antenna [dBm]", "Share [%]"])
        self.spur_table = _table(["Item", "Value"])
        self.power_table = _table(["Mode", "Block", "Current [mA]", "VDD [V]", "Power [mW]"])
        self.share_plot = pg.PlotWidget()
        self.share_plot.setMinimumHeight(150)
        self.summary = QLabel()
        grid = QGridLayout()
        grid.addWidget(self.level_table, 0, 0)
        grid.addWidget(self.op_table, 0, 1)
        grid.addWidget(self.spur_table, 1, 0)
        grid.addWidget(self.share_plot, 1, 1)
        grid.addWidget(self.power_table, 2, 0, 1, 2)
        grid.setRowStretch(0, 3)
        grid.setRowStretch(1, 3)
        grid.setRowStretch(2, 2)
        lay = QVBoxLayout(self)
        lay.addWidget(self.summary)
        lay.addLayout(grid, 1)

    def set_data(self, res: BudgetResults) -> None:
        """Fill the tables."""
        t = res.tx
        _fill(self.level_table, [
            [r.node, f"{r.gain_db:.1f}", f"{r.vpk:.4g}", _inf(r.dbm, "{:.2f}"),
             _inf(r.op1db_local_vpk), _inf(r.backoff_db, "{:.1f}")] for r in t.rows])
        _fill(self.op_table, [[c.block, _inf(c.local_vpk), _inf(c.referred_dbm, "{:.1f}"), f"{c.share_pct:.1f}"]
                              for c in t.op1db_contributions])
        _fill(self.spur_table, [
            ["Unwanted sideband", f"{t.unwanted_sideband_dbm:.1f} dBm ({t.unwanted_sideband_dbc:.1f} dBc)"],
            ["LO feedthrough", f"{t.lo_ft_dbm:.1f} dBm"],
            ["BPF attenuation at 2 x LO (12 GHz)", f"{t.bpf_att_db_12g:.1f} dB"],
            ["BPF attenuation at 3 x LO (18 GHz)", f"{t.bpf_att_db_18g:.1f} dB"],
            ["Pre-PA margin (min)", f"{t.prepa_margin_db_min:.1f} dB"],
            ["DAC peak headroom", f"{t.dac_peak_headroom_db:.1f} dB"],
        ])
        _fill(self.power_table, [[i.mode, i.block, f"{i.current_ma:g}", f"{i.vdd_v:g}", f"{i.power_mw:.1f}"]
                                 for i in res.power.items]
                                + [["rx", "TOTAL", "", "", f"{res.power.rx_mw:.1f}"],
                                   ["tx", "TOTAL", "", "", f"{res.power.tx_mw:.1f}"]])
        stacked_bars(self.share_plot, [("OP1dB", {c.block: c.share_pct for c in t.op1db_contributions})])
        self.summary.setText(f"Pout {t.pout_dbm:.2f} dBm, chain OP1dB {t.op1db_dbm:.1f} dBm, "
                             f"back-off {t.backoff_db:.1f} dB, PAE {t.pae_pct:.1f} %")


# ----------------------------------------------------------------------------------------
# Level plan
# ----------------------------------------------------------------------------------------

def headroom_colour(headroom_db: float) -> QColor | None:
    """Red below 3 dB, amber below 8 dB, else none."""
    if headroom_db < 3.0:
        return QColor("#f2a0a0")
    if headroom_db < 8.0:
        return QColor("#f7d98b")
    return None


def fmt_vpp(vpp: float) -> str:
    """``"12.3 mVpp"`` style text."""
    if vpp >= 1.0:
        return f"{vpp:.3g} Vpp"
    if vpp >= 1e-3:
        return f"{vpp * 1e3:.3g} mVpp"
    return f"{vpp * 1e6:.3g} µVpp"


class LevelPlanTab(QWidget):
    """RX level plan: rows = nodes, columns = Pin; cells show Vpp diff, coloured by headroom."""

    def __init__(self) -> None:
        super().__init__()
        self.table = QTableWidget(0, 0)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.note = QLabel("Cell colour: headroom to the next block's IP1dB / the VGA OP1dB / the ADC full scale. "
                           "Red < 3 dB, amber < 8 dB.")
        lay = QVBoxLayout(self)
        lay.addWidget(self.table)
        lay.addWidget(self.note)

    def set_data(self, res: BudgetResults) -> None:
        """Fill from ``res.rx.level_plan``."""
        cols = res.rx.level_plan.columns
        nodes = [n.node for n in cols[0].nodes]
        self.table.setRowCount(len(nodes))
        self.table.setColumnCount(len(cols))
        self.table.setVerticalHeaderLabels(nodes)
        self.table.setHorizontalHeaderLabels([f"{c.pin_dbm:g} dBm (code {c.code})" for c in cols])
        for j, c in enumerate(cols):
            for i, n in enumerate(c.nodes):
                it = QTableWidgetItem(fmt_vpp(n.vpp))
                it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                hr = "no limit" if math.isinf(n.headroom_db) else f"{n.headroom_db:.1f} dB to {n.headroom_ref}"
                it.setToolTip(f"{n.node}: {n.vpk:.4g} V pk\nheadroom {hr}")
                col = headroom_colour(n.headroom_db)
                if col is not None:
                    it.setBackground(QBrush(col))
                self.table.setItem(i, j, it)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
