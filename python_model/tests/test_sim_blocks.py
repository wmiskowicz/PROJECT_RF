"""Unit tests of the simulator building blocks (PLAN.md §8.3): DSP, nonlinearities, noise
generators and every block's gain, nonlinearity and noise density."""

from __future__ import annotations

import math

import numpy as np
import pytest
from scipy import signal

from trxsim import units
from trxsim.analysis import filters
from trxsim.analysis.rx_cascade import vga_vn_nv_rthz
from trxsim.params.io import load_default
from trxsim.params.schema import ParamSet
from trxsim.sim import dsp, measure, noise
from trxsim.sim.engine import make_timing, run_rx, run_tx, simulate_tx
from trxsim.sim.nonlinear import (
    a3_from_iip3, clamped_cubic, iip3_from_op1db, rapp, rapp_asat, rapp_passband,
)
from trxsim.sim.signal import RxStimulus, Signal, SimCancelled, TxStimulus
from trxsim.sim.stimulus import constellation, rrc_taps

RX_BLOCKS = ("lna", "dmix", "ac", "vga", "lpf", "adc")
TX_BLOCKS = ("dac", "umix", "bpf", "drv", "pa")


def _ps(noise_on: bool = False, ideal: tuple[str, ...] = (), off: tuple[str, ...] = ()) -> ParamSet:
    """Default set with switches: ``ideal`` / ``off`` are block names (rx.* or tx.* or lo)."""
    ps = load_default()
    ps.sim.noise_enabled = noise_on
    for name in ideal + off:
        blk = ps.lo if name == "lo" else getattr(ps.rx, name, None) or getattr(ps.tx, name)
        if name in ideal:
            blk.ideal = True
        if name in off:
            blk.enabled = False
    return ps


def _two_tone_iip3(fund: float, im3: float, a_in: float) -> float:
    """Input IIP3 amplitude from one two-tone point: ``A·sqrt(fund/im3)``."""
    return a_in * math.sqrt(fund / im3)


# =========================================================================================
# DSP
# =========================================================================================

def test_snap_and_cycles_exact() -> None:
    assert dsp.snap(1.03e6, 10e-6) == pytest.approx(1.0e6)
    n = np.arange(-1000, 5000, dtype=np.int64)
    c = dsp.cycles(6.001e9, 48e9, n, 10e-6)
    ref = np.mod(n * 6001 / 48000, 1.0)
    assert np.max(np.abs(c - ref)) < 1e-12
    assert np.all((c >= 0) & (c < 1))


def test_split_factor() -> None:
    assert dsp.split_factor(200) == (10, 20)
    assert dsp.split_factor(7) == (7,)
    assert dsp.split_factor(1) == ()


@pytest.mark.parametrize("f0,q,order", [(6e9, 8.0, 2), (6e9, 7.0, 4), (6e9, 5.0, 2)])
def test_rf_bandpass_peak_and_edges(f0: float, q: float, order: int) -> None:
    fs = 48e9
    sos = dsp.rf_bandpass_sos(f0, q, order, fs, gain=2.0)
    assert abs(dsp.sos_response(sos, f0, fs)[0]) == pytest.approx(2.0, rel=1e-9)
    # one section: −3 dB edges exactly at the analog edges (band-edge prewarping)
    a = 1 / (2 * q)
    f1, f2 = f0 * (math.sqrt(1 + a * a) - a), f0 * (math.sqrt(1 + a * a) + a)
    h = np.abs(dsp.sos_response(sos, [f1, f2], fs)) / 2.0
    assert 20 * np.log10(h) == pytest.approx([-3.0103 * order / 2] * 2, abs=0.01)
    # in band (±10 MHz) the digital filter equals the analog one
    f = f0 + np.array([-10e6, 1e6, 10e6])
    hd = 20 * np.log10(np.abs(dsp.sos_response(sos, f, fs)) / 2.0)
    ha = filters.rlc_bandpass_mag_db(f0, q, order, f)
    assert hd == pytest.approx(ha, abs=0.005)


def test_lowpass_highpass_lpf() -> None:
    fs = 240e6
    lp = dsp.lowpass1_sos(50e6, fs)
    assert abs(dsp.sos_response(lp, 0.0, fs)[0]) == pytest.approx(1.0)
    assert 20 * math.log10(abs(dsp.sos_response(lp, 50e6, fs)[0])) == pytest.approx(-3.0103, abs=1e-3)
    hp = dsp.highpass1_sos(99.5e3, fs)
    assert abs(dsp.sos_response(hp, 0.0, fs)[0]) < 1e-9
    assert 20 * math.log10(abs(dsp.sos_response(hp, 99.5e3, fs)[0])) == pytest.approx(-3.0103, abs=1e-3)
    p = load_default().rx.lpf
    sos = dsp.lpf_sos(p, fs)
    f = np.array([1e6, 9.4e6, 12e6])
    hd = 20 * np.log10(np.abs(dsp.sos_response(sos, f, fs)))
    assert hd == pytest.approx(filters.lpf_mag_db(p, f), abs=0.02)


