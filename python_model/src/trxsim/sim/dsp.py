"""DSP helpers of the simulator: coherent phases, digital filters, multirate (PLAN.md §8.1, §8.3).

Rules: no Python loops over samples; RF filters are second-order sections (``sosfilt``)
designed with ``bilinear_zpk`` and prewarping, then normalised numerically.
"""

from __future__ import annotations

import math
from fractions import Fraction

import numpy as np
from scipy import signal

from trxsim.analysis import filters
from trxsim.params.schema import LpfParams

#: Tolerance used to decide that a ratio is an integer.
_INT_TOL = 1e-6


def is_int(x: float, tol: float = _INT_TOL) -> bool:
    """True when ``x`` is within ``tol`` of an integer."""
    return abs(x - round(x)) < tol


def int_ratio(a: float, b: float, what: str) -> int:
    """``a/b`` as an int; ``ValueError`` when it is not an integer (e.g. ``fs_rf/fs_bb``)."""
    r = a / b
    if not is_int(r) or round(r) < 1:
        raise ValueError(f"{what} must be a positive integer, got {r:g}")
    return int(round(r))


def snap(f_hz: float, t_grid_s: float) -> float:
    """Round a frequency to the coherent grid: ``round(f·T)/T`` (PLAN.md §8.1)."""
    return round(f_hz * t_grid_s) / t_grid_s


# --- coherent phase ------------------------------------------------------------------------

def cycles(f_hz: float, fs_hz: float, n: np.ndarray, t_grid_s: float) -> np.ndarray:
    """Fractional cycles ``(f·n/fs) mod 1`` for integer sample indices ``n``.

    When ``f`` and ``fs`` are both on the grid ``1/T`` (``k = f·T`` and ``M = fs·T``
    integers) the result is exact: ``((k·n) mod M)/M`` in int64. Otherwise the float
    product is used.
    """
    k, m = f_hz * t_grid_s, fs_hz * t_grid_s
    if is_int(k) and is_int(m):
        ki, mi = int(round(k)), int(round(m))
        return np.mod(ki * n.astype(np.int64), mi) / mi
    return np.mod(n * (f_hz / fs_hz), 1.0)


def cos_tone(f_hz: float, fs_hz: float, n: np.ndarray, t_grid_s: float, phase_rad: float = 0.0) -> np.ndarray:
    """``cos(2π f n/fs + phase)`` with the exact coherent phase of :func:`cycles`."""
    return np.cos(2.0 * np.pi * cycles(f_hz, fs_hz, n, t_grid_s) + phase_rad)


def exp_tone(f_hz: float, fs_hz: float, n: np.ndarray, t_grid_s: float) -> np.ndarray:
    """``exp(j·2π f n/fs)`` with the exact coherent phase."""
    return np.exp(2j * np.pi * cycles(f_hz, fs_hz, n, t_grid_s))


# --- filter design -------------------------------------------------------------------------

def prewarp_hz(f_hz: float, fs_hz: float) -> float:
    """Analog frequency that the bilinear transform maps to ``f``: ``(fs/π)·tan(π f/fs)``."""
    if not 0.0 < f_hz < fs_hz / 2.0:
        raise ValueError(f"frequency {f_hz:g} Hz must be inside (0, fs/2 = {fs_hz / 2:g} Hz)")
    return fs_hz / math.pi * math.tan(math.pi * f_hz / fs_hz)


def sos_response(sos: np.ndarray, f_hz: float | np.ndarray, fs_hz: float) -> np.ndarray:
    """Complex response of a digital SOS cascade at ``f``: ``Π (b0+b1 z⁻¹+b2 z⁻²)/(1+a1 z⁻¹+a2 z⁻²)``."""
    f = np.atleast_1d(np.asarray(f_hz, dtype=float))
    zi = np.exp(-2j * np.pi * f / fs_hz)[:, None]
    num = sos[None, :, 0] + sos[None, :, 1] * zi + sos[None, :, 2] * zi * zi
    den = sos[None, :, 3] + sos[None, :, 4] * zi + sos[None, :, 5] * zi * zi
    return np.prod(num / den, axis=1)


def _bilinear_sos(z: np.ndarray, p: np.ndarray, k: float, fs_hz: float) -> np.ndarray:
    zd, pd, kd = signal.bilinear_zpk(z, p, k, fs_hz)
    return signal.zpk2sos(zd, pd, kd)


def _normalise(sos: np.ndarray, f_hz: float, fs_hz: float, gain: float) -> np.ndarray:
    """Scale the first section so that ``|H(f)| = gain`` (checked numerically)."""
    h = abs(sos_response(sos, f_hz, fs_hz)[0])
    out = sos.copy()
    out[0, :3] *= gain / h
    return out


