"""Stimulus generators (PLAN.md §8.4): tones, two-tone, tone + blocker, QAM (RRC), OFDM-like, noise.

Stimulus definitions (:class:`~trxsim.sim.signal.RxStimulus`, :class:`~trxsim.sim.signal.TxStimulus`)
live in the frozen ``sim/signal.py``; this module turns them into sample arrays.

Every frequency is snapped to the coherent grid ``1/t_meas`` (:func:`snap`).

Complex-envelope convention: a stimulus is described by ``z(t)`` with ``x(t) = Re{z(t)·e^{jωt}}``.
A tone of amplitude ``A`` has ``|z| = A``; a modulated signal of "peak-equivalent" level
``A`` has ``rms(|z|) = A``, so its real passband rms is ``A/√2`` (RX: ``A = Vpk(Pin)``, i.e.
``P = Vrms²/50`` at the pin; TX: ``A = √2·level_vrms``).
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy import signal

from trxsim import units
from trxsim.sim import dsp
from trxsim.sim.signal import RxStimulus, TxStimulus

snap = dsp.snap

#: OFDM-like numerology: 64-point FFT at 20 MS/s, 52 used subcarriers, CP 16 (PLAN.md §8.4).
OFDM_FS_HZ = 20.0e6
OFDM_NFFT = 64
OFDM_CP = 16
OFDM_USED = np.r_[-26:0, 1:27]
#: Subcarrier modulation of the OFDM-like stimulus.
OFDM_SUBCARRIER_MOD = "qam16"
#: RRC filter span (symbols on each side).
RRC_SPAN = 8


# --- constellations and pulse shaping ---------------------------------------------------------

def constellation(modulation: str) -> np.ndarray:
    """Unit-average-power constellation points of ``qpsk``, ``qam16`` or ``qam64``."""
    m = {"qpsk": 4, "qam16": 16, "qam64": 64}[modulation]
    k = int(round(math.sqrt(m)))
    lv = np.arange(-(k - 1), k, 2, dtype=float)
    pts = (lv[:, None] + 1j * lv[None, :]).ravel()
    return pts / math.sqrt(np.mean(np.abs(pts) ** 2))


def random_symbols(modulation: str, n: int, rng: np.random.Generator) -> np.ndarray:
    """``n`` random symbols of a constellation (unit average power)."""
    c = constellation(modulation)
    return c[rng.integers(0, c.size, n)]


def rrc_taps(alpha: float, sps: int, span: int = RRC_SPAN) -> np.ndarray:
    """Root-raised-cosine impulse response, ``2·span·sps + 1`` taps, unit energy.

    ``h(t) = [sin(π t(1−α)) + 4αt·cos(π t(1+α))] / [π t (1 − (4αt)²)]`` (t in symbols), with
    the limits at ``t = 0`` and ``t = ±1/(4α)``.
    """
    t = np.arange(-span * sps, span * sps + 1) / sps
    h = np.empty_like(t)
    a = alpha
    z = np.isclose(t, 0.0)
    s = np.isclose(np.abs(4.0 * a * t), 1.0) if a > 0 else np.zeros_like(t, dtype=bool)
    r = ~(z | s)
    tr = t[r]
    h[r] = (np.sin(np.pi * tr * (1 - a)) + 4 * a * tr * np.cos(np.pi * tr * (1 + a))) / (
        np.pi * tr * (1 - (4 * a * tr) ** 2))
    h[z] = 1.0 - a + 4.0 * a / np.pi
    if a > 0:
        h[s] = a / math.sqrt(2.0) * ((1 + 2 / np.pi) * math.sin(np.pi / (4 * a))
                                     + (1 - 2 / np.pi) * math.cos(np.pi / (4 * a)))
    return h / math.sqrt(np.sum(h * h))


def single_carrier(
    modulation: str, symbol_rate_hz: float, alpha: float, fs_hz: float, n: int,
    rng: np.random.Generator, n_symbols: int = 0,
) -> tuple[np.ndarray, dict[str, Any]]:
    """RRC-shaped single-carrier complex baseband, ``n`` samples at ``fs``, unit rms ``|z|``.

    Generated at ``sps = fs/Rs`` samples per symbol when that is an integer, else at 8 sps and
    resampled. ``n_symbols > 0`` repeats a block of that many symbols cyclically.
    Returns ``z`` and ``{"symbols", "sps", "symbol_rate_hz", "t_first_symbol_s"}``.
    """
    ratio = fs_hz / symbol_rate_hz
    sps = int(round(ratio)) if dsp.is_int(ratio) else 8
    fs_g = sps * symbol_rate_hz
    n_g = int(math.ceil(n * fs_g / fs_hz)) + 2
    n_sym = n_g // sps + 2 * RRC_SPAN + 2
    sym = random_symbols(modulation, n_symbols if n_symbols > 0 else n_sym, rng)
    if n_symbols > 0:
        sym = np.resize(sym, n_sym)
    up = np.zeros(n_sym * sps, dtype=complex)
    up[::sps] = sym
    h = rrc_taps(alpha, sps)
    z = signal.fftconvolve(up, h)                 # symbol k peaks at index k·sps + span·sps
    start = 2 * RRC_SPAN * sps                     # first sample with a full filter history
    z = z[start:start + n_g]
    if sps * symbol_rate_hz != fs_hz:
        z = dsp.resample(z, fs_g, fs_hz)
    z = z[:n]
    z = z / math.sqrt(np.mean(np.abs(z) ** 2))
    # symbol k is centred at sample (k·sps − RRC_SPAN·sps) of the fs_g grid
    return z, {"symbols": sym, "sps": sps, "symbol_rate_hz": symbol_rate_hz,
               "t_first_symbol_s": -RRC_SPAN / symbol_rate_hz}


def ofdm(fs_hz: float, n: int, rng: np.random.Generator, sub_mod: str = OFDM_SUBCARRIER_MOD) -> tuple[np.ndarray, dict[str, Any]]:
    """OFDM-like complex baseband: 64-FFT at 20 MS/s, 52 used subcarriers, CP 16, random QAM.

    Generated at 20 MS/s and resampled to ``fs`` (``fs/20 MHz`` must be a simple fraction).
    Unit rms ``|z|``. Returns ``z`` and ``{"symbols": (n_ofdm, 52) array, "fs_ofdm_hz"}``.
    """
    n20 = int(math.ceil(n * OFDM_FS_HZ / fs_hz)) + 2
    per = OFDM_NFFT + OFDM_CP
    n_ofdm = n20 // per + 1
    x = np.zeros((n_ofdm, OFDM_NFFT), dtype=complex)
    sym = random_symbols(sub_mod, n_ofdm * OFDM_USED.size, rng).reshape(n_ofdm, OFDM_USED.size)
    x[:, OFDM_USED % OFDM_NFFT] = sym
    t = np.fft.ifft(x, axis=1)
    t = np.concatenate([t[:, -OFDM_CP:], t], axis=1).ravel()
    z = dsp.resample(t, OFDM_FS_HZ, fs_hz)[:n]
    z = z / math.sqrt(np.mean(np.abs(z) ** 2))
    return z, {"symbols": sym, "fs_ofdm_hz": OFDM_FS_HZ}


def modulated_bb(stim: RxStimulus | TxStimulus, fs_hz: float, n: int, rng: np.random.Generator) -> tuple[np.ndarray, dict[str, Any]]:
    """Modulated complex baseband (centred at 0 Hz, unit rms ``|z|``) for a stimulus."""
    if stim.modulation == "ofdm":
        return ofdm(fs_hz, n, rng)
    return single_carrier(stim.modulation, stim.symbol_rate_hz, stim.rrc_alpha, fs_hz, n, rng, stim.n_symbols)


# --- RX ------------------------------------------------------------------------------------

def rx_rf(
    stim: RxStimulus, *, f_lo_hz: float, fs_rf_hz: float, fs_bb_hz: float, n_rf: np.ndarray,
    n_bb: np.ndarray, t_grid_s: float, z0_ohm: float, rng: np.random.Generator,
) -> tuple[np.ndarray, dict[str, float], dict[str, Any]]:
    """RX stimulus at the antenna pin (pin voltage, no noise) on the RF sample indices ``n_rf``.

    Tones: ``Vpk(Pin)·cos(2π(f_LO + Δ)t)`` with the exact coherent phase. Modulated: the complex
    envelope ``z`` (``rms|z| = Vpk(Pin)``) is made at ``fs_bb`` on the indices ``n_bb``,
    shifted by ``Δ``, interpolated to ``fs_rf`` and mixed up: ``Re{z·e^{jω_LO t}}``.
    Returns ``(x, snapped, ref)``; ``ref`` holds the reference envelope ``ref_bb`` (complex,
    at ``fs_bb`` on ``n_bb``, relative to the LO) and the symbols for EVM.
    """
    snapped: dict[str, float] = {}
    ref: dict[str, Any] = {}
    x = np.zeros(n_rf.size)

    def add_tone(name: str, p_dbm: float, off: float) -> None:
        nonlocal x
        f = snap(off, t_grid_s)
        snapped[name] = f
        x = x + float(units.dbm_to_vpk(p_dbm, z0_ohm)) * dsp.cos_tone(f_lo_hz + f, fs_rf_hz, n_rf, t_grid_s)

    if stim.kind == "tone":
        add_tone("offset_hz", stim.pin_dbm, stim.offset_hz)
    elif stim.kind == "two_tone":
        add_tone("offset_hz", stim.pin_dbm, stim.offset_hz)
        add_tone("offset2_hz", stim.pin_dbm, stim.offset2_hz)
    elif stim.kind == "tone_plus_blocker":
        add_tone("offset_hz", stim.pin_dbm, stim.offset_hz)
        add_tone("blocker_offset_hz", stim.blocker_dbm, stim.blocker_offset_hz)
    elif stim.kind == "modulated":
        f = snap(stim.offset_hz, t_grid_s)
        snapped["offset_hz"] = f
        z, info = modulated_bb(stim, fs_bb_hz, n_bb.size, rng)
        z = z * float(units.dbm_to_vpk(stim.pin_dbm, z0_ohm)) * dsp.exp_tone(f, fs_bb_hz, n_bb, t_grid_s)
        r = dsp.int_ratio(fs_rf_hz, fs_bb_hz, "fs_rf/fs_bb")
        zr = dsp.interpolate(z.real, r) + 1j * dsp.interpolate(z.imag, r)
        x = (zr * dsp.exp_tone(f_lo_hz, fs_rf_hz, n_rf, t_grid_s)).real
        ref = {"ref_bb": z, **info}
    elif stim.kind != "noise_only":
        raise ValueError(f"unknown RX stimulus kind {stim.kind!r}")
    return x, snapped, ref


# --- TX ------------------------------------------------------------------------------------

def tx_bb(
    stim: TxStimulus, *, v_nom_vpk: float, fs_hz: float, n: np.ndarray, t_grid_s: float,
    rng: np.random.Generator,
) -> tuple[np.ndarray, dict[str, float], dict[str, Any]]:
    """TX baseband complex envelope ``z`` at the DAC rate on the sample indices ``n``.

    The real DAC drive (one real up-mixer) is ``Re z``; an I/Q drive uses ``Re z`` and ``Im z``.
    ``tone``: ``A·e^{j2πf t}`` (``A = amp_vpk`` or the nominal level ``v_nom``); ``two_tone``:
    ``A`` per tone at ``f_bb`` and ``f2_bb``; ``modulated``: ``rms|z| = √2·level_vrms``
    (``level_vrms = None`` → ``v_nom/√2``), centred at ``f_bb``.
    """
    snapped: dict[str, float] = {}
    ref: dict[str, Any] = {}
    a = v_nom_vpk if stim.amp_vpk is None else stim.amp_vpk
    if stim.kind in ("tone", "two_tone"):
        f1 = snap(stim.f_bb_hz, t_grid_s)
        snapped["f_bb_hz"] = f1
        z = a * dsp.exp_tone(f1, fs_hz, n, t_grid_s)
        if stim.kind == "two_tone":
            f2 = snap(stim.f2_bb_hz, t_grid_s)
            snapped["f2_bb_hz"] = f2
            z = z + a * dsp.exp_tone(f2, fs_hz, n, t_grid_s)
    elif stim.kind == "modulated":
        lvl = v_nom_vpk if stim.level_vrms is None else float(units.vrms_to_vpk(stim.level_vrms))
        f1 = snap(stim.f_bb_hz, t_grid_s)
        snapped["f_bb_hz"] = f1
        zb, info = modulated_bb(stim, fs_hz, n.size, rng)
        z = lvl * zb * dsp.exp_tone(f1, fs_hz, n, t_grid_s)
        ref = dict(info)
    else:
        raise ValueError(f"unknown TX stimulus kind {stim.kind!r}")
    return z, snapped, ref
