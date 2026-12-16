"""LO: DCO code/vtune (wifi_controller.va) and phase noise → rms phase error / EVM."""

from __future__ import annotations

import math

from trxsim import units
from trxsim.analysis.results import LoBudget
from trxsim.params.schema import LoParams, ParamSet

VTUNE_MIN_V = 0.0
VTUNE_MAX_V = 1.1


def dco_settings(lo: LoParams, f_lo_hz: float | None = None) -> tuple[int, float, float]:
    """DCO coarse code, fine-tune voltage and resulting LO frequency.

    Same equations as ``wifi_controller.va`` (osc_mode 1)::

        x     = (f_max − div·f_lo) / f_step
        code  = clamp(floor(x + 0.5), 0, 255)
        vtune = vtune0 + (div·f_lo − f_max + f_step·code) / kvco
        f_res = (f_max − f_step·code + kvco·(vtune − vtune0)) / div

    Returns ``(code, vtune_v, f_res_hz)``. The caller checks vtune against 0 … 1.1 V.
    """
    f = lo.f_hz if f_lo_hz is None else f_lo_hz
    x = (lo.dco_f_max_hz - lo.dco_div * f) / lo.dco_f_step_hz
    code = int(min(max(math.floor(x + 0.5), 0), 255))
    vtune = lo.dco_vtune0_v + (lo.dco_div * f - lo.dco_f_max_hz + lo.dco_f_step_hz * code) / lo.dco_kvco_hz_per_v
    f_res = (lo.dco_f_max_hz - lo.dco_f_step_hz * code + lo.dco_kvco_hz_per_v * (vtune - lo.dco_vtune0_v)) / lo.dco_div
    return code, vtune, f_res


def rms_phase_error(
    pn_dbc_hz_at_1mhz: float,
    pn_floor_dbc_hz: float,
    f1_hz: float = 10e3,
    f2_hz: float = 10e6,
) -> float:
    """Integrated rms phase error [rad] of a 1/f² phase-noise mask with a floor.

    ``L(f) = max(L(1 MHz) + 20log10(1 MHz/f), L_floor)`` (SSB, dBc/Hz).
    ``φ_rms² = 2·∫_{f1}^{f2} L(f) df`` (both sidebands), in closed form: with
    ``c = 10^(L1M/10)·(1 MHz)²`` and the corner ``f_c = sqrt(c / floor)``,
    ``∫ = c·(1/f1 − 1/f_x) + floor·(f2 − f_x)`` where ``f_x = clamp(f_c, f1, f2)``.
    """
    c = 10.0 ** (pn_dbc_hz_at_1mhz / 10.0) * 1e12
    floor = 10.0 ** (pn_floor_dbc_hz / 10.0)
    fx = min(max(math.sqrt(c / floor), f1_hz), f2_hz)
    integral = c * (1.0 / f1_hz - 1.0 / fx) + floor * (f2_hz - fx)
    return math.sqrt(2.0 * integral)


def lo_budget(ps: ParamSet) -> LoBudget:
    """DCO settings at ``lo.f_hz`` and at the LO-12 band edges, and the phase-noise EVM limit
    ``EVM ≈ φ_rms``. vtune is monotonic in f between codes, so the band edges bound the range."""
    from trxsim.params.schema import effective

    lo = effective(ps.lo)
    code, vtune, f_res = dco_settings(lo)
    vt_min = dco_settings(lo, lo.tune_min_hz)[1]
    vt_max = dco_settings(lo, lo.tune_max_hz)[1]
    if lo.enabled and not lo.ideal:
        phi = rms_phase_error(lo.pn_dbc_hz_at_1mhz, lo.pn_floor_dbc_hz)
    else:
        phi = 0.0
    return LoBudget(
        f_target_hz=lo.f_hz,
        dco_code=code,
        vtune_v=vtune,
        f_res_hz=f_res,
        vtune_in_range=VTUNE_MIN_V <= vtune <= VTUNE_MAX_V,
        f_in_tune_range=lo.tune_min_hz <= lo.f_hz <= lo.tune_max_hz,
        vtune_at_tune_min_v=vt_min,
        vtune_at_tune_max_v=vt_max,
        tune_range_ok=all(VTUNE_MIN_V <= v <= VTUNE_MAX_V for v in (vt_min, vt_max)),
        phase_rms_rad=phi,
        phase_rms_deg=math.degrees(phi),
        evm_limit_pct=100.0 * phi,
        evm_limit_db=float(units.db20(phi)) if phi > 0 else -math.inf,
    )