def test_decimate_interpolate_keep_tone() -> None:
    fs = 48e9
    n = np.arange(480_000, dtype=np.int64)
    x = np.cos(2 * np.pi * dsp.cycles(3e6, fs, n, 10e-6))
    y = dsp.decimate(x, 200)
    s = Signal(data=y[:-240], fs=240e6, t0=0, domain="bb", node="x")           # away from the end edge
    assert abs(measure.tone_amp(s, 3e6, 8e-6)) == pytest.approx(1.0, abs=1e-3)
    z = dsp.interpolate(y, 200)
    s2 = Signal(data=z[:-48000], fs=fs, t0=0, domain="rf", node="x")
    assert abs(measure.tone_amp(s2, 3e6, 8e-6)) == pytest.approx(1.0, abs=1e-3)


def test_timing_checks() -> None:
    ps = load_default()
    w: list[str] = []
    tm = make_timing(ps, w, adc_fs_hz=80e6)
    assert (tm.r_rf, tm.n_meas_bb, tm.n_settle_bb) == (200, 2400, 480)
    ps.sim.fs_bb_hz = 245e6
    with pytest.raises(ValueError, match="integer"):
        make_timing(ps, [], adc_fs_hz=80e6)


# =========================================================================================
# Nonlinearities
# =========================================================================================

def _fft_tone(y: np.ndarray, k: int) -> float:
    return 2.0 * abs(np.fft.rfft(y)[k]) / y.size


def test_clamped_cubic_iip3_and_p1db() -> None:
    a1, iip3 = 3.0, 0.5
    a3 = a3_from_iip3(a1, iip3)
    n = np.arange(4096)
    a = 0.01
    x = a * (np.cos(2 * np.pi * 100 * n / 4096) + np.cos(2 * np.pi * 110 * n / 4096))
    y = clamped_cubic(x, a1, a3)
    fund, im3 = _fft_tone(y, 100), _fft_tone(y, 90)
    assert _two_tone_iip3(fund, im3, a) == pytest.approx(iip3, rel=1e-3)
    # single-tone 1 dB point at IIP3 − 9.64 dB
    a1db = iip3 * 10 ** (-units.IP3_TO_P1DB_DB / 20)
    y = clamped_cubic(a1db * np.cos(2 * np.pi * 100 * n / 4096), a1, a3)
    assert 20 * math.log10(_fft_tone(y, 100) / (a1 * a1db)) == pytest.approx(-1.0, abs=0.01)
    # no fold-back: monotonic, held beyond x_m = IIP3/2
    xs = np.linspace(-2, 2, 2001)
    ys = clamped_cubic(xs, a1, a3)
    assert np.all(np.diff(ys) >= -1e-12)
    assert ys[-1] == pytest.approx(clamped_cubic(np.array([iip3 / 2]), a1, a3)[0])


def test_iip3_from_op1db() -> None:
    g = 5.0
    iip3 = iip3_from_op1db(1.6, g)
    a1db = iip3 * 10 ** (-units.IP3_TO_P1DB_DB / 20)
    out = g * a1db * (1 - (a1db / iip3) ** 2)          # cubic describing function
    assert out == pytest.approx(1.6, rel=2e-3)


def test_rapp_1db_point() -> None:
    op1, g, p = 5.0, 4.0, 2.0
    asat = rapp_asat(op1, p)
    x1 = op1 * 10 ** (1 / 20) / g
    assert rapp(np.array([x1]), g, asat, p)[0] == pytest.approx(op1, rel=1e-9)
    # passband (envelope) Rapp: CW output amplitude = curve value
    n = np.arange(8192)
    x = x1 * np.cos(2 * np.pi * 1000 * n / 8192)
    y = rapp_passband(x, g, asat, p)
    assert _fft_tone(y, 1000) == pytest.approx(op1, rel=1e-6)
    # AM/PM: phase shift k at the 1 dB input level
    y = rapp_passband(x, g, asat, p, am_pm_deg_at_1db=5.0, x_1db=x1)
    ph = np.angle(np.fft.rfft(y)[1000]) - np.angle(np.fft.rfft(x)[1000])
    assert math.degrees(ph) == pytest.approx(5.0, abs=1e-6)


# =========================================================================================
# Noise generators and stimuli
# =========================================================================================

