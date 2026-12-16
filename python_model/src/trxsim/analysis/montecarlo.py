"""Tolerance Monte Carlo and yield (PLAN.md §7.5, F10).

Every field ``x`` that has a tolerance field (metadata ``tol_of="x"``) is drawn uniformly
in ``x ± tol`` (or Gaussian with σ = tol/3). Only the ``tol_of`` metadata is used to find
the pairs.

The draws are written into the blocks' ``measured`` dicts (``source="measured"``), not into
the budget fields: a fabricated chip deviates from the budget, while the AGC law (like
wifi_controller.va) still uses the budget gains. Existing measured values are kept as the
nominal of the draw.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Literal

import numpy as np

from trxsim.analysis.budget import compute_budget
from trxsim.analysis.requirements import Requirement, evaluate, load_requirements
from trxsim.params import paths
from trxsim.params.schema import ParamSet


@dataclass(frozen=True)
class TolPair:
    """A varied parameter and its tolerance."""

    path: str
    nominal: float
    tol: float


@dataclass
class MonteCarloResult:
    """Metric samples (one array per metric key) and the yield per requirement [0…1]."""

    n: int
    seed: int
    distribution: str
    varied: tuple[TolPair, ...]
    samples: dict[str, np.ndarray] = field(default_factory=dict)
    yield_by_req: dict[str, float] = field(default_factory=dict)
    yield_all: float = 0.0


def tolerance_pairs(ps: ParamSet) -> list[TolPair]:
    """All ``(field, tolerance)`` pairs of a set, from the ``tol_of`` metadata."""
    out = []
    for p in paths.numeric_paths(ps):
        if p.tol_of:
            base = p.path.rsplit(".", 1)[0] + "." + p.tol_of
            meas = paths.get(ps, p.path.rsplit(".", 1)[0] + ".measured." + p.tol_of)
            src = paths.get(ps, p.path.rsplit(".", 1)[0] + ".source")
            nominal = meas if (meas is not None and src == "measured") else paths.get(ps, base)
            out.append(TolPair(base, float(nominal), p.value))
    return out


def run(
    ps: ParamSet,
    n: int = 2000,
    distribution: Literal["uniform", "gauss"] = "uniform",
    seed: int = 1,
    reqs: list[Requirement] | None = None,
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> MonteCarloResult:
    """N analytic budgets with the toleranced parameters drawn at random (seeded).

    Returns the distribution of every scalar metric and the yield per requirement
    (fraction of runs with status ``met``) and for all requirements together.
    ``progress(done, n)`` is called every 50 runs; ``cancel()`` stops early (the result
    then holds the runs done so far, ``n`` = their number).
    """
    rng = np.random.default_rng(seed)
    pairs = tolerance_pairs(ps)
    reqs = load_requirements() if reqs is None else reqs
    tol = np.array([p.tol for p in pairs])
    nom = np.array([p.nominal for p in pairs])
    if distribution == "uniform":
        draws = nom + rng.uniform(-1.0, 1.0, size=(n, len(pairs))) * tol
    else:
        draws = nom + rng.normal(0.0, 1.0, size=(n, len(pairs))) * tol / 3.0

    data: dict[str, list[float]] = {}
    met = {r.id: 0 for r in reqs}
    all_met = 0
    done = 0
    for k in range(n):  # loop over Monte Carlo runs (allowed, PLAN.md §0 rule 5)
        psk = ps.model_copy(deep=True)
        for j, p in enumerate(pairs):
            blk = paths.get(psk, p.path.rsplit(".", 1)[0])
            keep = blk.measured if blk.source == "measured" else {}  # ignore stale entries
            blk.measured = {**keep, p.path.rsplit(".", 1)[1]: float(draws[k, j])}
            blk.source = "measured"
        res = compute_budget(psk)
        for key, v in res.metrics().items():
            data.setdefault(key, []).append(v)
        ok = True
        for rr in evaluate(psk, res, reqs):
            if rr.status == "met":
                met[rr.id] += 1
            else:
                ok = False
        all_met += ok
        done = k + 1
        if progress is not None and (done % 50 == 0 or done == n):
            progress(done, n)
        if cancel is not None and cancel():
            break
    return MonteCarloResult(
        n=done, seed=seed, distribution=distribution, varied=tuple(pairs),
        samples={k: np.asarray(v) for k, v in data.items()},
        yield_by_req={k: v / max(done, 1) for k, v in met.items()},
        yield_all=all_met / max(done, 1),
    )
