"""Interface contract checker I1…I10 (PLAN.md §12.8, F12). Warnings only.

The contracts are the interface table of ``integrator/integrator.tex`` (v0.4): the load each
driver is specified into (receiver ``R ≥ R_min ∥ C ≤ C_max``, differential), the common-mode
level and the signal range. For each interface the checker compares

- **load**: the receiver's ``rin``/``cin`` in the parameter set against the contract;
- **CM**: the CM level in the set (where the set has one) against the allowed range;
- **swing**: the largest analytic level at the node (RX level plan over
  ``rx_pin_min … rx_pin_max``, TX level table, LO amplitude) against the contract range, and
  the per-side swing ``CM ± Vpk/2`` against the supply: it must stay inside
  ``[0.2 V, VDD − 0.2 V]`` (0.2 V headroom at each rail). The contract numbers are rounded,
  so 1 % on the range and 5 mV on the rails are tolerated;
- **match**: ``|S11|``/``|S22|`` of the 50 Ω ports (I1, I10).

A check whose data is not in the parameter set is reported as ``open``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from trxsim.analysis.budget import compute_budget
from trxsim.analysis.results import BudgetResults
from trxsim.params.schema import ParamSet, effective_set

CheckStatus = Literal["ok", "warn", "open"]
RAIL_HEADROOM_V = 0.2
#: The contract numbers are rounded (2-3 significant digits): 1 % on the signal range and
#: 5 mV on the rail headroom are accepted before a warning.
RANGE_REL_TOL = 0.01
RAIL_TOL_V = 0.005


@dataclass(frozen=True)
class Contract:
    """One interface contract (numbers from integrator.tex v0.4)."""

    iface: str
    node: str
    driver: str
    receiver: str
    r_min_ohm: float | None
    c_max_f: float | None
    cm_v: float | None                  # nominal CM (None = set by the receiver, unknown)
    cm_tol_v: float | None              # allowed ± deviation (None = not specified)
    vpp_min: float | None               # contract signal range [Vpp diff]
    vpp_max: float | None
    note: str = ""


CONTRACTS: tuple[Contract, ...] = (
    Contract("I1", "rx_in", "antenna", "LNA", None, None, 0.45, None, 50e-6, 20e-3,
             "50 Ω, |S11| ≤ −10 dB; LNA gate ≈ 0.45 V internal"),
    Contract("I2", "lna_out", "LNA", "DMIX", 2.0e3, 80e-15, 0.55, None, 0.28e-3, 112e-3,
             "transformer LNA load; CM set by DMIX"),
    Contract("I3", "lo_rx", "LO", "DMIX", 5.0e3, 80e-15, None, None, 0.8, 1.2, "CM set by the mixer"),
    Contract("I4", "vga_in", "DMIX", "VGA", 50.0e3, 1.0e-12, 0.55, None, 0.71e-3, 283e-3,
             "after 20 pF series C per side; DMIX side ≈ 0.7 V"),
    Contract("I5", "adc_in", "VGA", "ADC", 10.0e3, 1.0e-12, 0.55, 0.03, None, 1.0,
             "ADC: 10 kΩ diff ∥ 1 pF per side; 283 mVpp nominal, 1.0 Vpp full scale"),
    Contract("I6", "dac_out", "DAC", "UMIX", 10.0e3, 1.0e-12, 0.55, 0.05, None, 1.0,
             "DAC Rs = 200 Ω diff; 200 mVpp nominal, 1.0 Vpp full scale"),
    Contract("I7", "lo_tx", "LO", "UMIX", 5.0e3, 80e-15, None, None, 0.8, 1.2, "CM set by the mixer"),
    Contract("I8", "drv_in", "UMIX", "DRV", 1.0e3, 150e-15, 0.5, None, None, 0.2 * 1.122,
             "DRV gate ≈ 0.5 V; 0.2 Vpp nominal (+1 dB allowed)"),
    Contract("I9", "pa_in", "DRV", "PA", 100.0, 1.0e-12, 0.45, None, None, 1.0 * 1.122,
             "PA gate ≈ 0.45 V; 1.0 Vpp nominal (+1 dB allowed)"),
    Contract("I10", "tx_out", "PA", "antenna", None, None, None, None, None, None,
             "50 Ω, |S22| ≤ −10 dB; drain at VDD_PA (swing above VDD by the inductor)"),
)


@dataclass(frozen=True)
class Check:
    """One check of one interface."""

    kind: str               # load_r, load_c, cm, swing_range, swing_rail, match, dac_rs
    status: CheckStatus
    message: str


@dataclass(frozen=True)
class InterfaceRow:
    """All checks of one interface. ``status`` is the worst one (warn > open > ok)."""

    iface: str
    node: str
    driver: str
    receiver: str
    max_vpk: float | None
    checks: tuple[Check, ...]

    @property
    def status(self) -> CheckStatus:
        """Worst status of the checks."""
        s = {c.status for c in self.checks}
        return "warn" if "warn" in s else ("open" if "open" in s else "ok")


def _receiver_rc(eff: ParamSet, iface: str) -> tuple[float | None, float | None]:
    """Receiver input R and C (differential) from the parameter set, or None."""
    rx, tx = eff.rx, eff.tx
    return {
        "I2": (rx.dmix.rin_ohm, rx.dmix.cin_f),
        "I3": (rx.dmix.lo_rin_ohm, rx.dmix.lo_cin_f),
        "I4": (rx.vga.rin_ohm, rx.vga.cin_f),
        "I5": (2.0 * rx.adc.r_per_side_ohm, rx.adc.c_per_side_f),
        "I6": (tx.umix.rin_ohm, tx.umix.cin_f),
        "I8": (tx.drv.rin_ohm, tx.drv.cin_f),
    }.get(iface, (None, None))


def _cm_in_set(eff: ParamSet, iface: str) -> list[tuple[str, float]]:
    """CM levels that the set specifies at an interface (label, value)."""
    return {
        "I4": [("VGA input CM (contract)", 0.55)],
        "I5": [("VGA output CM", eff.rx.vga.out_cm_v), ("ADC CM", eff.rx.adc.cm_v)],
        "I6": [("DAC CM", eff.tx.dac.cm_v)],
    }.get(iface, [])


def _node_max_vpk(ps: ParamSet, res: BudgetResults) -> dict[str, float]:
    """Largest analytic level per node: RX over the Pin range, TX nominal, LO amplitude."""
    out: dict[str, float] = {}
    lo_pin, hi_pin = ps.system.rx_pin_min_dbm, ps.system.rx_pin_max_dbm
    for col in res.rx.level_plan.columns:
        if lo_pin - 1e-9 <= col.pin_dbm <= hi_pin + 1e-9:
            for n in col.nodes:
                out[n.node] = max(out.get(n.node, 0.0), n.vpk)
    for r in res.tx.rows:
        out[r.node] = max(out.get(r.node, 0.0), r.vpk)
    out["lo_rx"] = out["lo_tx"] = ps.lo.amp_vpp_diff / 2.0
    return out


def _vdd(ps: ParamSet, iface: str) -> float:
    return ps.system.vdd_pa_v if iface == "I10" else ps.system.vdd_v


def check_interfaces(ps: ParamSet, results: BudgetResults | None = None) -> list[InterfaceRow]:
    """Check every contract I1…I10 against the parameter set and the analytic levels."""
    eff = effective_set(ps)
    res = compute_budget(ps) if results is None else results
    levels = _node_max_vpk(eff, res)
    rows: list[InterfaceRow] = []
    for c in CONTRACTS:
        checks: list[Check] = []
        # --- load -------------------------------------------------------------------------
        r, cap = _receiver_rc(eff, c.iface)
        if c.r_min_ohm is not None:
            if r is None:
                checks.append(Check("load_r", "open", f"{c.receiver} input R not in the set "
                                                     f"(contract ≥ {_eng(c.r_min_ohm, 'Ω')})"))
            else:
                ok = r >= c.r_min_ohm
                checks.append(Check("load_r", "ok" if ok else "warn",
                                    f"{c.receiver} R_in {_eng(r, 'Ω')} {'≥' if ok else '<'} {_eng(c.r_min_ohm, 'Ω')}"))
        if c.c_max_f is not None:
            if cap is None:
                checks.append(Check("load_c", "open", f"{c.receiver} input C not in the set "
                                                     f"(contract ≤ {_eng(c.c_max_f, 'F')})"))
            else:
                ok = cap <= c.c_max_f * (1 + 1e-9)
                checks.append(Check("load_c", "ok" if ok else "warn",
                                    f"{c.receiver} C_in {_eng(cap, 'F')} {'≤' if ok else '>'} {_eng(c.c_max_f, 'F')}"))
        if c.iface == "I6":
            ok = abs(eff.tx.dac.rs_diff_ohm - 200.0) < 1e-6
            checks.append(Check("dac_rs", "ok" if ok else "warn",
                                f"DAC Rs {_eng(eff.tx.dac.rs_diff_ohm, 'Ω')} (contract 200 Ω diff)"))
        # --- CM ---------------------------------------------------------------------------
        if c.cm_tol_v is not None and c.cm_v is not None:
            for label, v in _cm_in_set(eff, c.iface):
                ok = abs(v - c.cm_v) <= c.cm_tol_v + 1e-12
                checks.append(Check("cm", "ok" if ok else "warn",
                                    f"{label} {v:.3f} V {'within' if ok else 'outside'} "
                                    f"{c.cm_v:.2f} ± {c.cm_tol_v * 1e3:.0f} mV"))
            if c.iface == "I6":
                ok = eff.tx.dac.cm_tol_v <= c.cm_tol_v + 1e-12
                checks.append(Check("cm", "ok" if ok else "warn",
                                    f"DAC CM tolerance ±{eff.tx.dac.cm_tol_v * 1e3:.0f} mV "
                                    f"(contract ±{c.cm_tol_v * 1e3:.0f} mV)"))
        # --- swing ------------------------------------------------------------------------
        vpk = levels.get(c.node)
        if vpk is not None and c.vpp_max is not None:
            vpp = 2.0 * vpk
            lo_ok = c.vpp_min is None or vpp >= c.vpp_min * (1 - RANGE_REL_TOL)
            hi_ok = vpp <= c.vpp_max * (1 + RANGE_REL_TOL)
            rng = (f"{_eng(c.vpp_min, 'Vpp')} … " if c.vpp_min is not None else "≤ ") + _eng(c.vpp_max, "Vpp")
            checks.append(Check("swing_range", "ok" if (lo_ok and hi_ok) else "warn",
                                f"max level {_eng(vpp, 'Vpp')} vs. contract {rng}"))
        if vpk is not None and c.cm_v is not None and c.iface != "I10":
            vdd = _vdd(eff, c.iface)
            lo_v, hi_v = c.cm_v - vpk / 2.0, c.cm_v + vpk / 2.0
            ok = lo_v >= RAIL_HEADROOM_V - RAIL_TOL_V and hi_v <= vdd - RAIL_HEADROOM_V + RAIL_TOL_V
            checks.append(Check("swing_rail", "ok" if ok else "warn",
                                f"per side {lo_v:.3f} … {hi_v:.3f} V "
                                f"{'inside' if ok else 'outside'} {RAIL_HEADROOM_V:.1f} … {vdd - RAIL_HEADROOM_V:.1f} V"))
        elif c.cm_v is None and c.iface in ("I3", "I7"):
            checks.append(Check("swing_rail", "open", "CM set by the mixer: rail headroom not checked"))
        # --- match ------------------------------------------------------------------------
        if c.iface == "I1":
            s = eff.rx.lna.s11_db
            checks.append(Check("match", "ok" if s <= -10.0 else "warn", f"|S11| {s:.1f} dB (≤ −10 dB)"))
        if c.iface == "I10":
            s = eff.tx.pa.s22_db
            checks.append(Check("match", "ok" if s <= -10.0 else "warn", f"|S22| {s:.1f} dB (≤ −10 dB)"))
        rows.append(InterfaceRow(c.iface, c.node, c.driver, c.receiver, vpk, tuple(checks)))
    return rows


def _eng(v: float, unit: str) -> str:
    """Engineering format: 2000 → '2 kΩ', 8e-14 → '80 fF'."""
    if v == 0:
        return f"0 {unit}"
    for exp, pre in ((12, "T"), (9, "G"), (6, "M"), (3, "k"), (0, ""), (-3, "m"), (-6, "µ"),
                     (-9, "n"), (-12, "p"), (-15, "f")):
        if abs(v) >= 10.0 ** exp * (1 - 1e-9):
            return f"{v / 10.0 ** exp:.3g} {pre}{unit}"
    return f"{v:.3g} {unit}"