def test_white_noise_density() -> None:
    rng = np.random.default_rng(3)
    fs, vn = 1e9, 4e-9
    x = noise.white(rng, 2**20, vn, fs)
    f, p = signal.welch(x, fs, nperseg=4096)
    assert math.sqrt(np.mean(p[10:-10])) == pytest.approx(vn, rel=0.02)


def test_flicker_density_and_slope() -> None:
    rng = np.random.default_rng(4)
    fs, vn, fc = 240e6, 7e-9, 200e3
    x = noise.flicker(rng, 2**21, vn, fc, fs)
    f, p = signal.welch(x, fs, nperseg=2**15)
    def at(f0: float) -> float:
        m = (f > f0 / 1.25) & (f < f0 * 1.25)
        return float(np.mean(p[m] * f[m] / f0))     # 1/f-compensated mean
    assert 10 * math.log10(at(fc) / vn**2) == pytest.approx(0.0, abs=0.5)
    assert 10 * math.log10(at(100e3) / at(1e6)) == pytest.approx(10.0, abs=0.7)


def test_phase_noise_level() -> None:
    fs, n = 1e9, 2**21
    phi = noise.phase_noise(np.random.default_rng(1), np.random.default_rng(2), n, fs, -110.0, 1e6, None)
    f, s_phi = signal.welch(np.diff(phi) * fs / (2 * np.pi), fs, nperseg=2**14)   # frequency noise
    # frequency-noise PSD of a Wiener phase is flat: S_f = 2·f²·L(f) (one-sided)
    l1m = s_phi[(f > 2e5) & (f < 5e6)].mean() / (2 * 1e6**2)       # L(f) = S_f/(2f²)
    assert 10 * math.log10(l1m) == pytest.approx(-110.0, abs=0.5)


def test_constellation_and_rrc() -> None:
    for m, k in (("qpsk", 4), ("qam16", 16), ("qam64", 64)):
        c = constellation(m)
        assert c.size == k and np.mean(np.abs(c) ** 2) == pytest.approx(1.0)
    h = rrc_taps(0.25, 8)
    # RRC * RRC = raised cosine: zero ISI at the symbol instants
    rc = np.convolve(h, h)
    mid = rc.size // 2
    assert rc[mid] == pytest.approx(1.0, rel=1e-6)
    assert np.max(np.abs(rc[mid + 8:mid + 8 * 6:8])) < 0.01


# =========================================================================================
# RX blocks (through the engine, the other blocks ideal or off)
# =========================================================================================

T = 10e-6


def test_lna_gain_iip3() -> None:
    ps = _ps(ideal=("dmix", "vga", "adc"))
    a = float(units.dbm_to_vpk(-45.0))
    sim = run_rx(ps, RxStimulus(kind="two_tone", pin_dbm=-45.0, offset_hz=3e6, offset2_hz=4e6, vga_code=0),
                 probes={"rx_in", "lna_out"})
    f_lo = sim.meta["f_lo_hz"]
    s = sim.signals["lna_out"]
    fund = abs(measure.tone_amp(s, f_lo + 3e6, T))
    im3 = abs(measure.tone_amp(s, f_lo + 2e6, T))
    g = fund / abs(measure.tone_amp(sim.signals["rx_in"], f_lo + 3e6, T))
    assert 20 * math.log10(g) == pytest.approx(15.0, abs=0.02)
    assert float(units.vpk_to_dbm(_two_tone_iip3(fund, im3, a))) == pytest.approx(-4.0, abs=0.1)


def test_lna_noise_density() -> None:
    ps = _ps(noise_on=True, ideal=("dmix", "vga", "adc"))
    sim = run_rx(ps, RxStimulus(kind="noise_only", include_source_noise=False), probes={"lna_out"})
    f, p = measure.psd(sim.signals["lna_out"], T)
    m = (f > 5.98e9) & (f < 6.02e9)
    vn = math.sqrt(units.lna_vn2_from_nf(2.0)) * 10 ** (15 / 20)
    assert 10 * math.log10(np.mean(p[m]) / vn**2) == pytest.approx(0.0, abs=0.3)


