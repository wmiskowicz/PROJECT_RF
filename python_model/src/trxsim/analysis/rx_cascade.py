"""RX cascade: gain, noise (three NF conventions), linearity, level plan (PLAN.md §7.1-7.3).

All public functions take the raw :class:`ParamSet` and apply :func:`effective_set`
themselves. Block switches: a disabled block is a wire (gain 0 dB, no noise, no
nonlinearity); an ideal block keeps its gain but has no noise and no nonlinearity.

Conventions (PLAN.md §2.1): differential peak voltages, the RX input is the pin voltage of
the matched 50 Ω port, the source noise at the pin is ``S_src = k·T·R_s``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from trxsim import units
from trxsim.analysis import filters
from trxsim.analysis.agc import agc_code, agc_target_vpk, select_code, vga_gain_db
from trxsim.analysis.results import (
    IpContribution,
    LevelPlan,
    LevelPlanColumn,
    LinearityBreakdown,
    NodeLevel,
    NoiseBreakdown,
    NoiseContribution,
    RxBudget,
)
from trxsim.params.schema import BlockBase, ParamSet, effective_set

INF = math.inf
#: Occupied-band edge used for the LPF in-band loss (integrator.tex: 0.9 dB at 9.4 MHz).
BAND_EDGE_HZ = 9.4e6


def _active(b: BlockBase) -> bool:
    """True when the block has noise and nonlinearity (enabled and not ideal)."""
    return b.enabled and not b.ideal


@dataclass(frozen=True)
class _Stages:
    """Per-block numbers of the RX chain at one VGA code (SI units, V/V gains)."""

    code: int
    g_lna: float
    g_dmix: float
    g_vga_db: float
    g_vga: float
    s_src: float          # V²/Hz at the pin
    v2_lna: float         # own input-referred densities [V²/Hz]
    v2_dmix: float
    v2_vga: float
    v2_adc: float
    iip3_lna: float       # at the block input [V pk]
    iip3_dmix: float
    iip3_vga_in: float
    ip1_lna: float
    ip1_dmix: float
    ip1_vga_in: float
    adc_fs_vpk: float
    iip2_pin_dbm: float


def vga_vn_nv_rthz(ps: ParamSet, code: int) -> float:
    """VGA input noise at a code: ``vn`` in dB interpolated linearly over the gain in dB.

    Between (gain_min, vn_min_gain) and (gain_max = gain_min + step·code_max, vn_max_gain).
    """
    vga = ps.rx.vga
    g = vga_gain_db(vga, code)
    g_max = vga_gain_db(vga, vga.code_max)
    lo_db = float(units.db20(vga.vn_min_gain_nv_rthz))
    hi_db = float(units.db20(vga.vn_max_gain_nv_rthz))
    t = 1.0 if g_max == vga.gain_min_db else (g - vga.gain_min_db) / (g_max - vga.gain_min_db)
    return float(units.from_db20(lo_db + t * (hi_db - lo_db)))


def dmix_iip2_eff_dbm(eff: ParamSet, g_lna: float) -> float:
    """Effective DMIX IIP2 at the RX input, including the LO-leak IM2 [dBm].

    The LO leak ``L·cos(ω_LO·t + φ)`` enters the DMIX before its cubic (PLAN.md §8.3).
    The cross term ``3·a3·L·x²`` with ``a3 = −(4/3)·a1/A₃²`` is down-converted to an IM2
    term ``−4·G_c·L·cos φ / A₃² · x²``, which adds to the mismatch IM2 ``G_c / A₂ · x²``
    (``A₂ = Vpk(iip2_dbm_at_rx_input)·G_lna``; both referred to the DMIX input). So
    ``IIP2_eff = IIP2 + 20·log10(k_mm / |k_mm − k_leak·cos φ|)``. Owner decision
    2026-12-01: BUD-04 is checked against this effective value.
    """
    dmix = eff.rx.dmix
    iip2 = dmix.iip2_dbm_at_rx_input
    if not math.isfinite(iip2) or dmix.lo_leak_vpk == 0.0 or not math.isfinite(dmix.iip3_vpk):
        return iip2
    a2 = float(units.dbm_to_vpk(iip2, eff.system.z0_ohm)) * g_lna      # at the DMIX input
    k_mm = 1.0 / a2                                                     # per G_c
    k_leak = 4.0 * dmix.lo_leak_vpk / dmix.iip3_vpk ** 2
    k_eff = abs(k_mm - k_leak * math.cos(math.radians(dmix.lo_leak_phase_deg)))
    if k_eff == 0.0:
        return INF
    return float(iip2 + units.db20(k_mm / k_eff))


def _stages(eff: ParamSet, code: int) -> _Stages:
    """Collect gains, noise densities and intercepts of an already-effective set."""
    lna, dmix, vga, adc = eff.rx.lna, eff.rx.dmix, eff.rx.vga, eff.rx.adc
    z0 = eff.system.z0_ohm
    s_src = units.source_noise_v2_hz(eff.system.temperature_k, z0)

    g_lna = float(units.from_db20(lna.gain_db)) if lna.enabled else 1.0
    g_dmix = float(units.from_db20(dmix.conv_gain_db)) if dmix.enabled else 1.0
    g_vga_db = vga_gain_db(vga, code) if vga.enabled else 0.0
    g_vga = float(units.from_db20(g_vga_db))

    v2_lna = units.lna_vn2_from_nf(lna.nf_db, eff.system.temperature_k, z0) if _active(lna) else 0.0
    v2_dmix = float(units.nv_to_v(dmix.vn_nv_rthz)) ** 2 if _active(dmix) else 0.0
    v2_vga = float(units.nv_to_v(vga_vn_nv_rthz(eff, code))) ** 2 if _active(vga) else 0.0
    v2_adc = float(units.nv_to_v(adc.vn_nv_rthz)) ** 2 if _active(adc) else 0.0

    p1 = float(units.from_db20(-units.IP3_TO_P1DB_DB))
    iip3_lna = float(units.dbm_to_vpk(lna.iip3_dbm, z0)) if _active(lna) else INF
    ip1_lna = float(units.dbm_to_vpk(lna.ip1db_dbm, z0)) if _active(lna) else INF
    iip3_dmix = dmix.iip3_vpk if _active(dmix) else INF
    ip1_dmix = dmix.iip3_vpk * p1 if _active(dmix) else INF
    iip3_vga = vga.oip3_vpk / g_vga if _active(vga) else INF
    ip1_vga = vga.op1db_vpk * float(units.from_db20(1.0)) / g_vga if _active(vga) else INF
    adc_fs = adc.fs_vpp_diff / 2.0 if _active(adc) else INF
    iip2 = dmix_iip2_eff_dbm(eff, g_lna) if _active(dmix) else INF

    return _Stages(
        code=int(code), g_lna=g_lna, g_dmix=g_dmix, g_vga_db=g_vga_db, g_vga=g_vga,
        s_src=s_src, v2_lna=v2_lna, v2_dmix=v2_dmix, v2_vga=v2_vga, v2_adc=v2_adc,
        iip3_lna=iip3_lna, iip3_dmix=iip3_dmix, iip3_vga_in=iip3_vga,
        ip1_lna=ip1_lna, ip1_dmix=ip1_dmix, ip1_vga_in=ip1_vga,
        adc_fs_vpk=adc_fs, iip2_pin_dbm=iip2,
    )


def rx_gain_db(ps: ParamSet, code: int) -> float:
    """Voltage gain pin → ADC input at a VGA code [dB] (LPF passband 0 dB)."""
    st = _stages(effective_set(ps), code)
    return float(units.db20(st.g_lna * st.g_dmix * st.g_vga))


# =========================================================================================
# Noise
# =========================================================================================

def _noise(eff: ParamSet, code: int) -> NoiseBreakdown:
    st = _stages(eff, code)
    s = st.s_src
    g_before = {"lna": 1.0, "dmix": st.g_lna, "vga": st.g_lna * st.g_dmix,
                "adc": st.g_lna * st.g_dmix * st.g_vga}
    own = {"lna": st.v2_lna, "dmix": st.v2_dmix, "vga": st.v2_vga, "adc": st.v2_adc}
    c = {k: own[k] / g_before[k] ** 2 for k in own}            # pin-referred [V²/Hz]

    num_project = s + sum(c.values())
    folded_terms = {"source": 2 * s, "lna": 2 * c["lna"], "dmix": c["dmix"],
                    "vga": c["vga"], "adc": c["adc"]}
    num_folded = sum(folded_terms.values())
    f_project = num_project / s
    f_folded = num_folded / s
    f_dsb = f_folded / 2.0

    rows = [NoiseContribution(
        block="source", gain_before_db=0.0, own_vn_nv_rthz=float(units.v_to_nv(math.sqrt(s))),
        pin_vn_nv_rthz=float(units.v_to_nv(math.sqrt(s))),
        share_project_pct=100.0 * s / num_project,
        share_folded_pct=100.0 * folded_terms["source"] / num_folded,
    )]
    for k in ("lna", "dmix", "vga", "adc"):
        rows.append(NoiseContribution(
            block=k, gain_before_db=float(units.db20(g_before[k])),
            own_vn_nv_rthz=float(units.v_to_nv(math.sqrt(own[k]))),
            pin_vn_nv_rthz=float(units.v_to_nv(math.sqrt(c[k]))),
            share_project_pct=100.0 * c[k] / num_project,
            share_folded_pct=100.0 * folded_terms[k] / num_folded,
        ))

    nf = {"project": float(units.f_to_nf_db(f_project)),
          "ssb_folded": float(units.f_to_nf_db(f_folded)),
          "dsb": float(units.f_to_nf_db(f_dsb))}
    conv = eff.system.noise_convention
    bw = eff.system.channel_bw_hz
    floor = units.kt_dbm_per_hz(eff.system.temperature_k) + float(units.db10(bw)) + nf[conv]
    return NoiseBreakdown(
        code=st.code, vga_gain_db=st.g_vga_db,
        rx_gain_db=float(units.db20(st.g_lna * st.g_dmix * st.g_vga)),
        contributions=tuple(rows), s_src_v2_hz=s,
        nf_project_db=nf["project"], nf_ssb_folded_db=nf["ssb_folded"], nf_dsb_db=nf["dsb"],
        convention=conv, nf_selected_db=nf[conv], noise_bw_hz=bw, noise_floor_dbm=floor,
        sensitivity_dbm=floor + eff.system.required_snr_db,
    )


def rx_noise(ps: ParamSet, code: int) -> NoiseBreakdown:
    """RX noise at a VGA code, referred to the pin, in the three conventions (PLAN.md §7.2).

    Pin-referred contribution of a block: ``c_i = v_i² / G_before_i²``.

    - ``project``: ``F = (S_src + Σ c_i) / S_src`` (the LaTeX "NF_SSB", 7.3 dB).
    - ``ssb_folded``: ``F = (2·S_src + 2·c_lna + c_dmix + c_vga + c_adc) / S_src``
      (one real mixer, no image filter: RF noise of both sidebands folds to BB).
    - ``dsb``: ``F_ssb_folded / 2``.

    Noise floor ``N_in = 10log10(kT/1 mW) + 10log10(channel_bw) + NF_selected``.
    """
    return _noise(effective_set(ps), code)


# =========================================================================================
# Linearity
# =========================================================================================

def ip_cascade(blocks: Iterable[tuple[str, float, float]], z0: float) -> tuple[float, tuple[IpContribution, ...]]:
    """Coherent cascade ``1/A² = Σ 1/A_i²`` of ``(name, local_vpk, referred_vpk)`` entries.

    Returns the cascade in dBm (``referred`` port, 50 Ω) and the contributions with shares.
    """
    items = list(blocks)
    inv = [0.0 if not math.isfinite(r) else 1.0 / (r * r) for _, _, r in items]
    tot = sum(inv)
    a_tot = INF if tot == 0 else 1.0 / math.sqrt(tot)
    contribs = tuple(
        IpContribution(
            block=name, local_vpk=loc, referred_vpk=ref,
            referred_dbm=float(units.vpk_to_dbm(ref, z0)) if math.isfinite(ref) else INF,
            share_pct=0.0 if tot == 0 else 100.0 * i / tot,
        )
        for (name, loc, ref), i in zip(items, inv)
    )
    return (float(units.vpk_to_dbm(a_tot, z0)) if math.isfinite(a_tot) else INF), contribs


def _linearity(eff: ParamSet, code: int) -> LinearityBreakdown:
    st = _stages(eff, code)
    z0 = eff.system.z0_ohm
    g1, g12 = st.g_lna, st.g_lna * st.g_dmix
    iip3_dbm, iip3_c = ip_cascade([
        ("lna", st.iip3_lna, st.iip3_lna),
        ("dmix", st.iip3_dmix, st.iip3_dmix / g1),
        ("vga", st.iip3_vga_in, st.iip3_vga_in / g12),
    ], z0)
    ip1_dbm, ip1_c = ip_cascade([
        ("lna", st.ip1_lna, st.ip1_lna),
        ("dmix", st.ip1_dmix, st.ip1_dmix / g1),
        ("vga", st.ip1_vga_in, st.ip1_vga_in / g12),
    ], z0)
    g_tot = g12 * st.g_vga
    clip = st.adc_fs_vpk / g_tot
    return LinearityBreakdown(
        code=st.code, vga_gain_db=st.g_vga_db,
        iip3_dbm=iip3_dbm, iip3_contributions=iip3_c,
        ip1db_dbm=ip1_dbm, ip1db_contributions=ip1_c,
        adc_clip_pin_dbm=float(units.vpk_to_dbm(clip, z0)) if math.isfinite(clip) else INF,
        iip2_dbm=st.iip2_pin_dbm,
    )


def rx_linearity(ps: ParamSet, code: int) -> LinearityBreakdown:
    """RX IIP3, IP1dB and IIP2 referred to the pin at a VGA code (PLAN.md §7.3).

    Block points referred to the pin: LNA ``Vpk(iip3_dbm)``; DMIX ``iip3_vpk / G_lna``;
    VGA ``(oip3_vpk / G_vga) / (G_lna·G_dmix)``. IP1dB: LNA ``ip1db_dbm``, DMIX
    ``iip3_vpk·10^(−9.64/20)``, VGA ``op1db_vpk·10^(1/20) / G_vga``. Cascade
    ``1/A² = Σ 1/A_i²``. The ADC clipping level ``(fs_vpp/2) / G_total`` is reported
    separately. IIP2: the DMIX value given at the RX input, combined with the LO-leak IM2
    term (see :func:`dmix_iip2_eff_dbm`).
    """
    return _linearity(effective_set(ps), code)


# =========================================================================================
# Level plan
# =========================================================================================

def _column(eff: ParamSet, raw: ParamSet, pin_dbm: float, code: int | None,
            include_lpf_at_tone: bool, tone_offset_hz: float) -> LevelPlanColumn:
    c = select_code(raw, pin_dbm, code)
    st = _stages(eff, c)
    z0 = eff.system.z0_ohm
    lpf = float(units.from_db20(filters.lpf_mag_db(eff.rx.lpf, [tone_offset_hz])[0])) if include_lpf_at_tone else 1.0
    v_in = float(units.dbm_to_vpk(pin_dbm, z0))
    v_lna = v_in * st.g_lna
    v_dmix = v_lna * st.g_dmix
    v_vga_in = v_dmix
    v_vga_out = v_vga_in * st.g_vga
    v_adc = v_vga_out * lpf
    vga = eff.rx.vga
    vga_op1 = vga.op1db_vpk if _active(vga) else INF

    def row(node: str, v: float, limit: float, ref: str) -> NodeLevel:
        hr = INF if not math.isfinite(limit) else float(units.db20(limit / v))
        return NodeLevel(node=node, vpk=v, vpp=2.0 * v, headroom_db=hr, headroom_ref=ref)

    nodes = (
        row("rx_in", v_in, st.ip1_lna, "LNA IP1dB"),
        row("lna_out", v_lna, st.ip1_dmix, "DMIX IP1dB"),
        row("dmix_out", v_dmix, st.ip1_vga_in, "VGA IP1dB"),
        row("vga_in", v_vga_in, st.ip1_vga_in, "VGA IP1dB"),
        row("vga_out", v_vga_out, vga_op1, "VGA OP1dB"),
        row("adc_in", v_adc, st.adc_fs_vpk, "ADC FS"),
    )
    return LevelPlanColumn(pin_dbm=pin_dbm, code=c, vga_gain_db=st.g_vga_db, nodes=nodes)


def rx_level_plan(
    ps: ParamSet,
    pin_dbm_list: Iterable[float],
    code: int | None = None,
    include_lpf_at_tone: bool = False,
    tone_offset_hz: float = 1.0e6,
) -> LevelPlan:
    """Wanted-tone amplitude at ``rx_in, lna_out, dmix_out, vga_in, vga_out, adc_in``.

    The VGA code is ``code`` if given, else the manual/AGC code at each Pin. The LPF passband
    gain is 0 dB; its attenuation at ``tone_offset_hz`` is applied only when
    ``include_lpf_at_tone`` (default False, as the LaTeX tables). Headroom =
    ``20log10(limit / V)`` to the next block's IP1dB, the VGA OP1dB or the ADC full scale.
    """
    eff = effective_set(ps)
    cols = tuple(_column(eff, ps, float(p), code, include_lpf_at_tone, tone_offset_hz)
                 for p in pin_dbm_list)
    return LevelPlan(columns=cols, include_lpf_at_tone=include_lpf_at_tone, tone_offset_hz=tone_offset_hz)


# =========================================================================================
# Complete RX budget
# =========================================================================================

def agc_error_db(ps: ParamSet, pin_dbm: float) -> float:
    """``|20log10(V_adc / target)|`` with the AGC code at ``pin_dbm`` and the effective gains."""
    eff = effective_set(ps)
    st = _stages(eff, agc_code(ps, pin_dbm))
    v_adc = float(units.dbm_to_vpk(pin_dbm, eff.system.z0_ohm)) * st.g_lna * st.g_dmix * st.g_vga
    return abs(float(units.db20(v_adc / agc_target_vpk(eff.rx.vga))))


def rx_budget(ps: ParamSet, pin_dbm: float | None = None, code: int | None = None) -> RxBudget:
    """Complete RX budget.

    ``pin_dbm`` (default ``system.rx_pin_min_dbm``) and ``code`` (default: manual/AGC code
    at that Pin) select the operating point of ``noise``, ``linearity`` and ``snr_db``.
    The requirement metrics use max gain (``code_max``, noise) and min gain (code 0,
    linearity). The level plan has the columns −82 / −30 / −22 dBm (from the system
    numbers; the −22 dBm column keeps the code of −30 dBm, as integrator.tex) and the user Pin.
    """
    eff = effective_set(ps)
    sysp = eff.system
    pin = sysp.rx_pin_min_dbm if pin_dbm is None else float(pin_dbm)
    c = select_code(ps, pin, code)
    cmax = eff.rx.vga.code_max

    noise = _noise(eff, c)
    noise_max = _noise(eff, cmax)
    noise_min = _noise(eff, 0)
    lin = _linearity(eff, c)
    lin_min = _linearity(eff, 0)

    # Columns as in integrator.tex: Pin min and max with their AGC codes, the P1dB target
    # with the gain still set for Pin max, and the user Pin with its code.
    code_pmax = select_code(ps, sysp.rx_pin_max_dbm)
    cols = (
        _column(eff, ps, sysp.rx_pin_min_dbm, None, False, 1.0e6),
        _column(eff, ps, sysp.rx_pin_max_dbm, None, False, 1.0e6),
        _column(eff, ps, sysp.rx_p1db_target_dbm, code_pmax, False, 1.0e6),
        _column(eff, ps, pin, code, False, 1.0e6),
    )
    plan = LevelPlan(columns=cols, include_lpf_at_tone=False, tone_offset_hz=1.0e6)

    lpf = eff.rx.lpf
    att = -filters.lpf_mag_db(lpf, [20e6, 70e6, BAND_EDGE_HZ])
    return RxBudget(
        pin_dbm=pin, code=c, vga_gain_db=noise.vga_gain_db, gain_db=noise.rx_gain_db,
        gain_db_mincode=noise_min.rx_gain_db, gain_db_maxcode=noise_max.rx_gain_db,
        agc_code_pin_min=agc_code(ps, sysp.rx_pin_min_dbm),
        agc_code_pin_max=agc_code(ps, sysp.rx_pin_max_dbm),
        agc_error_db_worst=max(agc_error_db(ps, sysp.rx_pin_min_dbm),
                               agc_error_db(ps, sysp.rx_pin_max_dbm)),
        snr_db=pin - noise.noise_floor_dbm,
        snr_db_at_pin_min=sysp.rx_pin_min_dbm - noise_max.noise_floor_dbm,
        nf_selected_db_maxgain=noise_max.nf_selected_db,
        iip3_dbm_mingain=lin_min.iip3_dbm,
        ip1db_dbm_mingain=lin_min.ip1db_dbm,
        iip2_dbm=lin_min.iip2_dbm,
        adc_clip_pin_dbm_mingain=lin_min.adc_clip_pin_dbm,
        sensitivity_dbm=noise_max.sensitivity_dbm,
        ac_fc_hz=filters.ac_fc_hz(eff.rx.ac),
        lpf_att_db_20mhz=float(att[0]),
        lpf_att_db_70mhz=float(att[1]),
        lpf_loss_db_band_edge=float(att[2]),
        lpf_gd_var_ns=1e9 * filters.lpf_gd_variation_s(lpf, sysp.channel_bw_hz / 2.0),
        noise=noise, noise_maxgain=noise_max, noise_mingain=noise_min,
        linearity=lin, linearity_mingain=lin_min, level_plan=plan,
    )


def nf_vs_code(ps: ParamSet) -> tuple[np.ndarray, dict[str, np.ndarray], np.ndarray]:
    """NF (three conventions) and IIP3 for every code 0 … code_max (GUI plot).

    Returns ``(codes, {convention: nf_db}, iip3_dbm)``.
    """
    eff = effective_set(ps)
    codes = np.arange(eff.rx.vga.code_max + 1)
    nb = [_noise(eff, int(c)) for c in codes]
    nf = {k: np.array([n.nf_db(k) for n in nb]) for k in ("project", "ssb_folded", "dsb")}
    iip3 = np.array([_linearity(eff, int(c)).iip3_dbm for c in codes])
    return codes, nf, iip3
