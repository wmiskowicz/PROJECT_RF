"""Behavioural blocks of the RX and TX chains (PLAN.md §8.3).

Each block is ``process(x: Signal, p, ctx) -> Signal``. ``ctx`` (:class:`SimContext`) holds
the rates, the random generators, the LO waveform and the switches. Block switches:

- ``p.enabled == False``: identity (a wire). The mixers still convert the frequency, with
  ``G_c = 1``.
- ``p.ideal == True``: linear gain and filters only; no noise, no nonlinearity, no leakage,
  no offset, no quantisation.

Signals are differential peak voltages; ``tx_out`` is the 50 Ω single-ended voltage.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy import signal

from trxsim import units
from trxsim.analysis import filters
from trxsim.analysis.agc import vga_gain_db
from trxsim.analysis.rx_cascade import vga_vn_nv_rthz
from trxsim.params.schema import (
    AcParams, AdcParams, BlockBase, BpfParams, DacParams, DmixParams, DrvParams, LnaParams,
    LoParams, LpfParams, PaParams, ParamSet, UmixParams, VgaParams,
)
from trxsim.sim import dsp, noise
from trxsim.sim.nonlinear import (
    a3_from_iip3, clamped_cubic, iip3_from_op1db, rapp_asat, rapp_passband,
)
from trxsim.sim.signal import Signal


def active(p: BlockBase) -> bool:
    """True when the block has its impairments (enabled and not ideal)."""
    return p.enabled and not p.ideal


@dataclass
class LoWave:
    """LO at the RF rate. ``w`` = normalised waveform (peak 1), ``c1`` = its fundamental amplitude.

    The LO node voltage is ``amp_vpk·w``. A mixer multiplies by ``w/c1`` (so the
    conversion gain does not depend on the LO amplitude or shape). ``w_q`` is the
    quadrature waveform ``w(θ − π/2)`` (I/Q drive only).
    """

    w: np.ndarray
    c1: float
    amp_vpk: float
    theta: np.ndarray
    w_q: np.ndarray | None = None


@dataclass
class SimContext:
    """Run context shared by the blocks."""

    ps: ParamSet                 # effective parameter set
    fs_rf: float
    fs_bb: float
    r_rf: int                    # fs_rf / fs_bb
    t_grid: float                # coherent grid 1/t_grid (= t_meas)
    n_pad_bb: int                # pad at each end of the baseband record (removed by the RX mixer)
    seed: int
    noise: bool
    flicker: bool
    lo: LoWave | None = None
    warnings: list[str] = field(default_factory=list)
    info: dict[str, Any] = field(default_factory=dict)

    def rng(self, name: str) -> np.random.Generator:
        """Generator of the random source ``name`` (independent per source)."""
        return noise.rng_for(self.seed, name)

    def white(self, name: str, n: int, density: float, fs: float) -> np.ndarray:
        """White noise of density ``density`` [V/√Hz], or zeros when noise is off."""
        if not self.noise:
            return np.zeros(n)
        return noise.white(self.rng(name), n, density, fs)

    def flick(self, name: str, n: int, density: float, corner: float, fs: float) -> np.ndarray:
        """1/f part of a noise (zeros unless noise and flicker are on)."""
        if not (self.noise and self.flicker):
            return np.zeros(n)
        return noise.flicker(self.rng(name), n, density, corner, fs)


def _like(x: Signal, data: np.ndarray, node: str, **kw: Any) -> Signal:
    return Signal(data=data, fs=kw.get("fs", x.fs), t0=kw.get("t0", x.t0),
                  domain=kw.get("domain", x.domain), node=node, unit=kw.get("unit", "V"))


# =========================================================================================
# LO
# =========================================================================================

def lo_waveform(p: LoParams, ctx: SimContext, n_rf: np.ndarray, quadrature: bool = False) -> LoWave:
    """LO ``a·w(θ)``, ``θ = 2π f_LO t + φ(t)`` (PLAN.md §8.3).

    ``w = cos θ`` (sine) or ``tanh(s·cos θ)`` (square-ish, as its Fourier series truncated to
    the harmonics below ``fs_rf/2`` so that nothing aliases, normalised to peak 1). ``φ`` is the Wiener phase
    noise of :func:`trxsim.sim.noise.phase_noise` when ``sim.phase_noise_enabled`` and the LO
    is active. ``c1`` (fundamental of ``w``) is computed numerically.
    """
    f_lo = dsp.snap(p.f_hz, ctx.t_grid)
    theta = 2.0 * np.pi * dsp.cycles(f_lo, ctx.fs_rf, n_rf, ctx.t_grid)
    if active(p) and ctx.ps.sim.phase_noise_enabled:
        theta = theta + noise.phase_noise(
            ctx.rng("pn_walk"), ctx.rng("pn_floor"), n_rf.size, ctx.fs_rf,
            p.pn_dbc_hz_at_1mhz, 1.0e6, p.pn_floor_dbc_hz)
    square = p.waveform == "square_ish" and p.enabled and not p.ideal
    if square:
        # Fourier series of tanh(s·cos θ)/tanh(s), truncated below fs/2: a harmonic above
        # Nyquist would alias onto the RF band and mix the signal down (7·6 GHz → 6 GHz at 48 GHz).
        g = np.linspace(0.0, 2.0 * np.pi, 4096, endpoint=False)
        ref = np.tanh(p.sharpness * np.cos(g)) / math.tanh(p.sharpness)
        k_max = int(math.floor((ctx.fs_rf / 2.0 - 1.0) / f_lo))
        coef = {k: float(2.0 * np.mean(ref * np.cos(k * g))) for k in range(1, k_max + 1, 2)}
        if k_max < 3:
            ctx.warnings.append("square-ish LO: no harmonic below fs_rf/2, LO is a sine")
        # the truncated series overshoots (Gibbs, 1.07 at s = 3): normalise the node waveform to
        # peak 1, so lo_rx / lo_tx read amp_vpp_diff/2; the mixers use w/c1 and do not change
        peak = float(np.max(np.abs(sum(c * np.cos(k * g) for k, c in coef.items()))))
        coef = {k: c / peak for k, c in coef.items()}
    else:
        coef = {1: 1.0}

    def shape(th: np.ndarray) -> np.ndarray:
        out = coef[1] * np.cos(th)
        for k, c in coef.items():          # loop over harmonics, not samples
            if k > 1:
                out = out + c * np.cos(k * th)
        return out

    c1 = coef[1]
    w = shape(theta)
    wq = shape(theta - np.pi / 2.0) if quadrature else None
    return LoWave(w=w, c1=c1, amp_vpk=float(units.vpp_to_vpk(p.amp_vpp_diff)), theta=theta, w_q=wq)


# =========================================================================================
# RX
# =========================================================================================

def source(stim_v: np.ndarray, include_noise: bool, ctx: SimContext, t0: float) -> Signal:
    """Antenna source: pin voltage + source noise of density ``sqrt(k·T·R_s)`` (when noise is on)."""
    s = ctx.ps.system
    x = stim_v
    if include_noise:
        x = x + ctx.white("source", x.size, math.sqrt(units.source_noise_v2_hz(s.temperature_k, s.z0_ohm)), ctx.fs_rf)
    return Signal(data=x, fs=ctx.fs_rf, t0=t0, domain="rf", node="rx_in")


def lna(x: Signal, p: LnaParams, ctx: SimContext) -> Signal:
    """LNA: input noise ``v_n² = (F−1)·k·T·R_s`` → clamped cubic (from ``iip3_dbm``) → RLC bandpass, gain ``G`` at f0."""
    if not p.enabled:
        return _like(x, x.data, "lna_out")
    s = ctx.ps.system
    g = float(units.from_db20(p.gain_db))
    v = x.data
    a3 = 0.0
    if active(p):
        v = v + ctx.white("lna", v.size, math.sqrt(units.lna_vn2_from_nf(p.nf_db, s.temperature_k, s.z0_ohm)), x.fs)
        a3 = a3_from_iip3(g, float(units.dbm_to_vpk(p.iip3_dbm, s.z0_ohm)))
        ip1_model = p.iip3_dbm - units.IP3_TO_P1DB_DB
        if abs(ip1_model - p.ip1db_dbm) > 1.0:
            ctx.warnings.append(
                f"LNA: the cubic from IIP3 {p.iip3_dbm:g} dBm has IP1dB {ip1_model:.2f} dBm, "
                f"more than 1 dB from ip1db_dbm = {p.ip1db_dbm:g} dBm (the model uses IIP3)")
    y = clamped_cubic(v, g, a3)
    y = signal.sosfilt(dsp.rf_bandpass_sos(p.f0_hz, p.q_loaded, 2, x.fs), y)
    return _like(x, y, "lna_out")


def dmix(x: Signal, p: DmixParams, ctx: SimContext, g_lna: float) -> Signal:
    """RX down-mixer (RF → BB), PLAN.md §8.3.

    ``x + lo_leak·cos(θ + φ_leak)`` → clamped cubic (``a3`` from ``iip3_vpk``, ``a1 = 1``) →
    ``× 2·G_c·w/c1`` → ``+ G_c·x²/A_iip2`` with ``A_iip2 = Vpk(iip2_dbm_at_rx_input)·G_lna`` →
    1-pole LPF at ``bb_pole_hz`` → decimate to ``fs_bb`` (2 stages) → remove the record pad →
    ``+ dc_offset_v`` → output noise of density ``vn·G_c`` (+ 1/f).
    ``lo_amp_sensitivity``: ``G_c·tanh(A_LO/v_sw)``.

    Second-order products at BB for two tones of amplitude ``A`` each (at the mixer RF input),
    LO ``cos θ``, leak ``L·cos(θ + φ)``, ``φ = lo_leak_phase_deg``:
    ``IM2(Δ2−Δ1) = G_c·A²·(1/A_iip2 − 4·L·cos φ/A_iip3²)``. The second term is the cubic acting
    on the leak (``3·a3·L·cos(θ+φ)·x²`` down-converted). Effective mixer-input IIP2 =
    ``1/|1/A_iip2 − 4·L·cos φ/A_iip3²|``; divide by ``G_lna`` for the RX input.
    """
    lo = ctx.lo
    assert lo is not None
    act = active(p)
    gc = float(units.from_db20(p.conv_gain_db)) if p.enabled else 1.0
    if act and p.lo_amp_sensitivity:
        gc *= math.tanh(lo.amp_vpk / p.lo_v_sw_v)
    v = x.data
    if act:
        if p.lo_leak_vpk != 0.0:
            v = v + p.lo_leak_vpk * np.cos(lo.theta + math.radians(p.lo_leak_phase_deg))
        y = clamped_cubic(v, 1.0, a3_from_iip3(1.0, p.iip3_vpk))
    else:
        y = v
    y = y * (2.0 * gc / lo.c1) * lo.w
    if act:
        a_iip2 = float(units.dbm_to_vpk(p.iip2_dbm_at_rx_input, ctx.ps.system.z0_ohm)) * g_lna
        if math.isfinite(a_iip2) and a_iip2 > 0.0:
            y = y + (gc / a_iip2) * v * v
    if p.enabled:
        y = signal.sosfilt(dsp.lowpass1_sos(p.bb_pole_hz, x.fs), y)
    y = dsp.decimate(y, ctx.r_rf)
    pad = ctx.n_pad_bb
    y = y[pad:y.size - pad]
    if act:
        y = y + p.dc_offset_v
        vn = float(units.nv_to_v(p.vn_nv_rthz)) * gc
        y = y + ctx.white("dmix", y.size, vn, ctx.fs_bb)
        y = y + ctx.flick("dmix_flicker", y.size, vn, p.flicker_corner_hz, ctx.fs_bb)
    return Signal(data=y, fs=ctx.fs_bb, t0=0.0, domain="bb", node="dmix_out")


def ac_coupling(x: Signal, p: AcParams, ctx: SimContext) -> Signal:
    """AC coupling: 1st-order HPF, ``fc = 1/(2πRC)``.

    The filter state starts at the steady state of the record's DC level (``sosfilt_zi``
    scaled by the mean), so the 100 kHz corner needs no warm-up.
    """
    if not p.enabled:
        return _like(x, x.data, "vga_in")
    sos = dsp.highpass1_sos(filters.ac_fc_hz(p), x.fs)
    zi = signal.sosfilt_zi(sos) * float(np.mean(x.data))
    y, _ = signal.sosfilt(sos, x.data, zi=zi)
    return _like(x, y, "vga_in")


def vga(x: Signal, p: VgaParams, ctx: SimContext, code: int) -> Signal:
    """VGA: input noise ``vn_vga(code)`` → gain ``G(code)`` with clamped cubic (IIP3 = ``oip3/G``) →
    1-pole at ``bw_hz`` → ``+ offset_v`` → hard clip at ``±vout_clip_vpk``."""
    if not p.enabled:
        return _like(x, x.data, "vga_out")
    g = float(units.from_db20(vga_gain_db(p, code)))
    v = x.data
    a3 = 0.0
    if active(p):
        vn = float(units.nv_to_v(vga_vn_nv_rthz(ctx.ps, code)))
        v = v + ctx.white("vga", v.size, vn, x.fs) + ctx.flick("vga_flicker", v.size, vn, p.flicker_corner_hz, x.fs)
        a3 = a3_from_iip3(g, p.oip3_vpk / g)
    y = clamped_cubic(v, g, a3)
    y = signal.sosfilt(dsp.lowpass1_sos(p.bw_hz, x.fs), y)
    if active(p):
        y = y + p.offset_v
        n_clip = int(np.count_nonzero(np.abs(y) > p.vout_clip_vpk))
        ctx.info["vga_clip_samples"] = n_clip
        if n_clip:
            ctx.warnings.append(f"VGA output clipped in {n_clip} samples (±{p.vout_clip_vpk:g} V)")
        y = np.clip(y, -p.vout_clip_vpk, p.vout_clip_vpk)
    return _like(x, y, "vga_out")


def lpf(x: Signal, p: LpfParams, ctx: SimContext) -> Signal:
    """Channel LPF: ``sosfilt`` of the bilinear equivalent (prewarped at fc), 0 dB passband."""
    if not p.enabled:
        return _like(x, x.data, "adc_in")
    return _like(x, signal.sosfilt(dsp.lpf_sos(p, x.fs), x.data), "adc_in")


def adc(x: Signal, p: AdcParams, ctx: SimContext) -> Signal:
    """ADC: resample to ``fs_hz`` (``x[::d]`` for an integer ratio; the LPF removes the alias) →
    add noise → clip at ±FS/2 → quantise to ``bits``. Output in codes (``LSB = FS_pp/2^bits``).

    The added noise has the density ``sqrt(vn² − q²)`` with ``q² = LSB²/12/(fs/2)``, so the
    total ADC noise (thermal + quantisation) equals ``vn_nv_rthz``, as in the analytic
    budget (``vn`` follows from the ENOB and includes quantisation). An ideal or
    disabled ADC returns unclipped, unquantised codes.
    """
    ratio = x.fs / p.fs_hz
    if dsp.is_int(ratio):
        v = x.data[::int(round(ratio))]
    else:
        v = dsp.resample(x.data, x.fs, p.fs_hz)
    lsb = p.fs_vpp_diff / 2**p.bits
    ctx.info["adc_lsb_v"] = lsb
    if active(p):
        q2 = lsb * lsb / 12.0 / (p.fs_hz / 2.0)
        vn2 = float(units.nv_to_v(p.vn_nv_rthz)) ** 2
        v = v + ctx.white("adc", v.size, math.sqrt(max(vn2 - q2, 0.0)), p.fs_hz)
        fs2 = p.fs_vpp_diff / 2.0
        n_clip = int(np.count_nonzero(np.abs(v) > fs2))
        ctx.info["adc_clip_samples"] = n_clip
        if n_clip:
            ctx.warnings.append(f"ADC clipped in {n_clip} samples (±{fs2:g} V)")
        codes = np.clip(np.round(v / lsb), -(2 ** (p.bits - 1)), 2 ** (p.bits - 1) - 1)
    else:
        ctx.info["adc_clip_samples"] = 0
        codes = v / lsb
    return Signal(data=codes.astype(float), fs=p.fs_hz, t0=x.t0, domain="digital", node="adc_out", unit="code")


# =========================================================================================
# TX
# =========================================================================================

def dac(z: np.ndarray, p: DacParams, ctx: SimContext, t0: float) -> np.ndarray:
    """DAC: samples at ``fs_hz`` → quantise and clip (``bits``, ±FS/2) → zero-order hold →
    reconstruction to ``fs_bb`` (``resample_poly``) → ``+ offset_v``.

    ``z`` may be complex (I/Q drive: both rails converted). Returns the baseband array at
    ``fs_bb``. Ideal: no quantisation, no ZOH droop, no offset. Disabled: plain resampling.
    """
    fr = dsp.rate_fraction(p.fs_hz, ctx.fs_bb)
    up, down = fr.numerator, fr.denominator

    def one(v: np.ndarray) -> np.ndarray:
        if active(p):
            lsb = p.fs_vpp_diff / 2**p.bits
            fs2 = p.fs_vpp_diff / 2.0
            n_clip = int(np.count_nonzero(np.abs(v) > fs2))
            if n_clip:
                ctx.warnings.append(f"DAC clipped in {n_clip} samples (±{fs2:g} V)")
            v = np.clip(np.round(v / lsb), -(2 ** (p.bits - 1)), 2 ** (p.bits - 1) - 1) * lsb
            if up > 1:
                v = np.repeat(v, up)                       # zero-order hold on the fs·up grid
            out = signal.resample_poly(v, 1, down) if down > 1 else v
            return out + p.offset_v
        return dsp.resample(v, p.fs_hz, ctx.fs_bb)

    if np.iscomplexobj(z):
        return one(z.real) + 1j * one(z.imag)
    return one(z)


def umix(x_bb: np.ndarray, p: UmixParams, ctx: SimContext, v_nom_vpk: float) -> np.ndarray:
    """TX up-mixer (BB → RF), PLAN.md §8.3.

    Clamped cubic on the baseband (``A_ip1dB = op1db/G_c·10^(1/20)``, ``A_iip3 = A_ip1dB·10^(9.64/20)``)
    → interpolate to ``fs_rf`` (2 stages) → ``× 2·G_c·w/c1`` (one real mixer: each sideband
    ``G_c·A``) → ``+ V_nom·10^(lo_ft_dbc/20)·cos θ`` with ``V_nom = V_dac,nom·G_c``.

    A complex ``x_bb`` is an ideal I/Q drive: ``G_c·(I·w − Q·w_q)/c1`` (single sideband of
    amplitude ``G_c·A``, the same per-sideband gain).
    """
    lo = ctx.lo
    assert lo is not None
    act = active(p)
    gc = float(units.from_db20(p.conv_gain_db)) if p.enabled else 1.0
    a3 = a3_from_iip3(1.0, iip3_from_op1db(p.op1db_vpk, gc)) if act else 0.0

    def up(v: np.ndarray) -> np.ndarray:
        return dsp.interpolate(clamped_cubic(v, 1.0, a3), ctx.r_rf)

    if np.iscomplexobj(x_bb):
        assert lo.w_q is not None
        y = (gc / lo.c1) * (up(x_bb.real) * lo.w - up(x_bb.imag) * lo.w_q)
    else:
        y = (2.0 * gc / lo.c1) * up(x_bb) * lo.w
    if act and math.isfinite(p.lo_ft_dbc):
        y = y + v_nom_vpk * gc * float(units.from_db20(p.lo_ft_dbc)) * np.cos(lo.theta)
    return y


def bpf(x: Signal, p: BpfParams, ctx: SimContext) -> Signal:
    """UMIX tank / BPF: RLC bandpass (order 2 or 4), gain ``10^(−loss_db/20)`` at f0."""
    if not p.enabled:
        return _like(x, x.data, "drv_in")
    sos = dsp.rf_bandpass_sos(p.f0_hz, p.q_loaded, p.order, x.fs, float(units.from_db20(-p.loss_db)))
    return _like(x, signal.sosfilt(sos, x.data), "drv_in")


def drv(x: Signal, p: DrvParams, ctx: SimContext) -> Signal:
    """Driver: clamped cubic from OP1dB (``A_iip3`` as for the UMIX, with ``G_drv``) → bandpass (f0, Q), gain ``G_drv``."""
    if not p.enabled:
        return _like(x, x.data, "pa_in")
    g = float(units.from_db20(p.gain_db))
    a3 = a3_from_iip3(g, iip3_from_op1db(p.op1db_vpk, g)) if active(p) else 0.0
    y = clamped_cubic(x.data, g, a3)
    y = signal.sosfilt(dsp.rf_bandpass_sos(p.f0_hz, p.q_loaded, 2, x.fs), y)
    return _like(x, y, "pa_in")


def pa(x: Signal, p: PaParams, ctx: SimContext, v_in_nom_vpk: float) -> Signal:
    """PA (output = 50 Ω SE voltage): Rapp AM/AM + AM/PM on the envelope (or a clamped cubic) →
    HD2 term ``a2·x²`` → output bandpass (``out_f0``, ``out_q``), unity at f0.

    Rapp: ``A_sat`` from ``op1db_dbm`` (:func:`~trxsim.sim.nonlinear.rapp_asat`); AM/PM
    ``k·(|x|/x_1dB)²`` with ``k = am_pm_deg_at_p1db``. ``a2 = 2·G·10^(hd2/20)/A_nom`` gives
    ``hd2_dbc_at_nominal`` at the nominal input amplitude ``A_nom`` (``a2·A²/2`` at 2f vs ``G·A``).
    """
    if not p.enabled:
        return _like(x, x.data, "tx_out")
    z0 = ctx.ps.system.z0_ohm
    g = float(units.from_db20(p.gain_db))
    v = x.data
    if active(p):
        op1 = float(units.dbm_to_vpk(p.op1db_dbm, z0))
        if p.model == "rapp":
            x1db = op1 * float(units.from_db20(1.0)) / g
            y = rapp_passband(v, g, rapp_asat(op1, p.rapp_p), p.rapp_p, p.am_pm_deg_at_p1db, x1db)
        else:
            y = clamped_cubic(v, g, a3_from_iip3(g, iip3_from_op1db(op1, g)))
        if math.isfinite(p.hd2_dbc_at_nominal) and v_in_nom_vpk > 0.0:
            y = y + (2.0 * g * float(units.from_db20(p.hd2_dbc_at_nominal)) / v_in_nom_vpk) * v * v
    else:
        y = g * v
    y = signal.sosfilt(dsp.rf_bandpass_sos(p.out_f0_hz, p.out_q_loaded, 2, x.fs), y)
    return _like(x, y, "tx_out")
