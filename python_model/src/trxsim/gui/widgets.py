"""Small reusable widgets: engineering-notation spin box, collapsible section, debouncer."""

from __future__ import annotations

import math
import re

from PySide6.QtCore import QObject, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QValidator
from PySide6.QtWidgets import QAbstractSpinBox, QToolButton, QVBoxLayout, QWidget

# ----------------------------------------------------------------------------------------
# Engineering notation (pure functions)
# ----------------------------------------------------------------------------------------

_PREFIX_EXP = {"f": -15, "p": -12, "n": -9, "u": -6, "µ": -6, "μ": -6, "m": -3,
               "k": 3, "M": 6, "G": 9, "T": 12}
_EXP_PREFIX = {-15: "f", -12: "p", -9: "n", -6: "µ", -3: "m", 0: "", 3: "k", 6: "M", 9: "G", 12: "T"}

#: Base units that take SI prefixes (``80 fF``, ``6 GHz``). Others are shown as plain numbers.
ENG_BASES: tuple[str, ...] = ("Hz/V", "Hz", "Vpp", "V", "F", "s", "Ω")


def split_unit(unit: str) -> tuple[str, str] | None:
    """``(base, tail)`` when ``unit`` takes SI prefixes, else ``None``.

    ``"V pk"`` gives ``("V", " pk")``; ``"Hz"`` gives ``("Hz", "")``; ``"dB"`` gives ``None``.
    """
    for base in ENG_BASES:
        if unit == base:
            return base, ""
        if unit.startswith(base + " "):
            return base, unit[len(base):]
    return None


def format_eng(value: float, unit: str = "", digits: int = 4) -> str:
    """``format_eng(80e-15, "F") == "80 fF"``. Units without SI prefixes get a plain number."""
    parts = split_unit(unit)
    if parts is None:
        return f"{value:.{digits}g}"
    base, tail = parts
    if value == 0 or not math.isfinite(value):
        return f"{value:g} {base}{tail}"
    exp3 = int(math.floor(math.log10(abs(value)) / 3) * 3)
    exp3 = max(min(exp3, 12), -15)
    txt = f"{value / 10.0**exp3:.{digits}g}"
    if abs(float(txt)) >= 1000 and exp3 < 12:  # rounding carried over
        exp3 += 3
        txt = f"{value / 10.0**exp3:.{digits}g}"
    return f"{txt} {_EXP_PREFIX[exp3]}{base}{tail}"


_NUM = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$")


def parse_eng(text: str, unit: str = "") -> float:
    """Parse ``"80 fF"``, ``"6G"``, ``"4e-9"``, ``"-12.5"``, ``"0.7 V pk"``. Raises ``ValueError``.

    The unit suffix is optional. An SI prefix is accepted when ``unit`` takes prefixes; a
    bare number is in the unit of the field.
    """
    s = text.strip().replace(",", ".")
    if not s:
        raise ValueError("empty")
    parts = split_unit(unit)
    mult = 1.0
    if parts is not None:
        base, tail = parts
        if tail and s.endswith(tail):
            s = s[: -len(tail)].rstrip()
        if s.endswith(base):
            s = s[: -len(base)].rstrip()
        elif base == "Ω" and s.endswith("Ohm"):
            s = s[:-3].rstrip()
        if s and s[-1] in _PREFIX_EXP:
            mult = 10.0 ** _PREFIX_EXP[s[-1]]
            s = s[:-1].rstrip()
    else:
        u = unit.strip()
        if u and s.endswith(u):
            s = s[: -len(u)].rstrip()
    if not _NUM.match(s):
        raise ValueError(f"cannot parse {text!r}")
    return float(s) * mult


# ----------------------------------------------------------------------------------------
# EngSpinBox
# ----------------------------------------------------------------------------------------

