"""Analytic sweeps: any numeric parameter, Pin or VGA code → any metric (PLAN.md §12.7, F7).

X is one of
- ``"pin_dbm"``: the RX input power (the budget is evaluated at that Pin, AGC or manual code);
- ``"vga_code"``: the VGA code (forced, at ``pin_dbm``);
- a dotted parameter path (``"rx.dmix.iip3_vpk"``, ``"lo.amp_vpp_diff"``, …).

Y is any key of :meth:`BudgetResults.metrics` or ``"param:<path>"`` (the requirement metric
syntax, read from the effective set). The requirement limits of the plotted metrics are
returned too, so the plot can draw them as dashed lines.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Callable, Iterable, Literal

import numpy as np

from trxsim.analysis.budget import compute_budget
from trxsim.analysis.requirements import Requirement, load_requirements, metric_value
from trxsim.params import paths
from trxsim.params.schema import ParamSet, effective_set

X_PIN = "pin_dbm"
X_CODE = "vga_code"

ProgressFn = Callable[[int, int], None]        # (done, total)
CancelFn = Callable[[], bool]


@dataclass(frozen=True)
class LimitLine:
    """A requirement limit drawn on a sweep plot."""

    req_id: str
    op: str
    limit: float | tuple[float, float]


@dataclass(frozen=True)
class SweepResult:
    """``y[metric][i]`` is the metric at ``x[i]`` (``nan`` where the point is invalid)."""

    x_name: str
    x_unit: str
    x: np.ndarray
    y: dict[str, np.ndarray]
    limits: dict[str, tuple[LimitLine, ...]] = field(default_factory=dict)
    errors: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()           # caveats to show with the plot (e.g. real-mixer EVM)

    def to_csv(self) -> str:
        """CSV text: one column for X and one per metric."""
        cols = [self.x] + [self.y[k] for k in self.y]
        head = ",".join([self.x_name, *self.y])
        body = "\n".join(",".join(f"{v:.10g}" for v in row) for row in np.column_stack(cols))
        return f"{head}\n{body}\n"


def sweep_points(start: float, stop: float, points: int,
                 scale: Literal["lin", "log"] = "lin", is_int: bool = False) -> np.ndarray:
    """``points`` values from ``start`` to ``stop`` (linear or logarithmic).

    Integer X (codes, bits): rounded and de-duplicated. Log scale needs ``start, stop > 0``.
    """
    if points < 1:
        raise ValueError("points must be >= 1")
    if scale == "log":
        if start <= 0 or stop <= 0:
            raise ValueError("a log sweep needs start > 0 and stop > 0")
        v = np.geomspace(start, stop, points)
    else:
        v = np.linspace(start, stop, points)
    if is_int:
        v = np.unique(np.round(v)).astype(float)
        if start > stop:
            v = v[::-1]
    return v


def x_choices(ps: ParamSet) -> list[str]:
    """Valid X names: Pin, VGA code and every numeric parameter path."""
    return [X_PIN, X_CODE, *(p.path for p in paths.numeric_paths(ps))]


def x_unit(x: str) -> str:
    """Display unit of an X name."""
    if x == X_PIN:
        return "dBm"
    if x == X_CODE:
        return ""
    return paths.meta(x).get("unit", "")


def x_is_int(ps: ParamSet, x: str) -> bool:
    """True for the VGA code and integer parameters."""
    if x == X_CODE:
        return True
    if x == X_PIN:
        return False
    return any(p.path == x and p.is_int for p in paths.numeric_paths(ps))


def y_choices(ps: ParamSet) -> list[str]:
    """Scalar metric keys of the analytic budget (sorted)."""
    return sorted(compute_budget(ps).metrics())


def limit_lines(metrics: Iterable[str], reqs: Iterable[Requirement] | None = None) -> dict[str, tuple[LimitLine, ...]]:
    """Requirement limits for each metric that a requirement checks."""
    reqs = load_requirements() if reqs is None else list(reqs)
    out: dict[str, tuple[LimitLine, ...]] = {}
    for m in metrics:
        lines = tuple(LimitLine(r.id, r.op, r.limit) for r in reqs if r.metric == m)
        if lines:
            out[m] = lines
    return out


def analytic_sweep(
    ps: ParamSet,
    x: str,
    values: Iterable[float],
    metrics: list[str],
    pin_dbm: float | None = None,
    code: int | None = None,
    progress: ProgressFn | None = None,
    cancel: CancelFn | None = None,
    reqs: Iterable[Requirement] | None = None,
) -> SweepResult:
    """Evaluate ``compute_budget`` at each X value and collect the metrics.

    ``pin_dbm``/``code`` are the operating point for the other X kinds (``None`` = the
    parameter-set defaults). A point whose parameter value fails validation gives ``nan``
    and an entry in ``errors``. ``cancel()`` is checked between points.
    """
    xs = np.asarray(list(values), dtype=float)
    ys = {m: np.full(xs.size, math.nan) for m in metrics}
    errors: list[str] = []
    is_int = x_is_int(ps, x)
    if x not in (X_PIN, X_CODE):
        paths.get(ps, x)  # KeyError early for an unknown path
    for i, v in enumerate(xs):          # loop over sweep points (PLAN.md §0 rule 5)
        if cancel is not None and cancel():
            errors.append(f"cancelled after {i} of {xs.size} points")
            break
        val = int(round(v)) if is_int else float(v)
        try:
            if x == X_PIN:
                p, res = ps, compute_budget(ps, pin_dbm=val, code=code)
            elif x == X_CODE:
                p, res = ps, compute_budget(ps, pin_dbm=pin_dbm, code=val)
            else:
                p = paths.set_value(ps, x, val)
                res = compute_budget(p, pin_dbm=pin_dbm, code=code)
        except (ValueError, ZeroDivisionError) as e:
            errors.append(f"{x} = {val:g}: {e}".splitlines()[0])
            continue
        flat = res.metrics()
        eff = effective_set(p)
        for m in metrics:
            mv = metric_value(eff, flat, m)
            if mv is not None:
                ys[m][i] = mv
        if progress is not None:
            progress(i + 1, xs.size)
    return SweepResult(x_name=x, x_unit=x_unit(x), x=xs, y=ys,
                       limits=limit_lines(metrics, reqs), errors=tuple(errors))
