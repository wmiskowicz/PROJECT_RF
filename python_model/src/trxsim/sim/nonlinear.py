"""Memoryless nonlinearities: clamped cubic, Rapp AM/AM with AM/PM (PLAN.md §8.3).

Amplitudes are per-tone peak values [V pk diff] at the block input (or output where named).
"""

from __future__ import annotations

import math

import numpy as np
from scipy import signal
from scipy.fft import next_fast_len

from trxsim import units


def a3_from_iip3(a1: float, iip3_vpk: float) -> float:
    """Cubic coefficient for a given IIP3: ``a3 = −(4/3)·a1/A_iip3²`` (0 for an infinite IIP3)."""
    if not math.isfinite(iip3_vpk) or iip3_vpk <= 0.0:
        return 0.0
    return -(4.0 / 3.0) * a1 / (iip3_vpk * iip3_vpk)


def a2_from_iip2(a1: float, iip2_vpk: float) -> float:
    """Square-law coefficient for a given IIP2: ``a2 = a1/A_iip2`` (0 for an infinite IIP2)."""
    if not math.isfinite(iip2_vpk) or iip2_vpk <= 0.0:
        return 0.0
    return a1 / iip2_vpk


def iip3_from_op1db(op1db_out_vpk: float, gain: float) -> float:
    """Input IIP3 of a cubic stage specified by its output P1dB.

    ``A_ip1dB = op1db/G·10^(1/20)`` and ``A_iip3 = A_ip1dB·10^(9.64/20)``.
    """
    a_ip1 = op1db_out_vpk / gain * float(units.from_db20(1.0))
    return a_ip1 * float(units.from_db20(units.IP3_TO_P1DB_DB))


def clamp_level(a1: float, a3: float) -> float:
    """Input level where the cubic has its extremum: ``x_m = sqrt(a1/(3|a3|))`` (= A_iip3/2)."""
    return math.inf if a3 == 0.0 else math.sqrt(a1 / (3.0 * abs(a3)))


def clamped_cubic(x: np.ndarray, a1: float, a3: float = 0.0, a2: float = 0.0) -> np.ndarray:
    """``y = a1·x + a2·x² + a3·x³``; for ``|x| > x_m`` (``a3 < 0``) ``y`` is held at its value at ±x_m.

    With ``a3 = −(4/3)·a1/A_iip3²`` a tone of amplitude ``A`` gives the fundamental
    ``a1·A + (3/4)·a3·A³`` and the two-tone IM3 ``(3/4)·|a3|·A³``, which equals ``a1·A`` at
    ``A = A_iip3``. The clamp (no fold-back) starts at ``x_m = A_iip3/2``, above the 1 dB
    compression point ``A_iip3·10^(−9.64/20) = 0.33·A_iip3``.
    """
    if a3 < 0.0:
        xm = clamp_level(a1, a3)
        x = np.clip(x, -xm, xm)
    y = a1 * x
    if a3 != 0.0:
        y = y + a3 * x * x * x
    if a2 != 0.0:
        y = y + a2 * x * x
    return y


# --- Rapp ------------------------------------------------------------------------------------

def rapp_asat(op1db_out_vpk: float, p: float) -> float:
    """Saturation level ``A_sat`` of a Rapp curve with its 1 dB compression at the output ``op1db``.

    ``|y|/(G|x|) = (1 + r^(2p))^(−1/(2p)) = 10^(−1/20)`` with ``r = G|x|/A_sat`` gives
    ``r = (10^(p/10) − 1)^(1/(2p))``; at that point ``|y| = op1db`` so ``G|x| = op1db·10^(1/20)``
    and ``A_sat = op1db·10^(1/20)/r`` (closed form).
    """
    r = (10.0 ** (p / 10.0) - 1.0) ** (1.0 / (2.0 * p))
    return op1db_out_vpk * float(units.from_db20(1.0)) / r


def rapp_gain(env: np.ndarray, g: float, a_sat: float, p: float) -> np.ndarray:
    """Rapp gain factor ``G/(1 + (G·|x|/A_sat)^(2p))^(1/(2p))`` (so ``y = gain·x``)."""
    u = (g * np.abs(env) / a_sat) ** (2.0 * p)
    return g / (1.0 + u) ** (1.0 / (2.0 * p))


def rapp(x: np.ndarray, g: float, a_sat: float, p: float) -> np.ndarray:
    """Instantaneous Rapp curve ``y = G·x/(1 + |G·x/A_sat|^(2p))^(1/(2p))`` (baseband use)."""
    return rapp_gain(x, g, a_sat, p) * x


def analytic(x: np.ndarray) -> np.ndarray:
    """Analytic signal ``x + j·H{x}`` (FFT Hilbert transform, padded to a fast length)."""
    n = x.size
    return signal.hilbert(x, N=next_fast_len(n))[:n]


def rapp_passband(
    x: np.ndarray, g: float, a_sat: float, p: float,
    am_pm_deg_at_1db: float = 0.0, x_1db: float = math.inf,
) -> np.ndarray:
    """Rapp AM/AM (and AM/PM) applied to the **envelope** of a real passband signal.

    ``z = x + j·H{x}``, ``A = |z|``; ``y = Re{ z·G(A)·exp(j·k·(A/x_1dB)²) }`` with
    ``G(A)`` from :func:`rapp_gain` and ``k`` = AM/PM at the input 1 dB point [rad]. A CW tone
    of amplitude ``A`` leaves with amplitude ``A·G(A)``, so the 1 dB point is exactly the
    specified one (an instantaneous curve on the passband would compress less).
    """
    z = analytic(x)
    env = np.abs(z)
    zz = z * rapp_gain(env, g, a_sat, p)
    if am_pm_deg_at_1db != 0.0 and math.isfinite(x_1db):
        zz = zz * np.exp(1j * math.radians(am_pm_deg_at_1db) * (env / x_1db) ** 2)
    return zz.real