def test_dmix_conversion_gain_iip3_iip2() -> None:
    ps = _ps(ideal=("lna", "vga", "adc"))
    ps.rx.dmix.lo_leak_vpk = 0.0      # the leak × cubic term also lands at Δ2−Δ1 (see the next test)
    pin = -40.0
    sim = run_rx(ps, RxStimulus(kind="two_tone", pin_dbm=pin, offset_hz=3e6, offset2_hz=4e6, vga_code=0),
                 probes={"lna_out", "dmix_out"})
    f_lo = sim.meta["f_lo_hz"]
    a_rf = abs(measure.tone_amp(sim.signals["lna_out"], f_lo + 3e6, T))
    s = sim.signals["dmix_out"]
    fund = abs(measure.tone_amp(s, 3e6, T))
    # conversion gain: BB pole at 3 MHz removed; two-tone cubic compression 3·(A/A_iip3)² = 0.2 %
    pole = abs(dsp.sos_response(dsp.lowpass1_sos(50e6, 48e9), 3e6, 48e9)[0])
    assert 20 * math.log10(fund / a_rf / pole) == pytest.approx(8.0, abs=0.03)
    im3 = abs(measure.tone_amp(s, 2e6, T))
    assert _two_tone_iip3(fund, im3, a_rf) == pytest.approx(0.7, rel=0.02)
    # IIP2 at the RX input: IM2 at Δ2−Δ1 = 1 MHz, A_iip2 = A_fund² / A_im2 (at the mixer input)
    im2 = abs(measure.tone_amp(s, 1e6, T))
    a_iip2_in = a_rf * fund / im2
    a_iip2_pin = a_iip2_in / 10 ** (15 / 20)
    assert float(units.vpk_to_dbm(a_iip2_pin)) == pytest.approx(35.0, abs=0.1)


@pytest.mark.parametrize("phase_deg", [0.0, 180.0])
def test_dmix_lo_leak_lowers_effective_iip2(phase_deg: float) -> None:
    """The LO leak ``L·cos(θ + φ)`` through the cubic gives ``3·a3·L·cos(θ+φ)·x²``; down-converted by
    ``2·G_c·cos θ`` it adds ``−4·L·G_c·cos φ·A²/A_iip3²`` to the IM2 ``G_c·A²/A_iip2`` at Δ2−Δ1.
    Effective mixer-input IIP2 = ``1/|1/A_iip2 − 4·L·cos φ/A_iip3²|`` (≈31.8 / 24.2 dBm at the RX input)."""
    ps = _ps(ideal=("lna", "vga", "adc"))
    ps.rx.dmix.lo_leak_phase_deg = phase_deg
    d, lna = ps.rx.dmix, ps.rx.lna
    g_lna = float(units.from_db20(lna.gain_db))
    a_iip2 = float(units.dbm_to_vpk(d.iip2_dbm_at_rx_input, ps.system.z0_ohm)) * g_lna
    k = 1.0 / a_iip2 - 4.0 * d.lo_leak_vpk * math.cos(math.radians(phase_deg)) / d.iip3_vpk**2
    expected = float(units.vpk_to_dbm(1.0 / abs(k) / g_lna, ps.system.z0_ohm))
    sim = run_rx(ps, RxStimulus(kind="two_tone", pin_dbm=-40.0, offset_hz=3e6, offset2_hz=4e6, vga_code=0),
                 probes={"lna_out", "dmix_out"})
    a_rf = abs(measure.tone_amp(sim.signals["lna_out"], sim.meta["f_lo_hz"] + 3e6, T))
    s = sim.signals["dmix_out"]
    iip2 = float(units.vpk_to_dbm(a_rf * abs(measure.tone_amp(s, 3e6, T)) / abs(measure.tone_amp(s, 1e6, T))
                                  / g_lna, ps.system.z0_ohm))
    assert iip2 == pytest.approx(expected, abs=0.2)
    assert expected == pytest.approx(31.8 if phase_deg == 0.0 else 24.2, abs=0.1)
    # The analytic engine (BUD-04) uses the same formula (owner decision 2026-12-01).
    from trxsim.analysis.rx_cascade import rx_linearity
    assert rx_linearity(ps, 0).iip2_dbm == pytest.approx(expected, abs=1e-6)


def test_dmix_lo_leak_self_mixing_dc() -> None:
    ps = _ps(ideal=("lna",), off=("ac",))
    sim = run_rx(ps, RxStimulus(kind="noise_only"), probes={"dmix_out"})
    # leak·cos(θ)·2·G_c·cos(θ) → G_c·leak at DC
    assert measure.tone_amp(sim.signals["dmix_out"], 0.0, T).real == pytest.approx(3e-3 * 10 ** (8 / 20), rel=1e-3)


def test_dmix_output_noise_density() -> None:
    ps = _ps(noise_on=True, ideal=("lna", "vga", "adc"))
    sim = run_rx(ps, RxStimulus(kind="noise_only", include_source_noise=False, seed=5), probes={"dmix_out"})
    p = measure.band_psd(sim.signals["dmix_out"], T, 1e6, 30e6)
    vn = 4e-9 * 10 ** (8 / 20)
    assert 10 * math.log10(p / vn**2) == pytest.approx(0.0, abs=0.35)


