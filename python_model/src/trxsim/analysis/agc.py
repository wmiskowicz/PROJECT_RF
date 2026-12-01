"""VGA gain law and AGC code law (PLAN.md §7.1, wifi_controller.va).

``wifi_controller.va`` (vga_mode 1) computes
``code = floor((−28 − p_in_dbm)/2 + 0.5)``, clamped to 0 … vga_max. That is the law below
with LNA 15 dB, DMIX 8 dB, VGA −2 dB + 2 dB/code and a 100 mVrms target. Here it is
generalised to the parameters of the set:

    G_vga_needed = 20log10(target_vpk / Vpin_pk) − G_lna − G_dmix
    code = clamp(floor((G_vga_needed − gain_min_db)/gain_step_db + 0.5), 0, code_max)

With the defaults the two laws agree except in a 0.01 dB window just below each odd
integer Pin: the target 100 mVrms is −16.99 dBV, the va constant −28 assumes −17 dBV.

The controller is designed from the **budget** gains (it cannot know a measured spread),
so the AGC law reads the budget values (not :func:`effective`). The level that results with
the effective gains is then compared with the target (BUD-03c).
"""

from __future__ import annotations

import math

from trxsim import units
from trxsim.params.schema import ParamSet, VgaParams


def vga_gain_db(vga: VgaParams, code: int) -> float:
    """VGA gain [dB]: ``gain_min_db + gain_step_db·min(code, code_max)`` (codes > max = max)."""
    c = min(max(int(code), 0), vga.code_max)
    return vga.gain_min_db + vga.gain_step_db * c


def agc_target_vpk(vga: VgaParams) -> float:
    """AGC target at the ADC as a CW peak: ``agc_target_vrms·sqrt(2)`` (0.1414 V pk)."""
    return float(units.vrms_to_vpk(vga.agc_target_vrms))


def agc_code(ps: ParamSet, pin_dbm: float) -> int:
    """AGC code for an expected RX input power (law of wifi_controller.va, generalised)."""
    vga = ps.rx.vga
    vpin = float(units.dbm_to_vpk(pin_dbm, ps.system.z0_ohm))
    g_needed = (
        float(units.db20(agc_target_vpk(vga) / vpin)) - ps.rx.lna.gain_db - ps.rx.dmix.conv_gain_db
    )
    code = math.floor((g_needed - vga.gain_min_db) / vga.gain_step_db + 0.5)
    return int(min(max(code, 0), vga.code_max))


def select_code(ps: ParamSet, pin_dbm: float, code: int | None = None) -> int:
    """VGA code used at ``pin_dbm``: ``code`` if given, else manual or AGC (``vga.code_mode``)."""
    if code is not None:
        return int(code)
    if ps.rx.vga.code_mode == "manual":
        return int(ps.rx.vga.code)
    return agc_code(ps, pin_dbm)
