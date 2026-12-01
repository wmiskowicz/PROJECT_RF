"""Signal containers and node names of the simulator (PLAN.md §2, §8.2).

FROZEN after the tag ``phase2-freeze``: ``Signal``, ``SimResult``, ``NODES``,
``INTERFACE_ALIASES`` and the signatures of ``run_rx`` / ``run_tx`` (defined in
:mod:`trxsim.sim.engine`)::

    run_rx(ps: ParamSet, stim: RxStimulus, probes: set[str] | None = None) -> SimResult
    run_tx(ps: ParamSet, stim: TxStimulus, probes: set[str] | None = None) -> SimResult

``probes=None`` records every node of the chain.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

import numpy as np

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
    or ADC codes when ``unit == "code"``. Sample ``i`` is at ``t0 + i/fs``.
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
    """

    signals: dict[str, Signal] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)
