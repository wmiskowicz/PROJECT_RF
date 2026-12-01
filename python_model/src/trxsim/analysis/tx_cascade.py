"""TX cascade: level plan, OP1dB cascade, back-off, spurs, power and PAE (PLAN.md §7.4).

Levels are differential peak voltages up to the PA input. The PA output is the 50 Ω
single-ended voltage (PA gain = V_out,pk(50 Ω) / V_in,pk,diff). The UMIX gain is per
wanted sideband; without I/Q the unwanted sideband leaves at the same level.
"""

from __future__ import annotations

import math

from trxsim import units
from trxsim.analysis import filters
from trxsim.analysis.results import PowerBudget, PowerItem, StageMargin, TxBudget, TxLevelRow
from trxsim.analysis.rx_cascade import ip_cascade
from trxsim.params.schema import BlockBase, ParamSet, effective_set

INF = math.inf


def _active(b: BlockBase) -> bool:
    return b.enabled and not b.ideal


def image_rejection_db(amp_mismatch_db: float, phase_err_deg: float) -> float:
    """Image rejection of an I/Q modulator [dB] (Phase 6).

    ``IRR = (1 + 2g·cosφ + g²) / (1 − 2g·cosφ + g²)`` with ``g`` the linear amplitude ratio.
    """
    g = float(units.from_db20(amp_mismatch_db))
    c = math.cos(math.radians(phase_err_deg))
    den = 1.0 - 2.0 * g * c + g * g
    return INF if den <= 0.0 else float(units.db10((1.0 + 2.0 * g * c + g * g) / den))


def power_budget(ps: ParamSet) -> PowerBudget:
    """DC power per mode: ``P = Σ I·VDD`` (PA from ``vdd_pa_v``) (BUD-08, BUD-09).

    RX: LNA + DMIX + VGA (incl. LPF) + LO. TX: UMIX + DRV + LO from VDD, PA from VDD_PA.
    The converter models (ADC, DAC) are not counted, as in integrator.tex.
    """
    eff = effective_set(ps)
    vdd, vpa = eff.system.vdd_v, eff.system.vdd_pa_v
    spec = [
        ("rx", "lna", eff.rx.lna.current_ma, vdd),
        ("rx", "dmix", eff.rx.dmix.current_ma, vdd),
        ("rx", "vga", eff.rx.vga.current_ma, vdd),
        ("rx", "lo", eff.lo.current_ma, vdd),
        ("tx", "umix", eff.tx.umix.current_ma, vdd),
        ("tx", "drv", eff.tx.drv.current_ma, vdd),
        ("tx", "pa", eff.tx.pa.current_ma, vpa),
        ("tx", "lo", eff.lo.current_ma, vdd),
    ]
    items = tuple(PowerItem(mode=m, block=b, current_ma=i, vdd_v=v, power_mw=i * v) for m, b, i, v in spec)
    return PowerBudget(
        items=items,
        rx_mw=sum(it.power_mw for it in items if it.mode == "rx"),
        tx_mw=sum(it.power_mw for it in items if it.mode == "tx"),
    )