def test_ac_coupling_dc_start_no_transient() -> None:
    ps = _ps(ideal=("lna", "vga", "adc"))
    ps.rx.dmix.dc_offset_v = 20e-3
    sim = run_rx(ps, RxStimulus(kind="noise_only"), probes={"vga_in"})
    assert np.max(np.abs(sim.signals["vga_in"].data)) < 1e-6


@pytest.mark.parametrize("code", [0, 14, 28])
def test_vga_gain_oip3(code: int) -> None:
    ps = _ps(ideal=("lna", "dmix", "adc"), off=("lpf",))
    g_vga = -2.0 + 2.0 * code
    # per-tone output 50 mV: well inside the cubic range
    a_in = 0.05 / 10 ** (g_vga / 20)
    pin = float(units.vpk_to_dbm(a_in / 10 ** (23 / 20)))
    sim = run_rx(ps, RxStimulus(kind="two_tone", pin_dbm=pin, offset_hz=3e6, offset2_hz=4e6, vga_code=code),
                 probes={"vga_in", "vga_out"})
    ai = abs(measure.tone_amp(sim.signals["vga_in"], 3e6, T))
    s = sim.signals["vga_out"]
    fund = abs(measure.tone_amp(s, 3e6, T))
    im3 = abs(measure.tone_amp(s, 2e6, T))
    pole = abs(dsp.sos_response(dsp.lowpass1_sos(50e6, 240e6), 3e6, 240e6)[0])
    assert 20 * math.log10(fund / ai / pole) == pytest.approx(g_vga, abs=0.03)
    oip3 = _two_tone_iip3(fund, im3, ai) * 10 ** (g_vga / 20)
    assert oip3 == pytest.approx(1.6, rel=0.03)


@pytest.mark.parametrize("code", [0, 28])
def test_vga_noise_density(code: int) -> None:
    ps = _ps(noise_on=True, ideal=("lna", "dmix", "adc"), off=("lpf",))
    sim = run_rx(ps, RxStimulus(kind="noise_only", include_source_noise=False, vga_code=code, seed=7),
                 probes={"vga_out"})
    p = measure.band_psd(sim.signals["vga_out"], T, 1e6, 10e6)
    vn = float(units.nv_to_v(vga_vn_nv_rthz(ps, code))) * 10 ** ((-2 + 2 * code) / 20)
    assert 10 * math.log10(p / vn**2) == pytest.approx(0.0, abs=0.5)


def test_vga_hard_clip_warns() -> None:
    ps = _ps(ideal=("lna", "dmix"))
    # the clamped cubic saturates at (2/3)·G·x_m = OIP3/3 = 0.53 V; a lower hard clip takes over
    ps.rx.vga.vout_clip_vpk = 0.3
    sim = run_rx(ps, RxStimulus(kind="tone", pin_dbm=-40.0, vga_code=28), probes={"vga_out"})
    assert np.max(np.abs(sim.signals["vga_out"].data)) <= 0.3 + 1e-12
    assert any("VGA output clipped" in w for w in sim.meta["warnings"])


def test_adc_noise_codes_and_clip() -> None:
    ps = _ps(noise_on=True, ideal=("lna", "dmix", "vga"))
    sim = run_rx(ps, RxStimulus(kind="noise_only", include_source_noise=False, seed=2), probes={"adc_out"})
    s = sim.signals["adc_out"]
    assert s.unit == "code" and s.fs == 80e6 and np.all(s.data == np.round(s.data))
    v = measure.volts(sim, "adc_out")
    p = measure.band_psd(v, T, 1e6, 39e6)
    assert 10 * math.log10(p / (89e-9) ** 2) == pytest.approx(0.0, abs=0.5)
    # clipping: a 0.8 V pk tone at the ADC
    ps = _ps(ideal=("lna", "dmix", "vga"))
    sim = run_rx(ps, RxStimulus(kind="tone", pin_dbm=-30.0, vga_code=28), probes={"adc_out"})
    assert sim.meta["adc_clip_samples"] > 0
    assert sim.signals["adc_out"].data.max() <= 511 and sim.signals["adc_out"].data.min() >= -512


def test_lpf_attenuation_in_sim() -> None:
    ps = _ps(ideal=("lna", "dmix", "vga", "adc"))
    sim = run_rx(ps, RxStimulus(kind="tone", pin_dbm=-70.0, offset_hz=20e6, vga_code=10), probes={"vga_out", "adc_in"})
    att = measure.tone_dbv(sim.signals["adc_in"], 20e6, T) - measure.tone_dbv(sim.signals["vga_out"], 20e6, T)
    hd = 20 * math.log10(abs(dsp.sos_response(dsp.lpf_sos(ps.rx.lpf, 240e6), 20e6, 240e6)[0]))
    assert att == pytest.approx(hd, abs=0.01)
    assert att == pytest.approx(-13.5, abs=0.5)                       # analog −13.5 dB (bilinear warping)


