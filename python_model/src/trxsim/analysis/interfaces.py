"""Interface contract checker I1…I10 (PLAN.md §12.8, F12). Warnings only.

The contracts are the interface table of ``integrator/integrator.tex`` (v0.4, lines 109–117):
the load each driver is specified into (receiver ``R ≥ R_min ∥ C ≤ C_max``, differential),
the common-mode level and the signal range. For each interface the checker compares

- **load**: the receiver's ``rin``/``cin`` in the parameter set against the contract;
- **CM**: the CM level in the set (where the set has one) against the allowed range;
- **range**: the smallest and the largest analytic level at the node against the contract
  range. RX nodes: the level plan over ``rx_pin_min … rx_pin_max`` (AGC); TX nodes: the
  nominal level; LO: the amplitude. The low end is checked with the smallest level, the
  high end with the largest;
- **rail**: the per-side swing ``CM ± Vpk/2`` must stay inside ``[0.2 V, VDD − 0.2 V]``
  (0.2 V headroom at each rail; on-chip nodes with a known CM only);
- **port** (I1, I10): ``|S11|``/``|S22|`` ≤ −10 dB; at I10 also Pout = +16 dBm and
  OP1dB ≥ +24 dBm (integrator.tex line 117).

The contract numbers are rounded (2–3 significant digits), so 1 % on the signal range and
5 mV on the rail headroom are tolerated. A check whose data is not in the parameter set is
reported as ``open``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from trxsim.analysis.budget import compute_budget
from trxsim.analysis.results import BudgetResults
from trxsim.params.schema import ParamSet, effective_set

CheckStatus = Literal["ok", "warn", "open"]
RAIL_HEADROOM_V = 0.2
RANGE_REL_TOL = 0.01
RAIL_TOL_V = 0.005
TX_POUT_TOL_DB = 0.5          # BUD-06


@dataclass(frozen=True)
class Contract:
    """One interface contract (numbers from integrator.tex v0.4)."""

    iface: str
    node: str
    driver: str
    receiver: str
    r_min_ohm: float | None
    c_max_f: float | None
    cm_v: float | None                  # nominal CM (None = set by the receiver / not on chip)
    cm_tol_v: float | None              # allowed ± deviation (None = not specified)
    vpp_min: float | None               # contract signal range [Vpp diff]
    vpp_max: float | None
    note: str = ""


CONTRACTS: tuple[Contract, ...] = (
    Contract("I1", "rx_in", "antenna", "LNA", None, None, None, None, 50e-6, 20e-3,
             "50 Ω, |S11| ≤ −10 dB; −82…−30 dBm at the pin"),
    Contract("I2", "lna_out", "LNA", "DMIX", 2.0e3, 80e-15, 0.55, None, 0.28e-3, 112e-3,
             "transformer LNA load; CM 0.55 V set by DMIX"),
    Contract("I3", "lo_rx", "LO", "DMIX", 5.0e3, 80e-15, None, None, 0.8, 1.2, "CM set by the mixer"),
    Contract("I4", "vga_in", "DMIX", "VGA", 50.0e3, 1.0e-12, 0.55, None, 0.71e-3, 283e-3,
             "after 20 pF series C per side; VGA side 0.55 V"),
    Contract("I5", "adc_in", "VGA", "ADC", 10.0e3, 1.0e-12, 0.55, 0.03, None, 1.0,
             "ADC: 10 kΩ diff ∥ 1 pF per side; 283 mVpp nominal, 1.0 Vpp full scale"),
    Contract("I6", "dac_out", "DAC", "UMIX", 10.0e3, 1.0e-12, 0.55, 0.05, None, 1.0,
             "DAC Rs = 200 Ω diff; 200 mVpp nominal, 1.0 Vpp full scale"),
    Contract("I7", "lo_tx", "LO", "UMIX", 5.0e3, 80e-15, None, None, 0.8, 1.2, "CM set by the mixer"),
    Contract("I8", "drv_in", "UMIX", "DRV", 1.0e3, 150e-15, 0.5, None, None, 0.2,
             "DRV gate ≈ 0.5 V; 0.2 Vpp diff nominal"),
    Contract("I9", "pa_in", "DRV", "PA", 100.0, 1.0e-12, 0.45, None, None, 1.0,
             "PA gate ≈ 0.45 V; 1.0 Vpp diff nominal"),
    Contract("I10", "tx_out", "PA", "antenna", None, None, None, None, None, None,
             "50 Ω, |S22| ≤ −10 dB; +16 dBm, OP1dB ≥ +24 dBm; drain at VDD_PA"),
)


@dataclass(frozen=True)
class Check:
    """One check of one interface."""

    kind: str               # load_r, load_c, cm, range_low, range_high, rail, match, dac_rs, pout, op1db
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
    min_vpk: float | None = None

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
        "I5": [("VGA output CM", eff.rx.vga.out_cm_v), ("ADC CM", eff.rx.adc.cm_v)],
        "I6": [("DAC CM", eff.tx.dac.cm_v)],
    }.get(iface, [])


def node_level_range(ps: ParamSet, res: BudgetResults) -> dict[str, tuple[float, float]]:
    """``(smallest, largest)`` analytic level per node [V pk diff].

    RX: level-plan columns with ``rx_pin_min ≤ Pin ≤ rx_pin_max``; TX: the nominal level;
    LO: ``amp_vpp_diff/2``.
    """
    out: dict[str, tuple[float, float]] = {}
    lo_pin, hi_pin = ps.system.rx_pin_min_dbm, ps.system.rx_pin_max_dbm

    def add(node: str, v: float) -> None:
        a, b = out.get(node, (v, v))
        out[node] = (min(a, v), max(b, v))

    for col in res.rx.level_plan.columns:
        if lo_pin - 1e-9 <= col.pin_dbm <= hi_pin + 1e-9:
            for n in col.nodes:
                add(n.node, n.vpk)
    for r in res.tx.rows:
        add(r.node, r.vpk)
    for n in ("lo_rx", "lo_tx"):
        add(n, ps.lo.amp_vpp_diff / 2.0)
    return out


def check_interfaces(ps: ParamSet, results: BudgetResults | None = None) -> list[InterfaceRow]:
    """Check every contract I1…I10 against the parameter set and the analytic levels."""
    eff = effective_set(ps)
    res = compute_budget(ps) if results is None else results
    levels = node_level_range(eff, res)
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
        # --- signal range -----------------------------------------------------------------
        lv = levels.get(c.node)
        vmin, vmax = lv if lv is not None else (None, None)
        if lv is not None and c.vpp_min is not None:
            ok = 2.0 * vmin >= c.vpp_min * (1 - RANGE_REL_TOL)
            checks.append(Check("range_low", "ok" if ok else "warn",
                                f"min level {_eng(2.0 * vmin, 'Vpp')} {'≥' if ok else '<'} "
                                f"contract {_eng(c.vpp_min, 'Vpp')}"))
        if lv is not None and c.vpp_max is not None:
            ok = 2.0 * vmax <= c.vpp_max * (1 + RANGE_REL_TOL)
            checks.append(Check("range_high", "ok" if ok else "warn",
                                f"max level {_eng(2.0 * vmax, 'Vpp')} {'≤' if ok else '>'} "
                                f"contract {_eng(c.vpp_max, 'Vpp')}"))
        # --- rail headroom ----------------------------------------------------------------
        if lv is not None and c.cm_v is not None:
            vdd = eff.system.vdd_v
            lo_v, hi_v = c.cm_v - vmax / 2.0, c.cm_v + vmax / 2.0
            ok = lo_v >= RAIL_HEADROOM_V - RAIL_TOL_V and hi_v <= vdd - RAIL_HEADROOM_V + RAIL_TOL_V
            checks.append(Check("rail", "ok" if ok else "warn",
                                f"per side {lo_v:.3f} … {hi_v:.3f} V "
                                f"{'inside' if ok else 'outside'} {RAIL_HEADROOM_V:.1f} … {vdd - RAIL_HEADROOM_V:.1f} V"))
        elif c.iface in ("I3", "I7"):
            checks.append(Check("rail", "open", "CM set by the mixer: rail headroom not checked"))
        # --- 50 Ω ports -------------------------------------------------------------------
        if c.iface == "I1":
            s = eff.rx.lna.s11_db
            checks.append(Check("match", "ok" if s <= -10.0 else "warn", f"|S11| {s:.1f} dB (≤ −10 dB)"))
        if c.iface == "I10":
            s = eff.tx.pa.s22_db
            checks.append(Check("match", "ok" if s <= -10.0 else "warn", f"|S22| {s:.1f} dB (≤ −10 dB)"))
            target = eff.system.tx_pout_dbm
            ok = abs(res.tx.pout_dbm - target) <= TX_POUT_TOL_DB
            checks.append(Check("pout", "ok" if ok else "warn",
                                f"Pout {res.tx.pout_dbm:.2f} dBm (contract {target:+.0f} dBm ± {TX_POUT_TOL_DB} dB)"))
            ok = res.tx.op1db_dbm >= 24.0
            checks.append(Check("op1db", "ok" if ok else "warn",
                                f"chain OP1dB {res.tx.op1db_dbm:.2f} dBm {'≥' if ok else '<'} +24 dBm"))
        rows.append(InterfaceRow(c.iface, c.node, c.driver, c.receiver, vmax, tuple(checks), vmin))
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