class EngSpinBox(QAbstractSpinBox):
    """Float editor with SI-prefix parsing and display (``80 fF``, ``6 GHz``).

    Not a ``QDoubleSpinBox``: Qt rounds those to ``decimals``, which loses ``80e-15``.
    ``valueChanged(float)`` is emitted when the user commits a value or steps it.
    """

    valueChanged = Signal(float)

    def __init__(self, unit: str = "", *, minimum: float | None = None, maximum: float | None = None,
                 step: float | None = None, decimals: int = 3, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._unit = unit
        self._min = -math.inf if minimum is None else float(minimum)
        self._max = math.inf if maximum is None else float(maximum)
        self._step = step
        self._decimals = decimals
        self._value = 0.0
        self.setKeyboardTracking(False)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.setAccelerated(True)
        self.editingFinished.connect(self._commit)
        self._refresh_text()

    def value(self) -> float:
        """Current value in SI/field units."""
        return self._value

    def setValue(self, v: float) -> None:  # noqa: N802 - Qt naming
        """Set the value without emitting ``valueChanged``."""
        self._value = min(max(float(v), self._min), self._max)
        self._refresh_text()

    def unit(self) -> str:
        """The unit string given at construction."""
        return self._unit

    def setUnit(self, unit: str) -> None:  # noqa: N802 - Qt naming
        """Change the display unit (sweep X changes)."""
        self._unit = unit
        self._refresh_text()

    def text_for(self, v: float) -> str:
        """Display text of a value."""
        if split_unit(self._unit) is not None:
            return format_eng(v, self._unit)
        if v == 0 or abs(v) >= 10.0 ** -self._decimals:
            return f"{v:.{self._decimals}f}"
        return f"{v:.4g}"

    def _refresh_text(self) -> None:
        self.lineEdit().setText(self.text_for(self._value))

    def _commit(self) -> None:
        try:
            v = parse_eng(self.lineEdit().text(), self._unit)
        except ValueError:
            self._refresh_text()
            return
        v = min(max(v, self._min), self._max)
        changed = v != self._value
        self._value = v
        self._refresh_text()
        if changed:
            self.valueChanged.emit(v)

    def stepBy(self, steps: int) -> None:  # noqa: N802
        """Add ``steps`` times the field step (default: about 1 % of the value, or 1)."""
        try:
            self._value = min(max(parse_eng(self.lineEdit().text(), self._unit), self._min), self._max)
        except ValueError:
            pass
        step = self._step
        if step is None:
            step = abs(self._value) * 0.01 or 1.0
            e = 10.0 ** math.floor(math.log10(step))
            step = e * (1 if step / e < 1.5 else 2 if step / e < 3.5 else 5)
        v = min(max(self._value + steps * step, self._min), self._max)
        if v != self._value:
            self._value = v
            self._refresh_text()
            self.valueChanged.emit(v)

    def stepEnabled(self) -> QAbstractSpinBox.StepEnabledFlag:  # noqa: N802
        return QAbstractSpinBox.StepEnabledFlag.StepUpEnabled | QAbstractSpinBox.StepEnabledFlag.StepDownEnabled

    def validate(self, text: str, pos: int) -> tuple[QValidator.State, str, int]:
        """Accept anything that could still become a number."""
        try:
            parse_eng(text, self._unit)
            return QValidator.State.Acceptable, text, pos
        except ValueError:
            ok = re.fullmatch(r"[+-]?[\d.,]*([eE][+-]?\d*)?\s*\S{0,8}", text) is not None
            return (QValidator.State.Intermediate if ok else QValidator.State.Invalid), text, pos

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(110, super().sizeHint().height())


# ----------------------------------------------------------------------------------------
# Collapsible section
# ----------------------------------------------------------------------------------------

class CollapsibleSection(QWidget):
    """A header button that shows or hides a content widget."""

    def __init__(self, title: str, content: QWidget, expanded: bool = True,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._btn = QToolButton()
        self._btn.setStyleSheet("QToolButton { border: none; font-weight: bold; }")
        self._btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._btn.setCheckable(True)
        self._btn.setText(title)
        self._content = content
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        lay.addWidget(self._btn)
        lay.addWidget(content)
        self._btn.toggled.connect(self._toggle)
        self._btn.setChecked(expanded)
        self._toggle(expanded)

    def _toggle(self, on: bool) -> None:
        self._btn.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        self._content.setVisible(on)

    def is_expanded(self) -> bool:
        """True when the content is shown."""
        return self._btn.isChecked()

    def set_expanded(self, on: bool) -> None:
        """Show or hide the content."""
        self._btn.setChecked(on)


# ----------------------------------------------------------------------------------------
# Debouncer
# ----------------------------------------------------------------------------------------

class Debouncer(QObject):
    """Collapses bursts of ``trigger()`` into one ``fired`` signal ``delay_ms`` after the last."""

    fired = Signal()

    def __init__(self, delay_ms: int = 150, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(delay_ms)
        self._timer.timeout.connect(self.fired)

    def trigger(self) -> None:
        """(Re)start the timer."""
        self._timer.start()

    def flush(self) -> None:
        """Fire now if pending."""
        if self._timer.isActive():
            self._timer.stop()
            self.fired.emit()

    @property
    def pending(self) -> bool:
        """True while waiting."""
        return self._timer.isActive()