# =========================================================================================
# TX blocks
# =========================================================================================

def _tx(ps: ParamSet, amp: float | None = None, quadrature: bool = False, probes: set[str] | None = None):
    return simulate_tx(ps, TxStimulus(kind="tone", amp_vpk=amp), probes=probes, quadrature=quadrature)


def test_dac_level_and_quantisation() -> None:
    ps = _ps(ideal=("umix", "drv", "pa"))
    sim = _tx(ps, probes={"dac_out"})
    s = sim.signals["dac_out"]
    assert abs(measure.tone_amp(s, 1e6, T)) == pytest.approx(0.1, rel=2e-3)    # nominal 0.0707 V rms


def test_umix_sideband_gain_lo_ft_op1db() -> None:
    ps = _ps(off=("bpf", "drv", "pa"))
    sim = _tx(ps, amp=0.01, probes={"umix_out"})
    w = abs(measure.tone_amp(sim.signals["umix_out"], 6.001e9, T))
    u = abs(measure.tone_amp(sim.signals["umix_out"], 5.999e9, T))
    lo = abs(measure.tone_amp(sim.signals["umix_out"], 6.0e9, T))
    assert w == pytest.approx(0.01, rel=1e-3) and u == pytest.approx(0.01, rel=1e-3)   # G_c = 0 dB per sideband
    assert lo == pytest.approx(0.1 * 10 ** (-30 / 20), rel=1e-3)                       # V_nom·10^(−30/20)
    # OP1dB 0.4 V: at the input 1 dB point the sideband is 1 dB compressed (I/Q drive: one tone per rail)
    a1 = 0.4 * 10 ** (1 / 20)
    sim = _tx(ps, amp=a1, quadrature=True, probes={"umix_out"})
    w = abs(measure.tone_amp(sim.signals["umix_out"], 6.001e9, T))
    assert 20 * math.log10(w / a1) == pytest.approx(-1.0, abs=0.02)


def test_bpf_gain_and_harmonic_attenuation() -> None:
    ps = _ps(ideal=("umix",), off=("drv", "pa"))
    sim = _tx(ps, amp=0.1, quadrature=True, probes={"umix_out", "drv_in"})
    g = measure.tone_dbv(sim.signals["drv_in"], 6.001e9, T) - measure.tone_dbv(sim.signals["umix_out"], 6.001e9, T)
    assert g == pytest.approx(0.0, abs=0.01)
    # Known limit: bilinear warping at fs_rf/f0 = 8 over-attenuates the harmonics. Measured
    # per section (Q = 5…8): +1.56 dB at 12 GHz and +5.6 dB at 18 GHz against the analog RLC.
    q = ps.tx.bpf.q_loaded
    sos = dsp.rf_bandpass_sos(ps.tx.bpf.f0_hz, q, 2, 48e9)
    f = np.array([12e9, 18e9])
    digital = 20 * np.log10(np.abs(dsp.sos_response(sos, f, 48e9)))
    analog = filters.rlc_bandpass_mag_db(ps.tx.bpf.f0_hz, q, 2, f)
    over = analog - digital
    assert over == pytest.approx([1.56, 5.60], abs=0.15)


def test_drv_gain_op1db() -> None:
    ps = _ps(ideal=("umix", "bpf"), off=("pa",))
    small = _tx(ps, amp=0.01, quadrature=True, probes={"drv_in", "pa_in"})
    g = measure.tone_dbv(small.signals["pa_in"], 6.001e9, T) - measure.tone_dbv(small.signals["drv_in"], 6.001e9, T)
    assert g == pytest.approx(14.0, abs=0.02)
    a1 = 1.6 * 10 ** (1 / 20) / 10 ** (14 / 20)
    sim = _tx(ps, amp=a1, quadrature=True, probes={"pa_in"})
    assert abs(measure.tone_amp(sim.signals["pa_in"], 6.001e9, T)) == pytest.approx(1.6, rel=0.01)


@pytest.mark.parametrize("model", ["rapp", "cubic"])
def test_pa_gain_op1db(model: str) -> None:
    ps = _ps(ideal=("umix", "bpf", "drv"))
    ps.tx.pa.model = model
    ps.tx.pa.hd2_dbc_at_nominal = -200.0
    g_pre = 10 ** (14 / 20)
    small = _tx(ps, amp=0.001, quadrature=True, probes={"pa_in", "tx_out"})
    g = measure.tone_dbv(small.signals["tx_out"], 6.001e9, T) - measure.tone_dbv(small.signals["pa_in"], 6.001e9, T)
    assert g == pytest.approx(12.0, abs=0.02)
    op1 = float(units.dbm_to_vpk(24.0))
    a_in = op1 * 10 ** (1 / 20) / 10 ** (12 / 20)
    sim = _tx(ps, amp=a_in / g_pre, quadrature=True, probes={"tx_out"})
    assert measure.tone_dbm(sim.signals["tx_out"], 6.001e9, T) == pytest.approx(24.0, abs=0.05)


