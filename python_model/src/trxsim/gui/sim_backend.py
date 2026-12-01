"""The one place where the GUI picks the simulator (real or fake).

The GUI calls only :func:`run_rx` / :func:`run_tx` from here. They call the real
``trxsim.sim.engine`` functions. The fake simulator of :mod:`trxsim.gui.fake_sim` is opt-in:

- ``TRXSIM_FAKE_SIM=1`` in the environment, or
- ``FAKE_FALLBACK = True`` (off) and the real function raises ``NotImplementedError``.
"""

from __future__ import annotations

import os

from trxsim.gui import fake_sim
from trxsim.sim import engine
from trxsim.sim.signal import ProgressFn, RxStimulus, SimResult, TxStimulus

#: Use the fake simulator when the real one raises NotImplementedError.
FAKE_FALLBACK: bool = False


def fake_forced() -> bool:
    """True when ``TRXSIM_FAKE_SIM=1``."""
    return os.environ.get("TRXSIM_FAKE_SIM", "") == "1"


def run_rx(ps, stim: RxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult:
    """RX run: real simulator, fake if forced or not implemented yet."""
    if fake_forced():
        return fake_sim.run_rx(ps, stim, probes, progress)
    try:
        return engine.run_rx(ps, stim, probes, progress)
    except NotImplementedError:
        if not FAKE_FALLBACK:
            raise
        return fake_sim.run_rx(ps, stim, probes, progress)


def run_tx(ps, stim: TxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult:
    """TX run: real simulator, fake if forced or not implemented yet."""
    if fake_forced():
        return fake_sim.run_tx(ps, stim, probes, progress)
    try:
        return engine.run_tx(ps, stim, probes, progress)
    except NotImplementedError:
        if not FAKE_FALLBACK:
            raise
        return fake_sim.run_tx(ps, stim, probes, progress)
