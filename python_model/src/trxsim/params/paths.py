"""Get / set parameters by dotted path, e.g. ``"rx.dmix.iip3_vpk"`` (used by sweeps)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, ValidationError

from trxsim.params.schema import ParamSet, field_meta, numeric_fields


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


def get(ps: ParamSet, path: str) -> Any:
    """Value at a dotted path."""
    obj, name = _resolve(ps, path)
    return getattr(obj, name)


def set_value(ps: ParamSet, path: str, value: Any) -> ParamSet:
    """Return a **copy** of ``ps`` with the value at ``path`` replaced (validated)."""
    out = ps.model_copy(deep=True)
    obj, name = _resolve(out, path)
    try:
        setattr(obj, name, value)
    except ValidationError as err:
        raise ValueError(f"{path}: {err.errors()[0]['msg']} (got {value!r})") from None
    return out


def meta(path: str) -> dict[str, Any]:
    """Field metadata (unit, label, group, req, …) of a dotted path."""
    obj, name = _resolve(ParamSet(), path)
    return field_meta(type(obj), name)


@dataclass(frozen=True)
class NumericPath:
    """A numeric parameter reachable by a dotted path, with its metadata."""

    path: str
    value: float
    unit: str
    label: str
    group: str
    req: str | None
    tol_of: str | None
    assumption: bool


def numeric_paths(ps: ParamSet) -> list[NumericPath]:
    """All numeric (float/int, not bool) parameters of a set, in schema order."""
    out: list[NumericPath] = []

    def walk(obj: BaseModel, prefix: str) -> None:
        cls = type(obj)
        nums = set(numeric_fields(cls))
        for name in cls.model_fields:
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
                    )
                )

    walk(ps, "")
    return out
