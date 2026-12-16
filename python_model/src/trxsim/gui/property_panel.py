"""Property panel generated from the pydantic field metadata (PLAN.md §12.3).

One editor per field, built from :func:`trxsim.gui.form_model.field_specs`. Nothing is
hand-written per block. Every edit writes straight into the shared ``ParamSet`` and emits
``paramsChanged``; the main window debounces it and recomputes the budget.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QScrollArea,
    QSpinBox, QToolButton, QVBoxLayout, QWidget,
)
from pydantic import ValidationError

from trxsim.analysis.requirements import Requirement
from trxsim.analysis.results import ReqResult
from trxsim.gui.form_model import (
    BLOCK_TITLES, PANEL_PATHS, FieldSpec, field_specs, get_by_path, grouped, req_matches,
)
from trxsim.gui.status import format_limit
from trxsim.gui.widgets import CollapsibleSection, EngSpinBox, format_eng, parse_eng, split_unit
from trxsim.params import io
from trxsim.params.schema import BlockBase, ParamSet

class ChipLabel(QLabel):
    """Requirement chip; a click emits ``clicked(req_id)`` (the ID is set with ``set_target``)."""

    clicked = Signal(str)

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.target = ""

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if self.target:
            self.clicked.emit(self.target)
        super().mousePressEvent(event)


_CHIP_COLOURS = {"met": "#2e9d4f", "not met": "#d03a3a", "open": "#888888", "waived": "#c8a200"}


class PropertyPanel(QWidget):
    """Form for one block (or ``system`` / ``sim``) of the shared parameter set."""

    paramsChanged = Signal()
    requirementClicked = Signal(str)
    pathChanged = Signal(str)

    def __init__(self, ps: ParamSet, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._ps = ps
        self._defaults: ParamSet = io.load_default()
        self._path = "rx.lna"
        self._reqs: list[Requirement] = []
        self._req_results: dict[str, ReqResult] = {}
        self._editors: dict[str, QWidget] = {}
        self._reset_btns: dict[str, QToolButton] = {}
        self._meas_edits: dict[str, QLineEdit] = {}
        self._building = False

        outer = QVBoxLayout(self)
        outer.setContentsMargins(4, 4, 4, 4)
        top = QHBoxLayout()
        self._selector = QComboBox()
        for p in PANEL_PATHS:
            self._selector.addItem(BLOCK_TITLES[p], p)
        self._selector.currentIndexChanged.connect(lambda _i: self.show_block(self._selector.currentData()))
        top.addWidget(QLabel("Block:"))
        top.addWidget(self._selector, 1)
        outer.addLayout(top)

        self._switch_box = QWidget()
        outer.addWidget(self._switch_box)
        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        outer.addWidget(self._scroll, 1)
        self.show_block(self._path)

    # -- public ---------------------------------------------------------------------------
    @property
    def path(self) -> str:
        """Dotted path of the block shown."""
        return self._path

    def set_paramset(self, ps: ParamSet) -> None:
        """Replace the parameter set (open / reset) and rebuild the form."""
        self._ps = ps
        self.rebuild()

    def set_requirements(self, reqs: list[Requirement], results: list[ReqResult]) -> None:
        """Requirement texts (tooltips) and status (chip colours)."""
        self._reqs = list(reqs)
        self._req_results = {r.id: r for r in results}
        self._update_chips()

    def show_block(self, path: str) -> None:
        """Show the form of a block (``"rx.lna"``, ``"system"`` …)."""
        if path not in PANEL_PATHS:
            return
        self._path = path
        idx = self._selector.findData(path)
        if idx >= 0 and self._selector.currentIndex() != idx:
            self._selector.blockSignals(True)
            self._selector.setCurrentIndex(idx)
            self._selector.blockSignals(False)
        self.rebuild()
        self.pathChanged.emit(path)

    def refresh_values(self) -> None:
        """Re-read every editor from the parameter set (after an external change)."""
        self._building = True
        try:
            model = get_by_path(self._ps, self._path)
            for name, w in self._editors.items():
                self._set_editor(w, getattr(model, name))
            self._update_reset_buttons()
        finally:
            self._building = False

    def field_editor(self, name: str) -> QWidget | None:
        """The editor widget of a field (for tests)."""
        return self._editors.get(name)

    # -- build ----------------------------------------------------------------------------
    def rebuild(self) -> None:
        """Rebuild the form for the current path."""
        self._building = True
        self._editors.clear()
        self._reset_btns.clear()
        self._meas_edits.clear()
        model = get_by_path(self._ps, self._path)
        is_block = isinstance(model, BlockBase)
        measured = is_block and model.source == "measured"

        # switches
        sw = QWidget()
        lay = QHBoxLayout(sw)
        lay.setContentsMargins(0, 0, 0, 0)
        if is_block:
            for name, text in (("enabled", "enabled"), ("ideal", "ideal")):
                cb = QCheckBox(text)
                cb.setChecked(getattr(model, name))
                cb.toggled.connect(lambda v, n=name: self._set_field(n, bool(v), rebuild=False))
                lay.addWidget(cb)
                self._editors[name] = cb
            lay.addWidget(QLabel("source:"))
            src = QComboBox()
            src.addItems(["budget", "measured"])
            src.setCurrentText(model.source)
            src.currentTextChanged.connect(lambda v: self._set_field("source", v, rebuild=True))
            lay.addWidget(src)
            self._editors["source"] = src
        lay.addStretch(1)
        old = self._switch_box
        self._switch_box = sw
        self.layout().replaceWidget(old, sw)  # type: ignore[union-attr]
        old.deleteLater()

        body = QWidget()
        vlay = QVBoxLayout(body)
        vlay.setContentsMargins(0, 0, 0, 0)
        specs = field_specs(type(model))
        for group, gspecs in grouped(specs):
            content = QWidget()
            grid = QGridLayout(content)
            grid.setContentsMargins(8, 0, 0, 4)
            grid.setHorizontalSpacing(6)
            grid.setVerticalSpacing(2)
            for row, s in enumerate(gspecs):
                self._add_row(grid, row, s, model, measured)
            vlay.addWidget(CollapsibleSection(group, content, expanded=True))
        vlay.addStretch(1)
        self._scroll.setWidget(body)
        self._building = False
        self._update_reset_buttons()
        self._update_chips()

    def _add_row(self, grid: QGridLayout, row: int, s: FieldSpec, model: Any, measured: bool) -> None:
        value = getattr(model, s.name)
        lab = QLabel(s.label)
        lab.setToolTip(s.name)
        grid.addWidget(lab, row, 0)
        ed = self._make_editor(s)
        self._set_editor(ed, value)
        self._editors[s.name] = ed
        grid.addWidget(ed, row, 1)
        col = 2
        if measured:
            if s.numeric:
                me = QLineEdit()
                me.setPlaceholderText("budget")
                me.setMaximumWidth(90)
                m = model.measured.get(s.name)
                if m is not None:
                    me.setText(self._fmt_value(s, m))
                me.editingFinished.connect(lambda sp=s, w=me: self._measured_edited(sp, w))
                self._meas_edits[s.name] = me
                grid.addWidget(me, row, col)
            col += 1
        unit_txt = "" if split_unit(s.unit) is not None else s.unit
        grid.addWidget(QLabel(unit_txt), row, col)
        chip = ChipLabel(s.req or "")
        chip.clicked.connect(self.requirementClicked)
        chip.setCursor(Qt.CursorShape.PointingHandCursor)
        chip.setObjectName(f"chip_{s.name}")
        chip.setProperty("req", s.req or "")
        grid.addWidget(chip, row, col + 1)
        badge = QLabel("A" if s.assumption else "")
        badge.setStyleSheet("color: white; background: #e0a000; border-radius: 6px; padding: 0 4px; font-weight: bold;")
        badge.setVisible(s.assumption)
        badge.setToolTip("Assumption: this value is not in the LaTeX documentation")
        grid.addWidget(badge, row, col + 2)
        rb = QToolButton()
        rb.setText("↺")
        rb.setToolTip("Reset to the LaTeX default")
        rb.clicked.connect(lambda _=False, sp=s: self._reset_field(sp))
        self._reset_btns[s.name] = rb
        grid.addWidget(rb, row, col + 3)

    def _make_editor(self, s: FieldSpec) -> QWidget:
        if s.kind == "bool":
            w: QWidget = QCheckBox()
            w.toggled.connect(lambda v, sp=s: self._edited(sp, bool(v)))
        elif s.kind == "choice":
            w = QComboBox()
            w.addItems(list(s.choices))
            w.currentTextChanged.connect(lambda v, sp=s: self._edited(sp, v))
        elif s.kind == "int":
            w = QSpinBox()
            w.setRange(int(s.minimum) if s.minimum is not None else -2**31,
                       int(s.maximum) if s.maximum is not None else 2**31 - 1)
            w.setKeyboardTracking(False)
            if s.step:
                w.setSingleStep(int(s.step))
            w.valueChanged.connect(lambda v, sp=s: self._edited(sp, int(v)))
        elif s.kind == "float":
            w = EngSpinBox(s.unit, minimum=s.minimum, maximum=s.maximum, step=s.step, decimals=s.decimals)
            w.valueChanged.connect(lambda v, sp=s: self._edited(sp, float(v)))
        else:
            w = QLineEdit()
            w.editingFinished.connect(lambda sp=s, ww=w: self._edited(sp, ww.text()))
        return w

    @staticmethod
    def _fmt_value(s: FieldSpec, v: float) -> str:
        return format_eng(v, s.unit) if split_unit(s.unit) is not None else f"{v:g}"

    @staticmethod
    def _set_editor(w: QWidget, v: Any) -> None:
        w.blockSignals(True)
        try:
            if isinstance(w, QCheckBox):
                w.setChecked(bool(v))
            elif isinstance(w, QComboBox):
                w.setCurrentText(str(v))
            elif isinstance(w, QSpinBox):
                w.setValue(int(v))
            elif isinstance(w, EngSpinBox):
                w.setValue(float(v))
            elif isinstance(w, QLineEdit):
                w.setText(str(v))
        finally:
            w.blockSignals(False)

    # -- edits ----------------------------------------------------------------------------
    def _set_field(self, name: str, value: Any, rebuild: bool = False) -> bool:
        model = get_by_path(self._ps, self._path)
        try:
            setattr(model, name, value)
        except (ValidationError, ValueError):
            self.refresh_values()
            return False
        if rebuild:
            self.rebuild()
        self.paramsChanged.emit()
        return True

    def _edited(self, s: FieldSpec, value: Any) -> None:
        if self._building:
            return
        if self._set_field(s.name, value):
            self._update_reset_buttons()

    def _measured_edited(self, s: FieldSpec, w: QLineEdit) -> None:
        model = get_by_path(self._ps, self._path)
        d = dict(model.measured)
        txt = w.text().strip()
        if not txt:
            d.pop(s.name, None)
        else:
            try:
                d[s.name] = parse_eng(txt, s.unit)
            except ValueError:
                w.setText(self._fmt_value(s, d[s.name]) if s.name in d else "")
                return
        self._set_field("measured", d)

    def _default_of(self, name: str) -> Any:
        return getattr(get_by_path(self._defaults, self._path), name)

    def _reset_field(self, s: FieldSpec) -> None:
        self._set_field(s.name, self._default_of(s.name))
        self.refresh_values()

    def _update_reset_buttons(self) -> None:
        model = get_by_path(self._ps, self._path)
        for name, btn in self._reset_btns.items():
            btn.setVisible(getattr(model, name) != self._default_of(name))

    # -- requirement chips -----------------------------------------------------------------
    def _update_chips(self) -> None:
        for chip in self.findChildren(QLabel):
            req = chip.property("req") if chip.objectName().startswith("chip_") else None
            if not req:
                continue
            ids = [r.id for r in self._reqs if req_matches(req, r.id)]
            stats = [self._req_results[i].status for i in ids if i in self._req_results]
            status = "not met" if "not met" in stats else "met" if "met" in stats else "open"
            lines = [f"{r.id}: {r.text}\nlimit: {format_limit(r.op, r.limit, r.unit)}"
                     for r in self._reqs if r.id in ids]
            tip = "\n".join(lines) or f"{req}: no checked limit"
            if isinstance(chip, ChipLabel):
                bad = [i for i in ids if i in self._req_results and self._req_results[i].status == "not met"]
                chip.target = (bad or ids or [""])[0]
            chip.setToolTip(tip)
            chip.setStyleSheet(
                f"color: white; background: {_CHIP_COLOURS[status]}; border-radius: 3px; padding: 0 3px;")

    def chip_text(self, name: str) -> str:
        """Requirement chip text of a field (tests)."""
        w = self.findChild(QLabel, f"chip_{name}")
        return w.text() if w else ""
