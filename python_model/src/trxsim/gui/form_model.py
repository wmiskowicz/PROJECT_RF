"""Form description generated from the pydantic field metadata (PLAN.md §5.1, §12.3).

Pure logic, no Qt: the property panel builds one editor per :class:`FieldSpec`. Nothing is
written by hand per block.
"""

from __future__ import annotations

import typing
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel

from trxsim.params.schema import GROUPS, BlockBase, ParamSet, field_meta

#: Dotted paths shown by the property panel selector (blocks + the two non-block models).
PANEL_PATHS: tuple[str, ...] = (
    "lo", "rx.lna", "rx.dmix", "rx.ac", "rx.vga", "rx.lpf", "rx.adc",
    "tx.dac", "tx.umix", "tx.bpf", "tx.drv", "tx.pa", "system", "sim",
)

#: Short block titles.
BLOCK_TITLES: dict[str, str] = {
    "lo": "LO", "rx.lna": "LNA", "rx.dmix": "DMIX", "rx.ac": "AC coupling", "rx.vga": "VGA",
    "rx.lpf": "LPF", "rx.adc": "ADC", "tx.dac": "DAC", "tx.umix": "UMIX", "tx.bpf": "BPF",
    "tx.drv": "DRV", "tx.pa": "PA", "system": "System", "sim": "Simulation",
}


@dataclass(frozen=True)
class FieldSpec:
    """Everything the panel needs to build the editor of one field."""

    name: str
    label: str
    group: str
    unit: str
    req: str | None
    kind: Literal["float", "int", "bool", "choice", "str"]
    choices: tuple[str, ...] = ()
    minimum: float | None = None
    maximum: float | None = None
    step: float | None = None
    decimals: int = 3
    assumption: bool = False
    tol_of: str | None = None
    default: Any = None

    @property
    def numeric(self) -> bool:
        """True for float and int fields."""
        return self.kind in ("float", "int")


def get_by_path(ps: ParamSet, path: str) -> BaseModel:
    """The (sub-)model at a dotted path such as ``"rx.lna"``."""
    obj: Any = ps
    for part in path.split("."):
        obj = getattr(obj, part)
    return obj


def _kind(annotation: Any) -> tuple[str, tuple[str, ...]]:
    if typing.get_origin(annotation) is Literal:
        return "choice", tuple(str(a) for a in typing.get_args(annotation))
    if annotation is bool:
        return "bool", ()
    if annotation is int:
        return "int", ()
    if annotation is float:
        return "float", ()
    if annotation is str:
        return "str", ()
    return "other", ()


def field_specs(model_cls: type[BaseModel]) -> list[FieldSpec]:
    """One :class:`FieldSpec` per editable field, in declaration order.

    The :class:`BlockBase` switches (``enabled``, ``ideal``, ``source``, ``measured``,
    ``notes``) are not included: the panel handles them itself. Sub-models are skipped.
    """
    out: list[FieldSpec] = []
    for name, f in model_cls.model_fields.items():
        if issubclass(model_cls, BlockBase) and name in BlockBase.model_fields:
            continue
        kind, choices = _kind(f.annotation)
        if kind == "other" or name == "schema_version":
            continue
        m = field_meta(model_cls, name)
        group = m.get("group") or "Model"
        out.append(
            FieldSpec(
                name=name,
                label=m.get("label") or name,
                group=group if group in GROUPS else "Model",
                unit=m.get("unit") or "",
                req=m.get("req"),
                kind=kind,  # type: ignore[arg-type]
                choices=choices,
                minimum=m.get("min"),
                maximum=m.get("max"),
                step=m.get("step"),
                decimals=int(m.get("decimals", 3)),
                assumption=bool(m.get("assumption", False)),
                tol_of=m.get("tol_of"),
                default=f.default,
            )
        )
    return out


def grouped(specs: list[FieldSpec]) -> list[tuple[str, list[FieldSpec]]]:
    """Specs grouped in the display order of :data:`GROUPS` (empty groups omitted)."""
    return [(g, [s for s in specs if s.group == g]) for g in GROUPS if any(s.group == g for s in specs)]


def req_matches(req: str | None, req_id: str) -> bool:
    """True when a field's requirement ID (``"LNA-15"``) covers a checker ID (``"LNA-15a"``)."""
    if not req:
        return False
    return req_id == req or (req_id.startswith(req) and req_id[len(req):].isalpha())
