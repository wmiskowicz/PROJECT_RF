"""One call for the whole analytic budget (used by the GUI, the CLI and the checker)."""

from __future__ import annotations

from trxsim.analysis.lo import lo_budget
from trxsim.analysis.results import BudgetResults
from trxsim.analysis.rx_cascade import rx_budget
from trxsim.analysis.tx_cascade import power_budget, tx_budget
from trxsim.params.schema import ParamSet


def compute_budget(ps: ParamSet, pin_dbm: float | None = None, code: int | None = None) -> BudgetResults:
    """RX, TX, LO and power budgets of a parameter set.

    ``pin_dbm`` / ``code`` select the RX operating point (see :func:`rx_budget`). The result
    also carries consistency warnings (e.g. ``system.f_lo_hz`` ≠ ``lo.f_hz``).
    """
    warnings: list[str] = []
    if ps.system.f_lo_hz != ps.lo.f_hz:
        warnings.append(
            f"system.f_lo_hz ({ps.system.f_lo_hz:g} Hz) differs from lo.f_hz "
            f"({ps.lo.f_hz:g} Hz); the engines use lo.f_hz"
        )
    lo = lo_budget(ps)
    if not lo.vtune_in_range:
        warnings.append(f"DCO vtune {lo.vtune_v:.3f} V is outside 0…1.1 V")
    return BudgetResults(
        rx=rx_budget(ps, pin_dbm, code),
        tx=tx_budget(ps),
        lo=lo,
        power=power_budget(ps),
        warnings=tuple(warnings),
    )
