"""Analog filter prototypes: channel LPF, RLC bandpass, AC coupling (PLAN.md §7.5).

All filters are returned as analog zero-pole-gain triples ``(z, p, k)`` in rad/s, so the
simulator can map the same prototypes to digital with ``bilinear_zpk``.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import ArrayLike
from scipy import signal

from trxsim.params.schema import AcParams, BpfParams, LpfParams

Zpk = tuple[np.ndarray, np.ndarray, float]


# --- generic -------------------------------------------------------------------------------

def response(zpk: Zpk, f_hz: ArrayLike) -> np.ndarray:
    """Complex frequency response ``H(j2πf)`` of an analog zpk."""
    z, p, k = zpk
    f = np.atleast_1d(np.asarray(f_hz, dtype=float))
    _, h = signal.freqs_zpk(z, p, k, worN=2.0 * np.pi * f)
    return h


def mag_db(zpk: Zpk, f_hz: ArrayLike) -> np.ndarray:
    """``20·log10|H(j2πf)|`` [dB]."""
    return 20.0 * np.log10(np.abs(response(zpk, f_hz)))


def group_delay(zpk: Zpk, f_hz: ArrayLike) -> np.ndarray:
    """Group delay [s], exact from the poles and zeros.

    ``τ(ω) = Σ_p −σ_p/(σ_p² + (ω−ω_p)²) − Σ_z −σ_z/(σ_z² + (ω−ω_z)²)`` with
    ``p = σ_p + jω_p``.
    """
    z, p, _ = zpk
    w = 2.0 * np.pi * np.atleast_1d(np.asarray(f_hz, dtype=float))[:, None]

    def term(r: np.ndarray) -> np.ndarray:
        if r.size == 0:
            return np.zeros(w.shape[0])
        s, wr = r.real[None, :], r.imag[None, :]
        den = s * s + (w - wr) ** 2
        # a root on the jω axis (σ = 0) adds no delay; avoid 0/0 at ω = ω_r
        q = np.divide(-s * np.ones_like(den), den, out=np.zeros_like(den), where=den > 0)
        return np.sum(q, axis=1)

    return term(np.asarray(p, dtype=complex)) - term(np.asarray(z, dtype=complex))


# --- LPF -----------------------------------------------------------------------------------

def lpf_zpk(p: LpfParams) -> Zpk:
    """Analog LPF prototype with 0 dB passband gain.

    ``butter`` and ``bessel`` (``norm="mag"``) have −3 dB at ``fc_hz``; ``cheby1`` has the
    ripple-band edge at ``fc_hz`` and its passband **peak** at 0 dB (scipy default; for an even
    order the DC gain is then −ripple_db).
    """
    wc = 2.0 * math.pi * p.fc_hz
    if p.type == "butter":
        z, pl, k = signal.butter(p.order, wc, analog=True, output="zpk")
    elif p.type == "bessel":
        z, pl, k = signal.bessel(p.order, wc, analog=True, output="zpk", norm="mag")
    else:
        z, pl, k = signal.cheby1(p.order, p.ripple_db, wc, analog=True, output="zpk")
    return np.asarray(z), np.asarray(pl), float(k)


def lpf_mag_db(p: LpfParams, f_hz: ArrayLike) -> np.ndarray:
    """LPF magnitude [dB]; 0 dB everywhere when the LPF is disabled."""
    f = np.atleast_1d(np.asarray(f_hz, dtype=float))
    if not p.enabled:
        return np.zeros_like(f)
    return mag_db(lpf_zpk(p), f)


def lpf_group_delay_s(p: LpfParams, f_hz: ArrayLike) -> np.ndarray:
    """LPF group delay [s]; 0 when disabled."""
    f = np.atleast_1d(np.asarray(f_hz, dtype=float))
    if not p.enabled:
        return np.zeros_like(f)
    return group_delay(lpf_zpk(p), f)


def lpf_gd_variation_s(p: LpfParams, f_hi_hz: float, f_lo_hz: float = 0.0, n: int = 401) -> float:
    """Group-delay variation ``max(τ) − min(τ)`` over ``f_lo … f_hi`` [s] (VGA-22)."""
    gd = lpf_group_delay_s(p, np.linspace(f_lo_hz, f_hi_hz, n))
    return float(gd.max() - gd.min())


# --- RLC bandpass --------------------------------------------------------------------------

def rlc_bandpass_zpk(f0_hz: float, q: float, order: int = 2) -> Zpk:
    """RLC bandpass ``H(s) = (ω0/Q)s / (s² + (ω0/Q)s + ω0²)``, unity gain at f0.

    ``order`` 2 = one section, 4 = two identical sections in cascade.
    """
    if order not in (2, 4):
        raise ValueError("RLC bandpass order must be 2 or 4")
    w0 = 2.0 * math.pi * f0_hz
    bw = w0 / q
    poles = np.roots([1.0, bw, w0 * w0])
    n = order // 2
    return np.zeros(n), np.tile(poles, n), bw**n


def rlc_bandpass_mag_db(f0_hz: float, q: float, order: int, f_hz: ArrayLike) -> np.ndarray:
    """Closed form ``|H| = (1 + Q²(f/f0 − f0/f)²)^(−order/4)`` in dB."""
    f = np.atleast_1d(np.asarray(f_hz, dtype=float))
    x = q * (f / f0_hz - f0_hz / f)
    return -(order / 2) * 10.0 * np.log10(1.0 + x * x)


def bpf_mag_db(p: BpfParams, f_hz: ArrayLike) -> np.ndarray:
    """TX BPF magnitude [dB] including ``loss_db``; 0 dB when disabled."""
    f = np.atleast_1d(np.asarray(f_hz, dtype=float))
    if not p.enabled:
        return np.zeros_like(f)
    return rlc_bandpass_mag_db(p.f0_hz, p.q_loaded, p.order, f) - p.loss_db


def bpf_attenuation_db(p: BpfParams, f_hz: float) -> float:
    """Attenuation at ``f_hz`` relative to f0 [dB, positive] (UMIX-12)."""
    return float(bpf_mag_db(p, [p.f0_hz])[0] - bpf_mag_db(p, [f_hz])[0])


# --- AC coupling ---------------------------------------------------------------------------

def ac_fc_hz(p: AcParams) -> float:
    """AC-coupling corner ``fc = 1/(2πRC)`` [Hz] (VGA-03); 0 when disabled."""
    if not p.enabled:
        return 0.0
    return 1.0 / (2.0 * math.pi * p.r_ohm * p.c_f)


def ac_zpk(p: AcParams) -> Zpk:
    """First-order HPF ``H(s) = s / (s + ωc)``."""
    return np.zeros(1), np.array([-2.0 * math.pi * ac_fc_hz(p)]), 1.0


def ac_mag_db(p: AcParams, f_hz: ArrayLike) -> np.ndarray:
    """AC-coupling magnitude [dB]; 0 dB when disabled."""
    f = np.atleast_1d(np.asarray(f_hz, dtype=float))
    if not p.enabled:
        return np.zeros_like(f)
    return mag_db(ac_zpk(p), f)
