"""Sensitivity (tornado) of analytic metrics to the parameters (PLAN.md §7.5, F10)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Iterable

from trxsim.analysis.budget import compute_budget
from trxsim.params import paths
from trxsim.params.schema import ParamSet

#: Units whose fields are stepped by ±0.1 (absolute) instead of ±1 %.
DB_UNITS = {"dB", "dBm", "dBc", "dBc/Hz"}


@dataclass(frozen=True)
class TornadoRow:
    """Effect of one parameter on one metric (central difference)."""

    param: str
    metric: str
    step: float               # ± step applied to the parameter
    low: float                # metric at value − step
    high: float               # metric at value + step
    delta: float              # high − low
    derivative: float         # delta / (2·step)


def default_params(ps: ParamSet) -> list[str]:
    """Non-integer numeric parameters of the blocks and the system (no ``sim.*``)."""
    return [p.path for p in paths.numeric_paths(ps) if not p.is_int and not p.path.startswith("sim.")]


def tornado(
    ps: ParamSet,
    metrics: list[str],
    params: Iterable[str] | None = None,
    evaluate: Callable[[ParamSet], dict[str, float]] | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> list[TornadoRow]:
    """Central finite difference of each metric on each parameter.

    Step = 0.1 for dB-type fields, 1 % of the value otherwise (parameters at 0 are skipped).
    Rows are sorted by ``|delta|`` (largest first); rows with no effect are dropped.
    """
    ev = evaluate or (lambda p: compute_budget(p).metrics())
    params = default_params(ps) if params is None else list(params)
    rows: list[TornadoRow] = []
    for i, path in enumerate(params):
        if progress is not None:
            progress(i, len(params))
        if cancel is not None and cancel():
            break
        v = float(paths.get(ps, path))
        unit = paths.meta(path).get("unit", "")
        step = 0.1 if unit in DB_UNITS else 0.01 * abs(v)
        if step == 0.0:
            continue
        try:
            lo = ev(paths.set_value(ps, path, v - step))
            hi = ev(paths.set_value(ps, path, v + step))
        except (ValueError, ZeroDivisionError):
            continue
        for m in metrics:
            a, b = lo.get(m), hi.get(m)
            if a is None or b is None or not (math.isfinite(a) and math.isfinite(b)):
                continue
            d = b - a
            if d != 0.0:
                rows.append(TornadoRow(path, m, step, a, b, d, d / (2.0 * step)))
    if progress is not None and not (cancel is not None and cancel()):
        progress(len(params), len(params))
    rows.sort(key=lambda r: -abs(r.delta))
    return rows
