"""Frozen interface of the simulator: signals, results, stimuli, node names (PLAN.md §8).

FROZEN after the tag ``phase2-freeze`` (only the main session changes this file):
``Signal``, ``SimResult``, ``RxStimulus``, ``TxStimulus``, ``ProgressFn``, ``SimCancelled``,
``NODES``, ``INTERFACE_ALIASES`` and the signatures of ``run_rx`` / ``run_tx``, which are
implemented in :mod:`trxsim.sim.engine` and must keep exactly this form::

    run_rx(ps: ParamSet, stim: RxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult
    run_tx(ps: ParamSet, stim: TxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult

``probes=None`` records every node of the chain. ``progress(block, fraction)`` is called
once per block (``fraction`` in 0 … 1); when it returns ``False`` the run stops and raises
:class:`SimCancelled`. Signal generators for the stimuli live in ``sim/stimulus.py``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Literal

import numpy as np
from pydantic import BaseModel, ConfigDict

Domain = Literal["rf", "bb", "digital"]

#: Fixed node names (used by probes, YAML, CLI).
RX_NODES: tuple[str, ...] = ("rx_in", "lna_out", "dmix_out", "vga_in", "vga_out", "adc_in", "adc_out", "lo_rx")
TX_NODES: tuple[str, ...] = ("dac_out", "umix_out", "drv_in", "pa_in", "tx_out", "lo_tx")
NODES: tuple[str, ...] = RX_NODES + TX_NODES

#: Interface aliases I1 … I10.
INTERFACE_ALIASES: dict[str, str] = {
    "I1": "rx_in", "I2": "lna_out", "I3": "lo_rx", "I4": "vga_in", "I5": "adc_in",
    "I6": "dac_out", "I7": "lo_tx", "I8": "drv_in", "I9": "pa_in", "I10": "tx_out",
}


def resolve_node(name: str) -> str:
    """Node name for a node or an interface alias (``"I5"`` → ``"adc_in"``)."""
    n = INTERFACE_ALIASES.get(name, name)
    if n not in NODES:
        raise KeyError(f"unknown node {name!r}; nodes: {', '.join(NODES)}")
    return n


@dataclass
class Signal:
    """A sampled waveform at one node.

    ``data`` is float64: the differential voltage [V] (the 50 Ω SE voltage at ``tx_out``),
    or ADC codes when ``unit == "code"``. Sample ``i`` is at ``t0 + i/fs``. Each signal
    holds the **whole record** (``t_settle + t_meas``, ``t0 = 0``); measure only the last
    ``meta["t_meas_s"]`` (``measure.window``, ``measure.spectrum``).
    """

    data: np.ndarray
    fs: float
    t0: float
    domain: Domain
    node: str
    unit: str = "V"

    @property
    def t(self) -> np.ndarray:
        """Time axis [s]."""
        return self.t0 + np.arange(self.data.size) / self.fs

    @property
    def duration(self) -> float:
        """Length [s]."""
        return self.data.size / self.fs


@dataclass
class SimResult:
    """Result of one simulation run.

    ``meta`` holds at least: ``mode`` ("rx"/"tx"), ``snapped`` (dict of snapped stimulus
    frequencies [Hz]), ``vga_code`` (RX), ``run_time_s``, ``seed``, ``t_settle_s``,
    ``t_meas_s``, and ``warnings`` (list of str).

    ``snapped`` keys: always ``f_lo_hz``; RX adds ``offset_hz`` and, by stimulus kind,
    ``offset2_hz`` (two_tone) or ``blocker_offset_hz`` (tone_plus_blocker), all offsets from
    the LO; TX adds ``f_bb_hz`` and ``f2_bb_hz``. Also: ``f_lo_hz`` at top level and
    ``adc_lsb_v`` (RX). Modulated runs: ``ref_bb`` (complex reference envelope at
    ``ref_fs_hz``) and ``ref`` (dict with ``"symbols"``); EVM is computed on request with
    ``measure.tx_evm`` (no ``evm_pct`` / ``constellation`` keys).
    """

    signals: dict[str, Signal] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)


#: Progress callback: ``(block_name, fraction 0…1) -> keep_running``.
ProgressFn = Callable[[str, float], bool]


class SimCancelled(RuntimeError):
    """Raised by ``run_rx`` / ``run_tx`` when the progress callback returns ``False``."""


# =========================================================================================
# Stimuli (PLAN.md §8.4). Saved with the GUI session, not with the parameter set.
# =========================================================================================

class _Stim(BaseModel):
    """Fields common to RX and TX stimuli."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    modulation: Literal["qpsk", "qam16", "qam64", "ofdm"] = "qam16"
    symbol_rate_hz: float = 10.0e6      # single carrier, <= 16 MS/s
    rrc_alpha: float = 0.25
    n_symbols: int = 0                  # 0 = as many as fit in t_meas
    seed: int | None = None             # None = ps.sim.seed


class RxStimulus(_Stim):
    """RX stimulus at the antenna pin. Frequencies are offsets from the LO (snapped to 1/t_meas).

    - ``tone``: ``pin_dbm`` at ``offset_hz``.
    - ``two_tone``: ``pin_dbm`` per tone at ``offset_hz`` (Δ1) and ``offset2_hz`` (Δ2).
    - ``tone_plus_blocker``: wanted tone + blocker of ``blocker_dbm`` at ``blocker_offset_hz``
      (image test: ``blocker_offset_hz = −offset_hz``).
    - ``modulated``: single carrier (RRC) or OFDM-like at average power ``pin_dbm``,
      centred at ``offset_hz``.
    - ``noise_only``: no signal (NF measurement).
    """

    kind: Literal["tone", "two_tone", "tone_plus_blocker", "modulated", "noise_only"] = "tone"
    pin_dbm: float = -60.0
    offset_hz: float = 1.0e6
    offset2_hz: float = 4.0e6
    blocker_dbm: float = -40.0
    blocker_offset_hz: float = -1.0e6
    include_source_noise: bool = True
    vga_code: int | None = None         # None = the parameter set's manual/AGC code


class TxStimulus(_Stim):
    """TX baseband stimulus at the DAC output (differential peak volts).

    - ``tone``: ``amp_vpk`` at ``f_bb_hz`` (``amp_vpk=None`` = the nominal DAC level).
    - ``two_tone``: ``amp_vpk`` per tone at ``f_bb_hz`` and ``f2_bb_hz``.
    - ``modulated``: RMS level ``level_vrms`` (None = nominal DAC level), centred at ``f_bb_hz``.
    """

    kind: Literal["tone", "two_tone", "modulated"] = "tone"
    amp_vpk: float | None = None
    level_vrms: float | None = None
    f_bb_hz: float = 1.0e6
    f2_bb_hz: float = 1.5e6