def tx_budget(ps: ParamSet) -> TxBudget:
    """Complete TX budget at the nominal DAC level.

    ``V_dac = level_vrms_diff·sqrt(2)``; ``V_umix = V_dac·G_umix``; ``V_drv_in = V_umix·L_bpf``;
    ``V_pa_in = ·G_drv``; ``V_out = ·G_pa`` → ``Pout = 10log10(V_out²/(2·50)/1 mW)``.

    Chain OP1dB at the antenna: each stage OP1dB referred through the downstream gains
    (UMIX ``op1db·L_bpf·G_drv·G_pa``, DRV ``op1db·G_pa``, PA ``Vpk(op1db_dbm)``), then
    ``1/A² = Σ 1/A_i²``. Back-off = OP1dB_chain − Pout (SYS-08). BUD-05: every pre-PA
    stage referred to the PA output ≥ PA OP1dB + 2 dB. LO feedthrough at the antenna =
    ``Pout + lo_ft_dbc`` (in band, the BPF does not help). PAE = ``Pout_W / P_DC,PA``
    (PA input power taken as 0: voltage drive into a capacitive input).
    DAC peak check: ``V_dac·10^(PAPR/20) ≤ fs_vpp_diff/2``.
    """
    eff = effective_set(ps)
    z0 = eff.system.z0_ohm
    dac, umix, bpf, drv, pa = eff.tx.dac, eff.tx.umix, eff.tx.bpf, eff.tx.drv, eff.tx.pa

    g_umix_db = umix.conv_gain_db if umix.enabled else 0.0
    l_bpf_db = float(filters.bpf_mag_db(bpf, [bpf.f0_hz])[0]) + 0.0  # = −loss_db, 0 if disabled
    g_drv_db = drv.gain_db if drv.enabled else 0.0
    g_pa_db = pa.gain_db if pa.enabled else 0.0
    g_umix, l_bpf, g_drv, g_pa = (float(units.from_db20(x)) for x in (g_umix_db, l_bpf_db, g_drv_db, g_pa_db))

    v_dac = float(units.vrms_to_vpk(dac.level_vrms_diff))
    v_umix = v_dac * g_umix
    v_drv_in = v_umix * l_bpf
    v_pa_in = v_drv_in * g_drv
    v_out = v_pa_in * g_pa
    pout = float(units.vpk_to_dbm(v_out, z0))

    op_umix = umix.op1db_vpk if _active(umix) else INF
    op_drv = drv.op1db_vpk if _active(drv) else INF
    op_pa = float(units.dbm_to_vpk(pa.op1db_dbm, z0)) if _active(pa) else INF

    def bo(limit: float, v: float) -> float | None:
        return None if not math.isfinite(limit) else float(units.db20(limit / v))

    rows = (
        TxLevelRow("dac_out", 0.0, v_dac, None, dac.fs_vpp_diff / 2.0, bo(dac.fs_vpp_diff / 2.0, v_dac)),
        TxLevelRow("umix_out", g_umix_db, v_umix, None, op_umix if math.isfinite(op_umix) else None, bo(op_umix, v_umix)),
        TxLevelRow("drv_in", l_bpf_db, v_drv_in, None, None, None),
        TxLevelRow("pa_in", g_drv_db, v_pa_in, None, op_drv if math.isfinite(op_drv) else None, bo(op_drv, v_pa_in)),
        TxLevelRow("tx_out", g_pa_db, v_out, pout, op_pa if math.isfinite(op_pa) else None, bo(op_pa, v_out)),
    )

    ref_umix = op_umix * l_bpf * g_drv * g_pa
    ref_drv = op_drv * g_pa
    op1db_dbm, contribs = ip_cascade(
        [("umix", op_umix, ref_umix), ("drv", op_drv, ref_drv), ("pa", op_pa, op_pa)], z0
    )
    pa_dbm = pa.op1db_dbm if _active(pa) else INF

    def margin(ref_vpk: float) -> float:
        # a stage without compression, or a PA without compression, never limits: +inf
        if not (math.isfinite(ref_vpk) and math.isfinite(pa_dbm)):
            return INF
        return float(units.vpk_to_dbm(ref_vpk, z0)) - pa_dbm

    margins = tuple(
        StageMargin(block=b, op1db_ant_dbm=float(units.vpk_to_dbm(r, z0)) if math.isfinite(r) else INF,
                    margin_db=margin(r))
        for b, r in (("umix", ref_umix), ("drv", ref_drv))
    )
    pa_ip1db = op_pa / g_pa * float(units.from_db20(1.0)) if math.isfinite(op_pa) else INF

    lo_ft = pout + umix.lo_ft_dbc if _active(umix) else -INF
    pwr = power_budget(ps)
    p_dc_pa_w = 1e-3 * next(it.power_mw for it in pwr.items if it.block == "pa")
    pae = 100.0 * float(units.dbm_to_w(pout)) / p_dc_pa_w if p_dc_pa_w > 0 else INF
    dac_peak = v_dac * float(units.from_db20(eff.system.papr_db))

    return TxBudget(
        v_dac_vpk=v_dac, rows=rows, pout_dbm=pout,
        pout_error_db=abs(pout - eff.system.tx_pout_dbm),
        op1db_dbm=op1db_dbm, op1db_contributions=contribs,
        backoff_db=op1db_dbm - pout,
        prepa_margins=margins, prepa_margin_db_min=min(m.margin_db for m in margins),
        pa_ip1db_vpk=pa_ip1db,
        unwanted_sideband_dbm=pout, unwanted_sideband_dbc=0.0,
        lo_ft_dbm=lo_ft,
        bpf_att_db_12g=filters.bpf_attenuation_db(bpf, 2.0 * eff.lo.f_hz),
        bpf_att_db_18g=filters.bpf_attenuation_db(bpf, 3.0 * eff.lo.f_hz),
        pae_pct=pae,
        dac_peak_vpk=dac_peak,
        dac_peak_headroom_db=float(units.db20((dac.fs_vpp_diff / 2.0) / dac_peak)),
    )