def rf_bandpass_sos(f0_hz: float, q: float, order: int, fs_hz: float, gain: float = 1.0) -> np.ndarray:
    """Digital RLC bandpass ``H(s) = (ω0/Q)s/(s² + (ω0/Q)s + ω0²)`` (order 2, or 4 = two sections).

    Bilinear transform with **band-edge prewarping**: the two −3 dB edges of one section,
    ``f1,2 = f0·(sqrt(1 + 1/(4Q²)) ∓ 1/(2Q))``, are prewarped and the analog section is
    rebuilt with ``ω0'² = Ω1·Ω2`` and ``B' = Ω2 − Ω1``. So the digital section has the
    analog −3 dB bandwidth. ``|H(f0)|`` is then computed and normalised to ``gain``.
    """
    if order not in (2, 4):
        raise ValueError("RF bandpass order must be 2 or 4")
    a = 1.0 / (2.0 * q)
    f1 = f0_hz * (math.sqrt(1.0 + a * a) - a)
    f2 = f0_hz * (math.sqrt(1.0 + a * a) + a)
    w1 = 2.0 * math.pi * prewarp_hz(f1, fs_hz)
    w2 = 2.0 * math.pi * prewarp_hz(f2, fs_hz)
    w0 = math.sqrt(w1 * w2)
    bw = w2 - w1
    poles = np.roots([1.0, bw, w0 * w0])
    n = order // 2
    sos = _bilinear_sos(np.zeros(n), np.tile(poles, n), bw**n, fs_hz)
    return _normalise(sos, f0_hz, fs_hz, gain)


def lowpass1_sos(fc_hz: float, fs_hz: float) -> np.ndarray:
    """First-order lowpass ``ωc/(s + ωc)``, bilinear prewarped at ``fc`` (DC gain 1)."""
    wc = 2.0 * math.pi * prewarp_hz(fc_hz, fs_hz)
    return _bilinear_sos(np.zeros(0), np.array([-wc]), wc, fs_hz)


def highpass1_sos(fc_hz: float, fs_hz: float) -> np.ndarray:
    """First-order highpass ``s/(s + ωc)`` (AC coupling), bilinear prewarped at ``fc``."""
    wc = 2.0 * math.pi * prewarp_hz(fc_hz, fs_hz)
    return _bilinear_sos(np.zeros(1), np.array([-wc]), 1.0, fs_hz)


def lpf_sos(p: LpfParams, fs_hz: float) -> np.ndarray:
    """Channel LPF: the analog prototype of :func:`trxsim.analysis.filters.lpf_zpk`, prewarped at ``fc``.

    The prototype is frequency-scaled by ``ωc'/ωc`` (``ωc' = 2π·prewarp(fc)``) and mapped
    with ``bilinear_zpk``, so the digital response at ``fc`` equals the analog one and the
    DC gain is kept.
    """
    z, pl, k = filters.lpf_zpk(p)
    s = prewarp_hz(p.fc_hz, fs_hz) / p.fc_hz
    z, pl = z * s, pl * s
    k = k * s ** (len(pl) - len(z))
    return _bilinear_sos(z, pl, k, fs_hz)


def pinking_sos(fs_hz: float, f_lo_hz: float = 1.0e4, f_hi_hz: float = 1.0e8) -> np.ndarray:
    """Filter with a ``1/f`` power slope between ``f_lo`` and ``f_hi`` (flicker noise).

    One real pole per decade at ``f_lo·10^k`` and one zero half a decade above each pole
    (except the last), so the slope is −10 dB/dec in between and −20 dB/dec above ``f_hi``.
    ``f_hi`` is limited to 0.4·fs. Not normalised (see :func:`trxsim.sim.noise.flicker`).
    """
    f_hi = min(f_hi_hz, 0.4 * fs_hz)
    n_dec = max(int(math.floor(math.log10(f_hi / f_lo_hz) + 1e-9)), 0)
    fp = f_lo_hz * 10.0 ** np.arange(n_dec + 1)
    fz = fp[:-1] * math.sqrt(10.0)
    p = -2.0 * np.pi * fp
    z = -2.0 * np.pi * fz
    return _bilinear_sos(z, p, 1.0, fs_hz)


# --- multirate -------------------------------------------------------------------------------

def split_factor(r: int) -> tuple[int, ...]:
    """Split an integer rate factor in two stages ``(r1, r2)``, ``r1 ≤ r2`` (200 → (10, 20))."""
    if r <= 1:
        return ()
    r1 = max(d for d in range(1, int(math.isqrt(r)) + 1) if r % d == 0)
    return (r,) if r1 == 1 else (r1, r // r1)


def decimate(x: np.ndarray, r: int) -> np.ndarray:
    """Decimate by the integer ``r`` with ``resample_poly`` in two stages (zero-phase FIR)."""
    for s in split_factor(r):
        x = signal.resample_poly(x, 1, s)
    return x


def interpolate(x: np.ndarray, r: int) -> np.ndarray:
    """Interpolate by the integer ``r`` with ``resample_poly`` in two stages."""
    for s in split_factor(r)[::-1]:
        x = signal.resample_poly(x, s, 1)
    return x


def rate_fraction(fs_in_hz: float, fs_out_hz: float, max_den: int = 1000) -> Fraction:
    """``fs_out/fs_in`` as a fraction ``up/down`` (e.g. 240/160 = 3/2)."""
    fr = Fraction(fs_out_hz / fs_in_hz).limit_denominator(max_den)
    if abs(float(fr) - fs_out_hz / fs_in_hz) > 1e-9 * fs_out_hz / fs_in_hz:
        raise ValueError(f"rate ratio {fs_out_hz / fs_in_hz:g} is not a simple fraction")
    return fr


def resample(x: np.ndarray, fs_in_hz: float, fs_out_hz: float) -> np.ndarray:
    """Rational resampling ``fs_in → fs_out`` (``x[::d]`` for an integer down-ratio is not used here)."""
    fr = rate_fraction(fs_in_hz, fs_out_hz)
    if fr == 1:
        return x
    return signal.resample_poly(x, fr.numerator, fr.denominator)