def test_pa_hd2_at_nominal() -> None:
    ps = _ps(ideal=("umix", "bpf", "drv"))
    ps.tx.pa.out_q_loaded = 5.0
    sim = _tx(ps, quadrature=True, probes={"tx_out"})
    s = sim.signals["tx_out"]
    f1 = 6.001e9
    hd2 = measure.tone_dbv(s, 2 * f1, T) - measure.tone_dbv(s, f1, T)
    sos = dsp.rf_bandpass_sos(6e9, 5.0, 2, 48e9)
    h2 = 20 * math.log10(abs(dsp.sos_response(sos, 2 * f1, 48e9)[0]))
    comp = 20 * math.log10(float(rapp(np.array([0.501]), 3.981, rapp_asat(float(units.dbm_to_vpk(24.0)), 2.0), 2.0)[0])
                           / (3.981 * 0.501))
    assert hd2 == pytest.approx(-40.0 + h2 - comp, abs=0.1)


# =========================================================================================
# Engine behaviour
# =========================================================================================

def test_probes_aliases_meta() -> None:
    ps = _ps()
    sim = run_rx(ps, RxStimulus(offset_hz=1.04e6), probes={"I5", "tx_out"})
    assert set(sim.signals) == {"adc_in"}
    assert sim.meta["snapped"]["offset_hz"] == pytest.approx(1.0e6)
    assert any("tx_out" in w for w in sim.meta["warnings"])
    for k in ("mode", "snapped", "vga_code", "run_time_s", "seed", "t_settle_s", "t_meas_s", "warnings"):
        assert k in sim.meta
    s = sim.signals["adc_in"]
    assert s.t0 == 0.0 and s.duration == pytest.approx(12e-6)
    assert sim.meta["vga_code"] == 16                     # AGC at −60 dBm


def test_all_nodes_recorded() -> None:
    ps = _ps()
    rx = run_rx(ps, RxStimulus())
    assert set(rx.signals) == {"rx_in", "lna_out", "dmix_out", "vga_in", "vga_out", "adc_in", "adc_out", "lo_rx"}
    assert rx.signals["rx_in"].data.size == 576_000
    tx = run_tx(ps, TxStimulus())
    assert set(tx.signals) == {"dac_out", "umix_out", "drv_in", "pa_in", "tx_out", "lo_tx"}
    assert tx.signals["lo_tx"].data.max() == pytest.approx(0.5)


def test_progress_and_cancel() -> None:
    ps = _ps()
    calls: list[tuple[str, float]] = []
    run_rx(ps, RxStimulus(), probes={"adc_out"}, progress=lambda b, f: calls.append((b, f)) or True)
    assert [c[0] for c in calls] == ["source", "lo", "lna", "dmix", "ac", "vga", "lpf", "adc"]
    assert calls[-1][1] == 1.0
    with pytest.raises(SimCancelled):
        run_tx(ps, TxStimulus(), progress=lambda b, f: b != "umix")


def test_seed_determinism_and_independent_streams() -> None:
    ps = _ps(noise_on=True)
    a = run_rx(ps, RxStimulus(kind="noise_only", seed=11), probes={"rx_in"})
    b = run_rx(ps, RxStimulus(kind="noise_only", seed=11), probes={"rx_in"})
    assert np.array_equal(a.signals["rx_in"].data, b.signals["rx_in"].data)
    # the source noise does not change when the LNA noise is switched off
    ps2 = _ps(noise_on=True, ideal=("lna",))
    c = run_rx(ps2, RxStimulus(kind="noise_only", seed=11), probes={"rx_in"})
    assert np.array_equal(a.signals["rx_in"].data, c.signals["rx_in"].data)


def test_disabled_mixer_still_converts() -> None:
    ps = _ps(off=("lna", "dmix", "ac", "vga", "lpf"), ideal=("adc",))
    sim = run_rx(ps, RxStimulus(kind="tone", pin_dbm=-30.0, offset_hz=2e6), probes={"rx_in", "adc_in"})
    assert measure.gain_db(sim, "rx_in", "adc_in", 6.002e9, 2e6) == pytest.approx(0.0, abs=0.01)


