"""Chain runner of the behavioural simulator (PLAN.md §8). Built in Phase 3 (sim-builder).

The signatures below are frozen (see :mod:`trxsim.sim.signal`). Until Phase 3 they raise
``NotImplementedError``; the GUI falls back to a fake result in that case.
"""

from __future__ import annotations

from trxsim.params.schema import ParamSet
from trxsim.sim.signal import ProgressFn, RxStimulus, SimResult, TxStimulus


def run_rx(ps: ParamSet, stim: RxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult:
    """Run the RX chain ``rx_in → … → adc_out``; record ``probes`` (all nodes if None)."""
    raise NotImplementedError("the RX simulator is built in Phase 3")


def run_tx(ps: ParamSet, stim: TxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult:
    """Run the TX chain ``dac_out → … → tx_out``; record ``probes`` (all nodes if None)."""
    raise NotImplementedError("the TX simulator is built in Phase 3")
