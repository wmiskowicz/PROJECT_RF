"""Evaluation of the requirement file against the analytic results (PLAN.md §9)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Iterable

import yaml

from trxsim.analysis.results import BudgetResults, ReqResult, Status
from trxsim.params import paths
from trxsim.params.schema import ParamSet, effective_set

DEFAULT_REQS = "req_v0_4.yaml"
OPS = ("<", "<=", ">", ">=", "in")


@dataclass(frozen=True)
class Requirement:
    """One row of the requirement file."""

    id: str
    text: str
    metric: str
    op: str
    limit: float | tuple[float, float]
    unit: str
    parameter: str = ""
    ref: str = ""


def _parse(rows: list[dict], origin: str) -> list[Requirement]:
    out: list[Requirement] = []
    seen: set[str] = set()
    for i, r in enumerate(rows):
        try:
            op = str(r["op"])
            if op not in OPS:
                raise ValueError(f"op {op!r} not in {OPS}")
            lim = r["limit"]
            if op == "in":
                lo, hi = (float(x) for x in lim)
                limit: float | tuple[float, float] = (lo, hi)
            else:
                limit = float(lim)
            req = Requirement(id=str(r["id"]), text=str(r["text"]), metric=str(r["metric"]),
                              op=op, limit=limit, unit=str(r.get("unit", "")),
                              parameter=str(r.get("parameter", "")), ref=str(r.get("ref", "")))
        except (KeyError, TypeError, ValueError) as err:
            raise ValueError(f"{origin}: row {i + 1}: {err}") from None
        if req.id in seen:
            raise ValueError(f"{origin}: duplicate requirement id {req.id}")
        seen.add(req.id)
        out.append(req)
    return out


def load_requirements(path: str | Path | None = None) -> list[Requirement]:
    """Load a requirement file (default: the bundled ``requirements/req_v0_4.yaml``)."""
    if path is None:
        text = files("trxsim.requirements").joinpath(DEFAULT_REQS).read_text(encoding="utf-8")
        origin = f"trxsim.requirements/{DEFAULT_REQS}"
    else:
        text = Path(path).read_text(encoding="utf-8")
        origin = str(path)
    from trxsim.params.io import _Loader  # YAML 1.2 floats (100.0e3)

    rows = yaml.load(text, Loader=_Loader) or []  # noqa: S506 - SafeLoader subclass
    return _parse(rows, origin)


def margin_of(value: float, op: str, limit: float | tuple[float, float]) -> float:
    """Signed margin, positive = met: ``limit − value`` for ``<``/``<=``,
    ``value − limit`` for ``>``/``>=``, ``min(value − lo, hi − value)`` for ``in``."""
    if op in ("<", "<="):
        return float(limit) - value  # type: ignore[arg-type]
    if op in (">", ">="):
        return value - float(limit)  # type: ignore[arg-type]
    lo, hi = limit  # type: ignore[misc]
    return min(value - lo, hi - value)


def status_of(value: float, op: str, limit: float | tuple[float, float]) -> Status:
    """``met`` / ``not met`` for a numeric value."""
    ok = {
        "<": lambda: value < limit,
        "<=": lambda: value <= limit,
        ">": lambda: value > limit,
        ">=": lambda: value >= limit,
        "in": lambda: limit[0] <= value <= limit[1],  # type: ignore[index]
    }[op]()
    return "met" if ok else "not met"


def metric_value(eff: ParamSet, metrics: dict[str, float], metric: str) -> float | None:
    """Value of a metric key, or of ``param:<path>`` read from the **effective** set ``eff``.

    ``None`` if missing.
    """
    if metric.startswith("param:"):
        try:
            v = paths.get(eff, metric[len("param:"):])
        except KeyError:
            return None
        return None if v is None or isinstance(v, (str, bool)) else float(v)
    v = metrics.get(metric)
    return None if v is None or (isinstance(v, float) and math.isnan(v)) else float(v)


def evaluate(
    ps: ParamSet,
    results: BudgetResults,
    reqs: Iterable[Requirement] | None = None,
    waived: Iterable[str] = (),
) -> list[ReqResult]:
    """Evaluate requirements. Status: ``met``, ``not met``, ``open`` (metric unavailable)
    or ``waived`` (IDs in ``waived``; value and margin are still reported)."""
    reqs = load_requirements() if reqs is None else list(reqs)
    waived_set = set(waived)
    metrics = results.metrics()
    eff = effective_set(ps)
    out: list[ReqResult] = []
    for r in reqs:
        v = metric_value(eff, metrics, r.metric)
        if v is None:
            margin, status = None, "open"
        else:
            margin = margin_of(v, r.op, r.limit)
            status = status_of(v, r.op, r.limit)
        if r.id in waived_set:
            status = "waived"
        out.append(ReqResult(id=r.id, text=r.text, value=v, limit=r.limit, op=r.op, unit=r.unit,
                             margin=margin, status=status, metric=r.metric,
                             parameter=r.parameter, ref=r.ref))
    return out