def test_square_ish_lo_keeps_conversion_gain() -> None:
    ps = _ps(ideal=("lna", "vga", "adc"))
    ps.rx.dmix.ideal = True
    ps.lo.waveform = "square_ish"
    sim = run_rx(ps, RxStimulus(kind="tone", pin_dbm=-60.0, offset_hz=1e6, vga_code=0),
                 probes={"lna_out", "dmix_out", "lo_rx"})
    g = measure.gain_db(sim, "lna_out", "dmix_out", 6.001e9, 1e6)
    assert g == pytest.approx(8.0, abs=0.02)
    # node peak = amp_vpp/2: rebuild the continuous waveform from its measured harmonics (1st, 3rd)
    lo = sim.signals["lo_rx"]
    h = {k: measure.tone_amp(lo, k * 6e9, T) for k in (1, 3)}
    th = np.linspace(0, 2 * np.pi, 20001)
    w = sum((c * np.exp(1j * k * th)).real for k, c in h.items())
    assert np.max(np.abs(w)) == pytest.approx(0.5, rel=1e-3)


def test_lna_ip1db_mismatch_warns() -> None:
    ps = _ps()
    assert not any("LNA" in w for w in run_rx(ps, RxStimulus(), probes={"lna_out"}).meta["warnings"])
    ps.rx.lna.ip1db_dbm = -20.0
    assert any("LNA" in w and "IP1dB" in w for w in run_rx(ps, RxStimulus(), probes={"lna_out"}).meta["warnings"])


def test_modulated_stimuli_levels() -> None:
    ps = _ps()
    for mod in ("qam16", "ofdm"):
        sim = run_rx(ps, RxStimulus(kind="modulated", modulation=mod, pin_dbm=-50.0, offset_hz=0.0),
                     probes={"rx_in"})
        v = measure.window(sim.signals["rx_in"], T)
        p_dbm = 10 * math.log10(np.mean(v**2) / 50 / 1e-3)
        assert p_dbm == pytest.approx(-50.0, abs=0.3)
        assert sim.meta["ref_bb"].size == 2880
    tx = run_tx(_ps(ideal=("dac",)), TxStimulus(kind="modulated", modulation="qpsk"), probes={"dac_out"})
    v = measure.window(tx.signals["dac_out"], T)
    ref = tx.meta["ref_bb"].real[-v.size:]
    assert math.sqrt(np.mean(v**2)) == pytest.approx(math.sqrt(np.mean(ref**2)), rel=0.01)
    assert math.sqrt(np.mean(np.abs(tx.meta["ref_bb"]) ** 2)) == pytest.approx(0.1, rel=0.03)


def test_evm_alignment() -> None:
    rng = np.random.default_rng(0)
    from trxsim.sim.stimulus import single_carrier
    z, _ = single_carrier("qam16", 10e6, 0.25, 240e6, 4800, rng)
    d = 7.3
    f = np.fft.fftfreq(z.size)
    r = np.fft.ifft(np.fft.fft(z) * np.exp(-2j * np.pi * f * d)) * (0.5 * np.exp(1j * 0.7))
    r = r + 0.01 * (rng.standard_normal(z.size) + 1j * rng.standard_normal(z.size)) / math.sqrt(2) * 0.5
    e = measure.evm(r, z)
    assert e.delay_samples == pytest.approx(d, abs=0.05)
    assert abs(e.gain) == pytest.approx(0.5, rel=1e-3)
    assert e.evm_pct == pytest.approx(1.0, abs=0.15)


def test_tx_evm_ideal_chain_iq() -> None:
    ps = _ps(ideal=("dac", "umix", "drv", "pa"))
    sim = simulate_tx(ps, TxStimulus(kind="modulated", modulation="qpsk", f_bb_hz=0.0), probes={"tx_out"},
                      quadrature=True)
    assert measure.tx_evm(sim).evm_pct < 2.0


def test_cli_sim_writes_outputs(tmp_path) -> None:  # type: ignore[no-untyped-def]
    import json

    from trxsim import cli
    out = tmp_path / "run1"
    rc = cli.main(["sim", "--mode", "rx", "--stim", "tone", "--pin", "-60", "--offset", "1e6",
                   "--probe", "adc_in", "--probe", "lna_out", "--out", str(out)])
    assert rc == 0
    assert (out / "spectrum_adc_in.png").exists() and (out / "spectrum_lna_out.png").exists()
    meta = json.loads((out / "meta.json").read_text(encoding="utf-8"))
    assert meta["vga_code"] == 16 and meta["levels"]["adc_in"]["offset_hz_dbv"] == pytest.approx(-17.1, abs=0.1)
    data = np.load(out / "waveforms.npz")
    assert data["adc_in"].size == 2880 and float(data["adc_in_fs"]) == 240e6
