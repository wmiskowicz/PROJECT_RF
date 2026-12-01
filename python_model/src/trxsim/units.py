"""Unit helpers and the signal conventions of the trxsim model.

Signal conventions (PLAN.md §2.1; the golden tests depend on them):

=====================  ====================================================================
Quantity               Convention
=====================  ====================================================================
On-chip signal         **differential peak voltage** ``V`` [V pk diff]. A waveform at a
                       differential node is the differential voltage.
50 Ω ports (I1, I10)   power in dBm into 50 Ω: ``P = Vpk² / (2·50)``.
RX input level         **pin voltage** of a matched 50 Ω port. ``Pin`` dBm →
                       ``Vpin_pk = sqrt(2·50·Pin_W)``. −82 dBm → 25.1 µV pk = 50 µVpp.
RX block gain          voltage gain, in situ (already loaded by the next block's specified
                       input). LNA: ``V_out,diff / V_pin``. Mixer: ``V_BB,diff / V_RF,diff``
                       (amplitude of the wanted tone).
Source noise (RX)      at the pin: ``S_src = k·T·R_s`` [V²/Hz] = 2.0e-19 V²/Hz
                       (0.447 nV/√Hz), ``T = 290 K``, ``R_s = 50 Ω``.
Block noise            input-referred **voltage density** ``v_n`` [V/√Hz, diff]. LNA:
                       ``v_n² = (F−1)·k·T·R_s``.
Nonlinearity           IIP3/IIP2/IP1dB as the **per-tone peak input amplitude** at the
                       block input [V pk diff]. LNA: given in dBm at 50 Ω, converted with
                       the pin rule. VGA/DRV/UMIX: given as output quantities (OIP3/OP1dB),
                       converted with ``A_in = A_out / G``.
TX levels              V pk diff up to the PA input. PA output in dBm into 50 Ω (SE).
                       PA gain = ``V_out,pk(50 Ω) / V_in,pk,diff``.
Mixer conversion       RX: ``y = 2·G_c·x·cos(ω_LO t)`` (then low-pass) gives amplitude
                       ``G_c·A`` for a tone of amplitude ``A``. TX: ``y = 2·G_c·x_bb·cos(ω_LO t)``
                       gives **each** sideband amplitude ``G_c·A`` (UMIX gain per sideband).
=====================  ====================================================================

Inside the engines everything is SI (V, Hz, W, F, Ω, s). Names carry the unit
(``gain_db``, ``f0_hz``, ``vn_nv_rthz``, ``iip3_vpk``, ``current_ma``). Convert only at the
YAML/GUI boundary, with the helpers below. All helpers accept floats or numpy arrays.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import ArrayLike

#: Boltzmann constant [J/K] (exact, SI 2019).
K_BOLTZMANN: float = 1.380649e-23
#: Reference temperature for noise figure [K].
T0_K: float = 290.0
#: Reference impedance of the 50 Ω ports [Ω].
Z0_OHM: float = 50.0
#: IIP3 − IP1dB of a cubic ``y = a1·x + a3·x³`` [dB]. With ``A_IIP3² = (4/3)·|a1/a3|`` and
#: ``A_1dB² = (4/3)·(1 − 10^(−1/20))·|a1/a3| = 0.145·|a1/a3|``:
#: ``10·log10(0.145 / (4/3)) = −9.64 dB``, so ``IP1dB = IIP3 − 9.64 dB``.
IP3_TO_P1DB_DB: float = 9.64


def _out(x: np.ndarray | float) -> float | np.ndarray:
    """Return a Python float for scalar results, an array otherwise."""
    a = np.asarray(x)
    return float(a) if a.ndim == 0 else a


# --- dB ----------------------------------------------------------------------------------

def db20(x: ArrayLike) -> float | np.ndarray:
    """Voltage ratio → dB: ``20·log10(x)``."""
    return _out(20.0 * np.log10(np.asarray(x, dtype=float)))


def db10(x: ArrayLike) -> float | np.ndarray:
    """Power ratio → dB: ``10·log10(x)``."""
    return _out(10.0 * np.log10(np.asarray(x, dtype=float)))


def from_db20(db: ArrayLike) -> float | np.ndarray:
    """dB → voltage ratio: ``10^(dB/20)``."""
    return _out(10.0 ** (np.asarray(db, dtype=float) / 20.0))


def from_db10(db: ArrayLike) -> float | np.ndarray:
    """dB → power ratio: ``10^(dB/10)``."""
    return _out(10.0 ** (np.asarray(db, dtype=float) / 10.0))


# --- power <-> voltage at a resistive port -----------------------------------------------

def dbm_to_w(p_dbm: ArrayLike) -> float | np.ndarray:
    """dBm → W: ``P = 1e-3·10^(dBm/10)``."""
    return _out(1e-3 * 10.0 ** (np.asarray(p_dbm, dtype=float) / 10.0))


def w_to_dbm(p_w: ArrayLike) -> float | np.ndarray:
    """W → dBm: ``10·log10(P / 1 mW)``."""
    return _out(10.0 * np.log10(np.asarray(p_w, dtype=float) / 1e-3))


def dbm_to_vpk(p_dbm: ArrayLike, r_ohm: float = Z0_OHM) -> float | np.ndarray:
    """Power in dBm into ``r_ohm`` → peak voltage: ``Vpk = sqrt(2·R·P_W)``.

    For the RX input this is the pin rule: −82 dBm → 25.1 µV pk.
    """
    return _out(np.sqrt(2.0 * r_ohm * np.asarray(dbm_to_w(p_dbm))))


def vpk_to_dbm(v_pk: ArrayLike, r_ohm: float = Z0_OHM) -> float | np.ndarray:
    """Peak voltage → power in dBm into ``r_ohm``: ``P = Vpk² / (2·R)``."""
    v = np.asarray(v_pk, dtype=float)
    return _out(w_to_dbm(v * v / (2.0 * r_ohm)))


# --- amplitude forms -----------------------------------------------------------------------

def vpk_to_vpp(v_pk: ArrayLike) -> float | np.ndarray:
    """Peak → peak-to-peak (sine): ``Vpp = 2·Vpk``."""
    return _out(2.0 * np.asarray(v_pk, dtype=float))


def vpp_to_vpk(v_pp: ArrayLike) -> float | np.ndarray:
    """Peak-to-peak → peak (sine): ``Vpk = Vpp/2``."""
    return _out(0.5 * np.asarray(v_pp, dtype=float))


def vrms_to_vpk(v_rms: ArrayLike) -> float | np.ndarray:
    """RMS → peak (sine): ``Vpk = sqrt(2)·Vrms``."""
    return _out(math.sqrt(2.0) * np.asarray(v_rms, dtype=float))


def vpk_to_vrms(v_pk: ArrayLike) -> float | np.ndarray:
    """Peak → RMS (sine): ``Vrms = Vpk/sqrt(2)``."""
    return _out(np.asarray(v_pk, dtype=float) / math.sqrt(2.0))


# --- noise -----------------------------------------------------------------------------------

def nv_to_v(v_nv: ArrayLike) -> float | np.ndarray:
    """nV/√Hz → V/√Hz."""
    return _out(1e-9 * np.asarray(v_nv, dtype=float))


def v_to_nv(v: ArrayLike) -> float | np.ndarray:
    """V/√Hz → nV/√Hz."""
    return _out(1e9 * np.asarray(v, dtype=float))


def kt_w_per_hz(temperature_k: float = T0_K) -> float:
    """Thermal noise power density ``k·T`` [W/Hz]."""
    return K_BOLTZMANN * temperature_k


def kt_dbm_per_hz(temperature_k: float = T0_K) -> float:
    """``10·log10(k·T / 1 mW)`` [dBm/Hz]; −173.98 dBm/Hz at 290 K."""
    return float(w_to_dbm(kt_w_per_hz(temperature_k)))


def source_noise_v2_hz(temperature_k: float = T0_K, r_ohm: float = Z0_OHM) -> float:
    """Source noise at the pin of a matched port: ``S_src = k·T·R_s`` [V²/Hz].

    2.0e-19 V²/Hz (0.447 nV/√Hz) for 290 K and 50 Ω. This is the open-circuit density
    ``4kTR`` divided by 4 (voltage divider of the matched port).
    """
    return K_BOLTZMANN * temperature_k * r_ohm


def nf_db_to_f(nf_db: ArrayLike) -> float | np.ndarray:
    """Noise figure [dB] → noise factor: ``F = 10^(NF/10)``."""
    return from_db10(nf_db)


def f_to_nf_db(f: ArrayLike) -> float | np.ndarray:
    """Noise factor → noise figure [dB]: ``NF = 10·log10(F)``."""
    return db10(f)


def lna_vn2_from_nf(nf_db: float, temperature_k: float = T0_K, r_s_ohm: float = Z0_OHM) -> float:
    """Input-referred voltage noise of a block given by NF: ``v_n² = (F−1)·k·T·R_s`` [V²/Hz]."""
    return (float(nf_db_to_f(nf_db)) - 1.0) * source_noise_v2_hz(temperature_k, r_s_ohm)


# --- engineering formatting ---------------------------------------------------------------

_PREFIXES = {-15: "f", -12: "p", -9: "n", -6: "µ", -3: "m", 0: "", 3: "k", 6: "M", 9: "G", 12: "T"}


def eng(value: float, unit: str = "", digits: int = 4) -> str:
    """Format a value with an SI prefix, e.g. ``eng(6e9, 'Hz') == '6 GHz'``."""
    if value == 0 or not math.isfinite(value):
        return f"{value:g} {unit}".strip()
    exp3 = int(math.floor(math.log10(abs(value)) / 3) * 3)
    exp3 = max(min(exp3, 12), -15)
    mant = value / 10.0**exp3
    return f"{mant:.{digits}g} {_PREFIXES[exp3]}{unit}".strip()
