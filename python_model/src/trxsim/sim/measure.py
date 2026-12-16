"""Measurements on simulation results (PLAN.md §8.5).

All measurements use only the last ``t_meas`` of a signal (:func:`window`). The stimulus
frequencies are on the grid ``1/t_meas``, so a rectangular window is exact for tones.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Iterable, Literal

import numpy as np
from scipy import signal as sps

from trxsim import units
from trxsim.params.schema import ParamSet
from trxsim.sim import dsp
from trxsim.sim.engine import run_rx, simulate_tx
from trxsim.sim.signal import RxStimulus, Signal, SimResult, TxStimulus, resolve_node

#: Equivalent noise bandwidth of the windows [bins].
ENBW = {"rect": 1.0, "bh4": 2.00435}


# =========================================================================================
# Basic
# =========================================================================================

def window(sig: Signal, t_meas_s: float) -> np.ndarray:
    """The last ``t_meas`` of a signal (``round(t_meas·fs)`` samples)."""
    n = int(round(t_meas_s * sig.fs))
    if n > sig.data.size:
        raise ValueError(f"signal {sig.node!r} is shorter than t_meas")
    return sig.data[sig.data.size - n:]


def volts(sim: SimResult, node: str) -> Signal:
    """Signal of a node in volts (ADC codes are multiplied by ``meta["adc_lsb_v"]``)."""
    s = sim.signals[resolve_node(node)]
    if s.unit == "code":
        return Signal(data=s.data * float(sim.meta["adc_lsb_v"]), fs=s.fs, t0=s.t0, domain=s.domain,
                      node=s.node, unit="V")
    return s


def tone_amp(sig: Signal, f_hz: float, t_meas_s: float) -> complex:
    """Complex amplitude of the tone at ``f`` (one DFT bin of the last ``t_meas``).

    ``A = (2/N)·Σ x[n]·e^{−j2π f n/fs}`` (``A = mean`` at DC), so a tone ``a·cos(2πft + φ)``
    gives ``a·e^{jφ}`` (phase relative to the window start). ``f`` must be on the grid.
    """
    x = window(sig, t_meas_s)
    n = np.arange(x.size, dtype=np.int64)
    if f_hz == 0.0:
        return complex(np.mean(x))
    e = np.exp(-2j * np.pi * dsp.cycles(f_hz, sig.fs, n, t_meas_s))
    return complex(2.0 / x.size * np.dot(x, e))


def tone_dbv(sig: Signal, f_hz: float, t_meas_s: float) -> float:
    """Tone amplitude in dBV pk."""
    return float(units.db20(max(abs(tone_amp(sig, f_hz, t_meas_s)), 1e-300)))


def tone_dbm(sig: Signal, f_hz: float, t_meas_s: float, r_ohm: float = units.Z0_OHM) -> float:
    """Tone power into ``r_ohm`` [dBm]: ``P = A²/(2R)``."""
    return float(units.vpk_to_dbm(max(abs(tone_amp(sig, f_hz, t_meas_s)), 1e-300), r_ohm))


@dataclass(frozen=True)
class Spectrum:
    """Single-sided spectrum of the measurement window."""

    f_hz: np.ndarray
    value: np.ndarray        # dBV pk, dBm into 50 Ω, or linear amplitude
    rbw_hz: float
    unit: str


def spectrum(sig: Signal, t_meas_s: float, window_kind: Literal["rect", "bh4"] = "rect",
             unit: Literal["dBV", "dBm50", "lin"] = "dBV") -> Spectrum:
    """Amplitude spectrum scaled so that a tone of amplitude ``A`` reads ``A``.

    ``|X_k|·2/Σw`` (DC: ``1/Σw``). ``dBV`` = ``20log10(A)``, ``dBm50`` = power into 50 Ω,
    ``lin`` = ``A``. ``RBW = ENBW·fs/N`` (rect 1, 4-term Blackman-Harris 2.004 bins).
    """
    x = window(sig, t_meas_s)
    n = x.size
    w = np.ones(n) if window_kind == "rect" else sps.windows.blackmanharris(n, sym=False)
    a = np.abs(np.fft.rfft(x * w)) * 2.0 / np.sum(w)
    a[0] /= 2.0
    if n % 2 == 0:
        a[-1] /= 2.0
    f = np.fft.rfftfreq(n, 1.0 / sig.fs)
    floor = 1e-300
    if unit == "dBV":
        v = np.asarray(units.db20(np.maximum(a, floor)))
    elif unit == "dBm50":
        v = np.asarray(units.vpk_to_dbm(np.maximum(a, floor), units.Z0_OHM))
    else:
        v = a
    return Spectrum(f_hz=f, value=v, rbw_hz=ENBW[window_kind] * sig.fs / n, unit=unit)


def psd(sig: Signal, t_meas_s: float) -> tuple[np.ndarray, np.ndarray]:
    """One-sided periodogram of the window [V²/Hz]: ``2|X_k|²/(N·fs)`` (rect window)."""
    x = window(sig, t_meas_s)
    n = x.size
    p = 2.0 * np.abs(np.fft.rfft(x)) ** 2 / (n * sig.fs)
    p[0] /= 2.0
    return np.fft.rfftfreq(n, 1.0 / sig.fs), p


def band_psd(sig: Signal, t_meas_s: float, f_lo_hz: float, f_hi_hz: float) -> float:
    """Mean PSD in ``f_lo … f_hi`` (bins inclusive) [V²/Hz]."""
    f, p = psd(sig, t_meas_s)
    m = (f >= f_lo_hz - 1e-6) & (f <= f_hi_hz + 1e-6)
    return float(np.mean(p[m]))


def gain_db(sim: SimResult, node_a: str, node_b: str, f_a_hz: float, f_b_hz: float) -> float:
    """Tone gain ``20log10(|A_b(f_b)| / |A_a(f_a)|)`` between two nodes (codes → volts)."""
    t = float(sim.meta["t_meas_s"])
    a = abs(tone_amp(volts(sim, node_a), f_a_hz, t))
    b = abs(tone_amp(volts(sim, node_b), f_b_hz, t))
    return float(units.db20(b / a))


# =========================================================================================
# RX
# =========================================================================================

def _quiet(ps: ParamSet) -> ParamSet:
    """Copy with every noise source off (linearity measurements)."""
    q = ps.model_copy(deep=True)
    q.sim.noise_enabled = False
    return q


def rx_tone_gain_db(ps: ParamSet, pin_dbm: float, offset_hz: float, code: int | None = None,
                    node: str = "adc_in", noise: bool = False) -> float:
    """RX tone gain ``rx_in → node`` [dB] from one tone run (noise off by default)."""
    p = ps if noise else _quiet(ps)
    sim = run_rx(p, RxStimulus(kind="tone", pin_dbm=pin_dbm, offset_hz=offset_hz, vga_code=code),
                 probes={"rx_in", resolve_node(node)})
    f = sim.meta["snapped"]["offset_hz"]
    return gain_db(sim, "rx_in", node, sim.meta["f_lo_hz"] + f, f)


@dataclass(frozen=True)
class Sweep:
    """Compression sweep: input level, output level and gain (dB), plus the 1 dB point."""

    x: np.ndarray          # input (dBm at the pin, or dBV pk at the DAC)
    y: np.ndarray          # output (dBV pk, or dBm into 50 Ω)
    gain_db: np.ndarray
    p1db_in: float         # input at 1 dB compression (nan when not reached)
    p1db_out: float        # output at 1 dB compression


def p1db_from_sweep(x: np.ndarray, y: np.ndarray, ref_points: int = 1) -> tuple[float, float]:
    """1 dB compression point by linear interpolation of the gain ``y − x``.

    The small-signal gain is the mean of the first ``ref_points`` points. Returns
    ``(x_1dB, y_1dB)`` or ``(nan, nan)`` when the gain never drops by 1 dB.
    """
    g = y - x
    g0 = float(np.mean(g[:ref_points]))
    d = g0 - g
    idx = np.nonzero(d >= 1.0)[0]
    if idx.size == 0 or idx[0] == 0:
        return math.nan, math.nan
    i = idx[0]
    t = (1.0 - d[i - 1]) / (d[i] - d[i - 1])
    xi = x[i - 1] + t * (x[i] - x[i - 1])
    return float(xi), float(xi + g0 - 1.0)


def rx_compression_sweep(ps: ParamSet, pins_dbm: Iterable[float], offset_hz: float = 1.0e6,
                         code: int = 0, node: str = "adc_in") -> Sweep:
    """RX compression sweep at a fixed VGA code (noise off). Output in dBV pk at ``node``."""
    q = _quiet(ps)
    xs, ys = [], []
    for pin in pins_dbm:
        sim = run_rx(q, RxStimulus(kind="tone", pin_dbm=float(pin), offset_hz=offset_hz, vga_code=code),
                     probes={resolve_node(node)})
        f = sim.meta["snapped"]["offset_hz"]
        xs.append(float(pin))
        ys.append(tone_dbv(volts(sim, node), f, sim.meta["t_meas_s"]))
    x, y = np.array(xs), np.array(ys)
    g = y - x
    xi, yi = p1db_from_sweep(x, y)
    return Sweep(x=x, y=y, gain_db=g, p1db_in=xi, p1db_out=yi)


@dataclass(frozen=True)
class TwoTone:
    """Two-tone IIP3 measurement."""

    pins_dbm: np.ndarray
    fund_dbv: np.ndarray     # mean of the two fundamentals at the output
    im3_dbv: np.ndarray      # mean (power) of the two IM3 products
    iip3_points_dbm: np.ndarray
    iip3_dbm: float          # from the fitted slope-1 and slope-3 lines
    used: np.ndarray         # points used in the fit


def iip3_two_tone(ps: ParamSet, pins_dbm: Iterable[float], d1_hz: float = 3.0e6, d2_hz: float = 4.0e6,
                  code: int = 0, node: str = "adc_in", min_im3_above_floor_db: float = 20.0) -> TwoTone:
    """RX two-tone IIP3 (noise off): fit slope-1 and slope-3 lines, intersect (PLAN.md §8.5).

    For each per-tone Pin the fundamentals at Δ1, Δ2 and the IM3 at ``2Δ1−Δ2``, ``2Δ2−Δ1`` are
    read at ``node``. Points with IM3 less than 20 dB above the spectrum floor (median) are
    dropped. With fixed slopes the intercept is ``mean(Pin + (P_fund − P_IM3)/2)``.
    """
    q = _quiet(ps)
    pins, fu, im, ok = [], [], [], []
    for pin in pins_dbm:
        sim = run_rx(q, RxStimulus(kind="two_tone", pin_dbm=float(pin), offset_hz=d1_hz, offset2_hz=d2_hz,
                                   vga_code=code), probes={resolve_node(node)})
        t = sim.meta["t_meas_s"]
        f1, f2 = sim.meta["snapped"]["offset_hz"], sim.meta["snapped"]["offset2_hz"]
        s = volts(sim, node)
        a1, a2 = abs(tone_amp(s, f1, t)), abs(tone_amp(s, f2, t))
        i1, i2 = abs(tone_amp(s, 2 * f1 - f2, t)), abs(tone_amp(s, 2 * f2 - f1, t))
        fund = float(units.db20(math.sqrt((a1 * a1 + a2 * a2) / 2.0)))
        im3 = float(units.db20(max(math.sqrt((i1 * i1 + i2 * i2) / 2.0), 1e-300)))
        floor = float(np.median(spectrum(s, t).value))
        pins.append(float(pin))
        fu.append(fund)
        im.append(im3)
        ok.append(im3 - floor >= min_im3_above_floor_db)
    p, fa, ia, used = np.array(pins), np.array(fu), np.array(im), np.array(ok)
    pts = p + (fa - ia) / 2.0
    iip3 = float(np.mean(pts[used])) if used.any() else math.nan
    return TwoTone(pins_dbm=p, fund_dbv=fa, im3_dbv=ia, iip3_points_dbm=pts, iip3_dbm=iip3, used=used)


def _all_ideal(ps: ParamSet) -> ParamSet:
    """Copy where the LO and every RX block are ideal (gains and filters only, no noise)."""
    a = ps.model_copy(deep=True)
    for b in (a.lo, a.rx.lna, a.rx.dmix, a.rx.ac, a.rx.vga, a.rx.lpf, a.rx.adc):
        b.ideal = True
    return a


@dataclass(frozen=True)
class NfResult:
    """Simulated noise figure (PLAN.md §8.5)."""

    code: int
    n_src_v2_hz: float        # mean output PSD with only the source noise (summed over seeds)
    n_all_v2_hz: float        # mean output PSD with all noise
    f_dsb: float
    nf_dsb_db: float
    nf_ssb_folded_db: float
    seeds: tuple[int, ...]


def nf_sim(ps: ParamSet, code: int | None = None, seeds: Iterable[int] = (1, 2, 3),
           node: str = "adc_out", t_meas_s: float | None = None,
           band_hz: tuple[float, float] | None = None) -> NfResult:
    """Noise figure from two ``noise_only`` runs per seed (PLAN.md §8.5).

    (a) only the source noise (every RX block and the LO ideal), (b) all noise; same seed, so
    the source realisation is identical. ``F_dsb = N_b/N_a`` with ``N`` the mean output PSD in
    ``noise_bw_lo … noise_bw_hi`` (summed over the seeds), ``F_ssb_folded = 2·F_dsb``.
    ``code`` defaults to ``code_max`` (max gain). ``t_meas_s`` overrides the window (a longer
    window lowers the statistical spread, ≈ ``1/sqrt(B·T·n_seeds)``).
    """
    p = ps.model_copy(deep=True)
    p.sim.noise_enabled = True
    p.sim.flicker_enabled = False          # white noise only (the analytic NF has no 1/f)
    if t_meas_s is not None:
        p.sim.t_meas_s = t_meas_s
    c = p.rx.vga.code_max if code is None else int(code)
    lo, hi = band_hz or (p.system.noise_bw_lo_hz, p.system.noise_bw_hi_hz)
    a = _all_ideal(p)
    na = nb = 0.0
    sl = tuple(int(s) for s in seeds)
    for s in sl:
        st = RxStimulus(kind="noise_only", vga_code=c, seed=s, include_source_noise=True)
        ra = run_rx(a, st, probes={node})
        rb = run_rx(p, st, probes={node})
        t = ra.meta["t_meas_s"]
        na += band_psd(volts(ra, node), t, lo, hi)
        nb += band_psd(volts(rb, node), t, lo, hi)
    f = nb / na
    return NfResult(code=c, n_src_v2_hz=na, n_all_v2_hz=nb, f_dsb=f,
                    nf_dsb_db=float(units.db10(f)), nf_ssb_folded_db=float(units.db10(2.0 * f)), seeds=sl)


# =========================================================================================
# TX
# =========================================================================================

@dataclass(frozen=True)
class TxTones:
    """TX output tones at the antenna [dBm into 50 Ω]."""

    wanted_dbm: float        # f_LO + f_bb
    unwanted_dbm: float      # f_LO − f_bb
    lo_ft_dbm: float         # f_LO
    lo_ft_dbc: float         # LO feedthrough relative to the wanted sideband


def tx_tones(sim: SimResult, node: str = "tx_out") -> TxTones:
    """Wanted / unwanted sideband and LO feedthrough of a TX tone run (``r = z0``)."""
    s = sim.signals[resolve_node(node)]
    t = sim.meta["t_meas_s"]
    f_lo, fb = sim.meta["f_lo_hz"], sim.meta["snapped"]["f_bb_hz"]
    w = tone_dbm(s, f_lo + fb, t)
    u = tone_dbm(s, f_lo - fb, t)
    lo = tone_dbm(s, f_lo, t)
    return TxTones(wanted_dbm=w, unwanted_dbm=u, lo_ft_dbm=lo, lo_ft_dbc=lo - w)


def tx_compression_sweep(ps: ParamSet, amps_vpk: Iterable[float], f_bb_hz: float = 1.0e6,
                         quadrature: bool = False) -> Sweep:
    """TX compression sweep (noise off): DAC tone amplitude → wanted sideband at ``tx_out``.

    ``x`` = DAC amplitude in dBV pk, ``y`` = wanted sideband in dBm. The default is the real
    chain of PLAN.md §2 (one real mixer: both sidebands load the DRV and PA).
    ``quadrature=True`` uses the ideal I/Q drive of :func:`~trxsim.sim.engine.simulate_tx`,
    so the RF stages see one CW tone, as the analytic OP1dB cascade assumes.
    """
    q = _quiet(ps)
    xs, ys = [], []
    for a in amps_vpk:
        sim = simulate_tx(q, TxStimulus(kind="tone", amp_vpk=float(a), f_bb_hz=f_bb_hz), probes={"tx_out"},
                          quadrature=quadrature)
        xs.append(float(units.db20(a)))
        ys.append(tx_tones(sim).wanted_dbm)
    x, y = np.array(xs), np.array(ys)
    xi, yi = p1db_from_sweep(x, y)
    return Sweep(x=x, y=y, gain_db=y - x, p1db_in=xi, p1db_out=yi)


# =========================================================================================
# Modulated signals
# =========================================================================================

def _frac_delay(x: np.ndarray, d: float) -> np.ndarray:
    """Delay ``x`` by ``d`` samples (FFT phase ramp; circular)."""
    n = x.size
    f = np.fft.fftfreq(n)
    return np.fft.ifft(np.fft.fft(x) * np.exp(-2j * np.pi * f * d))


@dataclass(frozen=True)
class Evm:
    """EVM after least-squares gain/phase/delay alignment."""

    evm_pct: float
    evm_db: float
    gain: complex
    delay_samples: float


def evm(received: np.ndarray, reference: np.ndarray, guard: int = 64) -> Evm:
    """Waveform EVM of a complex baseband against the reference (same rate and length).

    Delay: cross-correlation peak with parabolic refinement; the reference is delayed by
    the fractional delay. Gain/phase: ``g = <ref, r>/<ref, ref>``. ``EVM = ||r − g·ref||/||g·ref||``
    over the samples away from the ends (``guard``).
    """
    r = np.asarray(received, dtype=complex)
    ref = np.asarray(reference, dtype=complex)
    n = min(r.size, ref.size)
    r, ref = r[:n], ref[:n]
    xc = np.fft.ifft(np.fft.fft(r) * np.conj(np.fft.fft(ref)))
    k = int(np.argmax(np.abs(xc)))
    y0, y1, y2 = np.abs(xc[k - 1]), np.abs(xc[k]), np.abs(xc[(k + 1) % n])
    den = y0 - 2 * y1 + y2
    frac = 0.0 if den == 0 else 0.5 * (y0 - y2) / den
    d = (k if k <= n // 2 else k - n) + frac
    refd = _frac_delay(ref, d)
    sl = slice(guard + int(abs(d)) + 1, n - guard - int(abs(d)) - 1)
    rr, qq = r[sl], refd[sl]
    g = complex(np.vdot(qq, rr) / np.vdot(qq, qq))
    e = math.sqrt(float(np.sum(np.abs(rr - g * qq) ** 2) / np.sum(np.abs(g * qq) ** 2)))
    return Evm(evm_pct=100.0 * e, evm_db=float(units.db20(max(e, 1e-300))), gain=g, delay_samples=d)


def tx_downconvert(sim: SimResult, node: str = "tx_out") -> np.ndarray:
    """Ideal I/Q down-conversion of a TX RF node to complex baseband at ``fs_bb``.

    ``z = decimate(2·x·e^{−jω_LO t})``; the wanted sideband ``f_LO + f`` appears at ``+f``.
    """
    s = sim.signals[resolve_node(node)]
    fs_bb = float(sim.meta.get("ref_fs_hz", 0.0)) or s.fs / 200.0
    r = dsp.int_ratio(s.fs, fs_bb, "fs_rf/fs_bb")
    n = np.arange(s.data.size, dtype=np.int64)
    m = 2.0 * s.data * np.exp(-2j * np.pi * dsp.cycles(sim.meta["f_lo_hz"], s.fs, n, sim.meta["t_meas_s"]))
    return dsp.decimate(m.real, r) + 1j * dsp.decimate(m.imag, r)


def tx_evm(sim: SimResult, node: str = "tx_out") -> Evm:
    """EVM of a modulated TX run at ``node`` (last ``t_meas``) against ``meta["ref_bb"]``."""
    z = tx_downconvert(sim, node)
    ref = sim.meta["ref_bb"]
    n = int(round(sim.meta["t_meas_s"] * sim.meta["ref_fs_hz"]))
    return evm(z[-n:], ref[-n:])


def aclr_db(sig: Signal, t_meas_s: float, f_c_hz: float, bw_hz: float = 20.0e6) -> tuple[float, float]:
    """Adjacent-channel leakage ratio [dB]: channel power at ``f_c`` vs. the channels at ``f_c ± bw``.

    Returns ``(lower, upper)`` in dB (negative = adjacent below the channel).
    """
    f, p = psd(sig, t_meas_s)

    def pw(fc: float) -> float:
        m = (f >= fc - bw_hz / 2) & (f < fc + bw_hz / 2)
        return float(np.sum(p[m]))

    c = pw(f_c_hz)
    return float(units.db10(pw(f_c_hz - bw_hz) / c)), float(units.db10(pw(f_c_hz + bw_hz) / c))


def summary(sim: SimResult) -> dict[str, Any]:
    """Tone levels at every recorded node for the snapped stimulus frequencies (CLI output)."""
    t = float(sim.meta["t_meas_s"])
    out: dict[str, Any] = {}
    f_lo = float(sim.meta["f_lo_hz"])
    snapped = {k: v for k, v in sim.meta["snapped"].items() if k != "f_lo_hz"}
    for name in sim.signals:
        s = volts(sim, name)
        row: dict[str, float] = {}
        if not name.startswith("lo_"):
            for k, f in snapped.items():
                fr = f_lo + f if s.domain == "rf" else f
                if 0.0 <= fr < s.fs / 2.0:
                    row[k + "_dbv"] = tone_dbv(s, fr, t)
        row["rms_v"] = float(np.sqrt(np.mean(window(s, t) ** 2)))
        out[name] = row
    return out
