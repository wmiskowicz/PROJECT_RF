"""Get / set parameters by dotted path, e.g. ``"rx.dmix.iip3_vpk"`` (used by sweeps).

Entries of a block's ``measured`` dict are addressed as ``"rx.lna.measured.gain_db"`` (the
same form :func:`trxsim.params.io.diff` reports). Getting a missing entry returns ``None``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from trxsim.params.schema import BlockBase, ParamSet, field_meta, numeric_fields


def _resolve(ps: BaseModel, path: str) -> tuple[BaseModel, str]:
    parts = path.split(".")
    obj: Any = ps
    for i, p in enumerate(parts[:-1]):
        if not isinstance(obj, BaseModel) or p not in type(obj).model_fields:
            raise KeyError(f"unknown parameter path {path!r} (at {'.'.join(parts[: i + 1])!r})")
        obj = getattr(obj, p)
    last = parts[-1]
    if not isinstance(obj, BaseModel) or last not in type(obj).model_fields:
        raise KeyError(f"unknown parameter path {path!r}")
    return obj, last


def _split_measured(path: str) -> tuple[str, str] | None:
    """``"rx.lna.measured.gain_db"`` → ``("rx.lna", "gain_db")``; else ``None``."""
    head, sep, tail = path.rpartition(".measured.")
    return (head, tail) if sep and "." not in tail else None


def get(ps: ParamSet, path: str) -> Any:
    """Value at a dotted path (``None`` for a missing ``measured`` entry)."""
    m = _split_measured(path)
    if m:
        blk = get(ps, m[0])
        if not isinstance(blk, BlockBase):
            raise KeyError(f"{m[0]!r} is not a block")
        if m[1] not in numeric_fields(type(blk)):
            raise KeyError(f"unknown measured field {path!r}")
        return blk.measured.get(m[1])
    obj, name = _resolve(ps, path)
    return getattr(obj, name)


def set_value(ps: ParamSet, path: str, value: Any) -> ParamSet:
    """Return a **copy** of ``ps`` with the value at ``path`` replaced (validated).

    For a ``measured`` entry, ``value=None`` removes it.
    """
    out = ps.model_copy(deep=True)
    m = _split_measured(path)
    try:
        if m:
            blk = get(out, m[0])
            if not isinstance(blk, BlockBase):
                raise KeyError(f"{m[0]!r} is not a block")
            meas = dict(blk.measured)
            if value is None:
                meas.pop(m[1], None)
            else:
                meas[m[1]] = float(value)
            blk.measured = meas
        else:
            obj, name = _resolve(out, path)
            setattr(obj, name, value)
    except ValidationError as err:
        raise ValueError(f"{path}: {err.errors()[0]['msg']} (got {value!r})") from None
    return out


def meta(path: str) -> dict[str, Any]:
    """Field metadata (unit, label, group, req, …) of a dotted path."""
    m = _split_measured(path)
    if m:
        path = f"{m[0]}.{m[1]}"
    obj, name = _resolve(ParamSet(), path)
    return field_meta(type(obj), name)


@dataclass(frozen=True)
class NumericPath:
    """A numeric parameter reachable by a dotted path, with its metadata.

    ``is_int`` marks integer fields (codes, bits, filter order, seed): sensitivity and
    Monte Carlo skip them; sweeps step them by whole numbers.
    """

    path: str
    value: float
    unit: str
    label: str
    group: str
    req: str | None
    tol_of: str | None
    assumption: bool
    is_int: bool


def numeric_paths(ps: ParamSet) -> list[NumericPath]:
    """All numeric (float/int, not bool) parameters of a set, in schema order."""
    out: list[NumericPath] = []

    def walk(obj: BaseModel, prefix: str) -> None:
        cls = type(obj)
        nums = set(numeric_fields(cls))
        for name, finfo in cls.model_fields.items():
            v = getattr(obj, name)
            if isinstance(v, BaseModel):
                walk(v, f"{prefix}{name}.")
            elif name in nums and name != "schema_version":
                m = field_meta(cls, name)
                out.append(
                    NumericPath(
                        path=f"{prefix}{name}", value=float(v), unit=m.get("unit", ""),
                        label=m.get("label", name), group=m.get("group", "Model"),
                        req=m.get("req"), tol_of=m.get("tol_of"),
                        assumption=bool(m.get("assumption", False)),
                        is_int=finfo.annotation is int,
                    )
                )

    walk(ps, "")
    return out
