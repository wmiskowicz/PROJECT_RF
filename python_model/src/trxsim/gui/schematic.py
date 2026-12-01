"""Block diagram (QGraphicsView) with clickable blocks and probe nodes (PLAN.md §12.2)."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import (
    QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem, QGraphicsRectItem, QGraphicsScene,
    QGraphicsSimpleTextItem, QGraphicsView,
)

from trxsim.sim.signal import INTERFACE_ALIASES

STATUS_COLOURS = {"met": "#2e9d4f", "not met": "#d03a3a", "open": "#9a9a9a"}

BLOCK_W, BLOCK_H = 112, 78
X_STEP = 150
RX_Y, TX_Y, LO_Y = 20, 270, 145


@dataclass(frozen=True)
class BlockDef:
    """One block of the fixed layout."""

    path: str
    label: str
    x: float
    y: float
    row: str  # "rx", "tx" or "lo"
    small: bool = False


#: (path, label, x, y, row). Fixed layout, PLAN.md §12.2.
BLOCKS: tuple[BlockDef, ...] = (
    BlockDef("rx.lna", "LNA", 1 * X_STEP, RX_Y, "rx"),
    BlockDef("rx.dmix", "DMIX", 2 * X_STEP, RX_Y, "rx"),
    BlockDef("rx.ac", "AC cpl", 3 * X_STEP - 20, RX_Y + 20, "rx", small=True),
    BlockDef("rx.vga", "VGA", 3 * X_STEP + 40, RX_Y, "rx"),
    BlockDef("rx.lpf", "LPF", 4 * X_STEP + 40, RX_Y, "rx"),
    BlockDef("rx.adc", "ADC", 5 * X_STEP + 40, RX_Y, "rx"),
    BlockDef("lo", "LO", 2.5 * X_STEP, LO_Y, "lo"),
    BlockDef("tx.dac", "DAC", 1 * X_STEP, TX_Y, "tx"),
    BlockDef("tx.umix", "UMIX", 2 * X_STEP, TX_Y, "tx"),
    BlockDef("tx.bpf", "BPF", 3 * X_STEP, TX_Y, "tx"),
    BlockDef("tx.drv", "DRV", 4 * X_STEP, TX_Y, "tx"),
    BlockDef("tx.pa", "PA", 5 * X_STEP, TX_Y, "tx"),
)

#: Terminal labels (not blocks): (text, x, y, row)
TERMINALS: tuple[tuple[str, float, float, str], ...] = (
    ("ANT", 18, RX_Y + 20, "rx"),
    ("codes", 6 * X_STEP + 55, RX_Y + 20, "rx"),
    ("ANT", 6 * X_STEP + 20, TX_Y + 20, "tx"),
)


@dataclass(frozen=True)
class NodeDef:
    """A probe node: name, position and the row it belongs to."""

    name: str
    x: float
    y: float
    row: str


def _node_defs() -> tuple[NodeDef, ...]:
    d = {b.path: b for b in BLOCKS}

    def between(a: str, b: str) -> float:
        return (d[a].x + BLOCK_W + d[b].x) / 2

    cy_rx, cy_tx = RX_Y + BLOCK_H / 2, TX_Y + BLOCK_H / 2
    lo = d["lo"]
    return (
        NodeDef("rx_in", 18 + (d["rx.lna"].x - 18) / 2 + 12, cy_rx, "rx"),
        NodeDef("lna_out", between("rx.lna", "rx.dmix"), cy_rx, "rx"),
        NodeDef("dmix_out", between("rx.dmix", "rx.ac") - 6, cy_rx, "rx"),
        NodeDef("vga_in", between("rx.ac", "rx.vga") + 4, cy_rx, "rx"),
        NodeDef("vga_out", between("rx.vga", "rx.lpf"), cy_rx, "rx"),
        NodeDef("adc_in", between("rx.lpf", "rx.adc"), cy_rx, "rx"),
        NodeDef("adc_out", d["rx.adc"].x + BLOCK_W + 22, cy_rx, "rx"),
        NodeDef("lo_rx", lo.x + BLOCK_W / 2 - 40, LO_Y - 20, "lo"),
        NodeDef("lo_tx", lo.x + BLOCK_W / 2 + 40, LO_Y + BLOCK_H + 20, "lo"),
        NodeDef("dac_out", between("tx.dac", "tx.umix"), cy_tx, "tx"),
        NodeDef("umix_out", between("tx.umix", "tx.bpf"), cy_tx, "tx"),
        NodeDef("drv_in", between("tx.bpf", "tx.drv"), cy_tx, "tx"),
        NodeDef("pa_in", between("tx.drv", "tx.pa"), cy_tx, "tx"),
        NodeDef("tx_out", d["tx.pa"].x + BLOCK_W + 22, cy_tx, "tx"),
    )


NODE_DEFS: tuple[NodeDef, ...] = _node_defs()
_ALIAS_OF = {v: k for k, v in INTERFACE_ALIASES.items()}


class BlockItem(QGraphicsRectItem):
    """A block: name, key numbers, badge row, coloured border."""

    def __init__(self, bd: BlockDef) -> None:
        w, h = (BLOCK_W - 30, BLOCK_H - 36) if bd.small else (BLOCK_W, BLOCK_H)
        super().__init__(0, 0, w, h)
        self.bd = bd
        self.setPos(bd.x, bd.y)
        self.setBrush(QBrush(QColor("#fbfbfb")))
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._title = QGraphicsSimpleTextItem(bd.label, self)
        f = QFont()
        f.setBold(True)
        self._title.setFont(f)
        self._title.setPos(5, 2)
        self._info = QGraphicsSimpleTextItem("", self)
        small = QFont()
        small.setPointSize(8)
        self._info.setFont(small)
        self._info.setPos(5, 20 if not bd.small else 16)
        self._badges = QGraphicsSimpleTextItem("", self)
        self._badges.setFont(small)
        self._badges.setPos(5, h - 15)
        self._badges.setBrush(QBrush(QColor("#7a5a00")))
        self.set_status("open")

    def set_status(self, status: str) -> None:
        """Border colour: green met, red not met, grey open."""
        self.status = status
        self.setPen(QPen(QColor(STATUS_COLOURS.get(status, "#9a9a9a")), 3))

    def set_info(self, text: str, badges: str) -> None:
        """Key numbers (wrapped at ``/``) and the badge string."""
        self._info.setText(text.replace(" / ", "\n") if not self.bd.small else text)
        self._badges.setText(badges)

    def mousePressEvent(self, event) -> None:  # noqa: N802
        sc = self.scene()
        if isinstance(sc, SchematicScene):
            sc.blockSelected.emit(self.bd.path)
        super().mousePressEvent(event)


class NodeItem(QGraphicsEllipseItem):
    """A probe node. Click toggles the probe (filled = probed)."""

    R = 6

    def __init__(self, nd: NodeDef) -> None:
        super().__init__(-self.R, -self.R, 2 * self.R, 2 * self.R)
        self.nd = nd
        self.setPos(nd.x, nd.y)
        self.probed = False
        self.setPen(QPen(QColor("#222"), 1.5))
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setZValue(5)
        alias = _ALIAS_OF.get(nd.name, "")
        txt = QGraphicsSimpleTextItem(f"{nd.name}\n{alias}" if alias else nd.name, self)
        f = QFont()
        f.setPointSize(6)
        txt.setFont(f)
        below = nd.name in ("lo_tx",)
        txt.setPos(-18, 8 if not below else 8)
        self._apply()

    def _apply(self) -> None:
        self.setBrush(QBrush(QColor("#1f6fd0") if self.probed else QColor("white")))

    def set_probed(self, on: bool) -> None:
        """Set the probe state (no signal)."""
        self.probed = on
        self._apply()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        sc = self.scene()
        if isinstance(sc, SchematicScene):
            sc.toggle_probe(self.nd.name)
        event.accept()


class SchematicScene(QGraphicsScene):
    """Scene with the signals ``blockSelected(str)`` and ``probesChanged(set)``."""

    blockSelected = Signal(str)
    probesChanged = Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self.blocks: dict[str, BlockItem] = {}
        self.nodes: dict[str, NodeItem] = {}
        self._row_items: dict[str, list[QGraphicsItem]] = {"rx": [], "tx": [], "lo": []}
        self._build()

    def _build(self) -> None:
        pen = QPen(QColor("#555"), 1.6)
        d = {b.path: b for b in BLOCKS}
        # wires first (under the blocks)
        def wire(x1: float, y1: float, x2: float, y2: float, row: str) -> None:
            it = QGraphicsLineItem(x1, y1, x2, y2)
            it.setPen(pen)
            self.addItem(it)
            self._row_items[row].append(it)

        cy_rx, cy_tx = RX_Y + BLOCK_H / 2, TX_Y + BLOCK_H / 2
        rx_chain = ["rx.lna", "rx.dmix", "rx.ac", "rx.vga", "rx.lpf", "rx.adc"]
        wire(40, cy_rx, d["rx.lna"].x, cy_rx, "rx")
        for a, b in zip(rx_chain, rx_chain[1:]):
            wire(d[a].x + (BLOCK_W - 30 if d[a].small else BLOCK_W), cy_rx, d[b].x, cy_rx, "rx")
        wire(d["rx.adc"].x + BLOCK_W, cy_rx, 6 * X_STEP + 50, cy_rx, "rx")
        tx_chain = ["tx.dac", "tx.umix", "tx.bpf", "tx.drv", "tx.pa"]
        for a, b in zip(tx_chain, tx_chain[1:]):
            wire(d[a].x + BLOCK_W, cy_tx, d[b].x, cy_tx, "tx")
        wire(d["tx.pa"].x + BLOCK_W, cy_tx, 6 * X_STEP + 20, cy_tx, "tx")
        lo = d["lo"]
        wire(lo.x + BLOCK_W / 2 - 40, LO_Y, d["rx.dmix"].x + BLOCK_W / 2, RX_Y + BLOCK_H, "lo")
        wire(lo.x + BLOCK_W / 2 + 40, LO_Y + BLOCK_H, d["tx.umix"].x + BLOCK_W / 2, TX_Y, "lo")
        wire(lo.x + BLOCK_W / 2 - 40, LO_Y, lo.x + BLOCK_W / 2 - 40, LO_Y - 20, "lo")
        wire(lo.x + BLOCK_W / 2 + 40, LO_Y + BLOCK_H, lo.x + BLOCK_W / 2 + 40, LO_Y + BLOCK_H + 20, "lo")

        for text, x, y, row in TERMINALS:
            t = QGraphicsSimpleTextItem(text)
            t.setPos(x, y)
            self.addItem(t)
            self._row_items[row].append(t)
        for bd in BLOCKS:
            it = BlockItem(bd)
            self.addItem(it)
            self.blocks[bd.path] = it
            self._row_items[bd.row].append(it)
        for nd in NODE_DEFS:
            ni = NodeItem(nd)
            self.addItem(ni)
            self.nodes[nd.name] = ni
            self._row_items[nd.row].append(ni)
        self.setSceneRect(self.itemsBoundingRect().adjusted(-20, -20, 20, 20))

    # -- state -----------------------------------------------------------------------------
    def probes(self) -> set[str]:
        """Names of the probed nodes."""
        return {n for n, it in self.nodes.items() if it.probed}

    def set_probes(self, names: set[str], emit: bool = False) -> None:
        """Set the probe set."""
        for n, it in self.nodes.items():
            it.set_probed(n in names)
        if emit:
            self.probesChanged.emit(self.probes())

    def toggle_probe(self, name: str) -> None:
        """Toggle one probe and emit ``probesChanged``."""
        it = self.nodes[name]
        it.set_probed(not it.probed)
        self.probesChanged.emit(self.probes())

    def set_mode(self, mode: str) -> None:
        """Grey out the row that is not active (the LO is always active)."""
        for row, items in self._row_items.items():
            op = 1.0 if row == "lo" or row == mode else 0.3
            for it in items:
                it.setOpacity(op)


class SchematicView(QGraphicsView):
    """View of the :class:`SchematicScene` with the signals of the scene re-exported."""

    blockSelected = Signal(str)
    probesChanged = Signal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.sc = SchematicScene()
        self.setScene(self.sc)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.sc.blockSelected.connect(self.blockSelected)
        self.sc.probesChanged.connect(self.probesChanged)
        self.setMinimumHeight(300)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self.fitInView(self.sc.sceneRect(), Qt.AspectRatioMode.KeepAspectRatio)

    # -- updates from the main window -------------------------------------------------------
    def update_blocks(self, summaries: dict[str, str], statuses: dict[str, str],
                      badges: dict[str, str]) -> None:
        """Key numbers, border colours and badges of every block."""
        for path, it in self.sc.blocks.items():
            it.set_status(statuses.get(path, "open"))
            it.set_info(summaries.get(path, ""), badges.get(path, ""))

    def update_node_tips(self, tips: dict[str, str]) -> None:
        """Hover text of the nodes (analytic level at the current Pin)."""
        for n, it in self.sc.nodes.items():
            alias = _ALIAS_OF.get(n, "")
            it.setToolTip(f"{n} {alias}\n{tips.get(n, '')}".strip())

    def select_block(self, path: str) -> None:
        """Highlight a block."""
        for p, it in self.sc.blocks.items():
            it.setSelected(p == path)


def badges_for(block) -> str:
    """Badge string of a block: S ideal, M measured, A assumptions, x disabled."""
    from trxsim.gui.form_model import field_specs

    s = ""
    if any(f.assumption for f in field_specs(type(block))):
        s += "A "
    if block.ideal:
        s += "S "
    if block.source == "measured":
        s += "M "
    if not block.enabled:
        s += "✕ "
    return s.strip()
