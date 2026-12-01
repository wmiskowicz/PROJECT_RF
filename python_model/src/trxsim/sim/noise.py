"""Noise generators: white, flicker (1/f), LO phase noise (PLAN.md §8.3).

Densities are one-sided voltage densities [V/√Hz]. A white sequence of density ``v_n`` at
the rate ``fs`` has ``σ = v_n·sqrt(fs/2)`` (its one-sided PSD ``2σ²/fs = v_n²`` is flat over
``0 … fs/2``).

Every noise source of a run draws from its own generator (``np.random.default_rng((seed,
index))``), so a source keeps its realisation when other sources are switched off. The
NF measurement relies on this (PLAN.md §8.5).
"""

from __future__ import annotations

import math

import numpy as np
from scipy import signal

from trxsim import units
from trxsim.sim import dsp

#: Fixed stream index of every random source (do not reorder: results depend on it).
STREAMS: dict[str, int] = {
    "source": 0, "lna": 1, "dmix": 2, "dmix_flicker": 3, "vga": 4, "vga_flicker": 5,
    "adc": 6, "pn_walk": 7, "pn_floor": 8, "symbols": 9,
}


def rng_for(seed: int, name: str) -> np.random.Generator:
    """Independent generator of the source ``name`` for a run seed."""
    return np.random.default_rng([int(seed), STREAMS[name]])


def white(rng: np.random.Generator, n: int, density_v_rthz: float, fs_hz: float) -> np.ndarray:
    """White Gaussian noise of one-sided density ``v_n``: ``σ = v_n·sqrt(fs/2)``."""
    if density_v_rthz <= 0.0 or n == 0:
        return np.zeros(n)
    return rng.standard_normal(n) * (density_v_rthz * math.sqrt(fs_hz / 2.0))


def flicker(
    rng: np.random.Generator, n: int, density_v_rthz: float, corner_hz: float, fs_hz: float,
    f_lo_hz: float = 1.0e4, f_hi_hz: float = 1.0e8,
) -> np.ndarray:
    """The 1/f part of a noise with white density ``v_n`` and flicker corner ``f_c``.

    White noise is shaped by :func:`trxsim.sim.dsp.pinking_sos` (one pole per decade
    10 kHz … 100 MHz) and scaled so that the 1/f density equals ``v_n`` at ``f_c``:
    ``S(f) ≈ v_n²·f_c/f``. The filter is warmed up for ``3/(2π·f_lo)`` before the output
    starts, so the slow sections are in steady state. Add it to the white part.
    """
    if density_v_rthz <= 0.0 or corner_hz <= 0.0 or n == 0:
        return np.zeros(n)
    sos = dsp.pinking_sos(fs_hz, f_lo_hz, f_hi_hz)
    h = abs(dsp.sos_response(sos, corner_hz, fs_hz)[0])
    n_warm = int(math.ceil(3.0 * fs_hz / (2.0 * math.pi * f_lo_hz)))
    w = rng.standard_normal(n + n_warm) * math.sqrt(fs_hz / 2.0)
    y = signal.sosfilt(sos, w)[n_warm:]
    return y * (density_v_rthz / h)


def phase_noise(
    rng_walk: np.random.Generator, rng_floor: np.random.Generator, n: int, fs_hz: float,
    l_dbc_hz: float, f_offset_hz: float = 1.0e6, floor_dbc_hz: float | None = None,
) -> np.ndarray:
    """LO phase φ(t) [rad]: Wiener process plus a white phase floor.

    Increments of variance ``c/fs`` with ``c = 4π²·Δf²·10^(L(Δf)/10)`` give
    ``L(f) = c/(4π²f²)`` (1/f² slope through the spec point). The floor ``L_floor`` is a
    white phase of variance ``10^(L_floor/10)·fs`` (one-sided ``S_φ = 2·L``).
    """
    c = 4.0 * math.pi**2 * f_offset_hz**2 * float(units.from_db10(l_dbc_hz))
    phi = np.cumsum(rng_walk.standard_normal(n) * math.sqrt(c / fs_hz))
    if floor_dbc_hz is not None:
        phi = phi + rng_floor.standard_normal(n) * math.sqrt(float(units.from_db10(floor_dbc_hz)) * fs_hz)
    return phi
