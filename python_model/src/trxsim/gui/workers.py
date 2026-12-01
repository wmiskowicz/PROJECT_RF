"""Background simulation worker (QThread). The GUI thread never runs a simulation."""

from __future__ import annotations

import threading
import traceback
from dataclasses import dataclass

from PySide6.QtCore import QThread, Signal

from trxsim.gui import sim_backend
from trxsim.params.schema import ParamSet
from trxsim.sim.signal import RxStimulus, SimCancelled, SimResult, TxStimulus


@dataclass
class SimRequest:
    """Everything one run needs (the parameter set is a private copy)."""

    mode: str                       # "rx" or "tx"
    ps: ParamSet
    stim: RxStimulus | TxStimulus
    probes: set[str] | None         # None = every node


class SimWorker(QThread):
    """Runs ``run_rx`` / ``run_tx`` off the GUI thread.

    ``progress(block, fraction)`` is emitted once per block. :meth:`cancel` is honoured
    between blocks (the progress callback returns ``False``, the engine raises
    ``SimCancelled``).
    """

    progress = Signal(str, float)
    succeeded = Signal(object)      # SimResult
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self, request: SimRequest, parent=None) -> None:
        super().__init__(parent)
        self.request = request
        self._cancel = threading.Event()

    def cancel(self) -> None:
        """Ask the run to stop at the next block boundary."""
        self._cancel.set()

    def _cb(self, block: str, fraction: float) -> bool:
        self.progress.emit(block, float(fraction))
        return not self._cancel.is_set()

    def run(self) -> None:  # noqa: D401 - QThread entry point
        rq = self.request
        try:
            fn = sim_backend.run_rx if rq.mode == "rx" else sim_backend.run_tx
            res: SimResult = fn(rq.ps, rq.stim, rq.probes, self._cb)
        except SimCancelled:
            self.cancelled.emit()
            return
        except Exception as err:  # noqa: BLE001 - report every engine error to the user
            self.failed.emit(f"{type(err).__name__}: {err}\n{traceback.format_exc()}")
            return
        if self._cancel.is_set():
            self.cancelled.emit()
            return
        self.succeeded.emit(res)


class TaskWorker(QThread):
    """Runs ``fn(progress, cancel)`` off the GUI thread (sweeps, Monte Carlo, sensitivity).

    ``fn`` receives ``progress(done, total)`` and ``cancel() -> bool``; its return value is
    emitted with ``succeeded``. Exceptions are reported through ``failed``.
    """

    progress = Signal(int, int)
    succeeded = Signal(object)
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self, fn, parent=None) -> None:  # noqa: ANN001
        super().__init__(parent)
        self.fn = fn
        self._cancel = threading.Event()

    def cancel(self) -> None:
        """Ask the task to stop at its next check."""
        self._cancel.set()

    def is_cancelled(self) -> bool:
        """True after :meth:`cancel`."""
        return self._cancel.is_set()

    def run(self) -> None:  # noqa: D401 - QThread entry point
        try:
            res = self.fn(lambda d, t: self.progress.emit(int(d), int(t)), self._cancel.is_set)
        except Exception as err:  # noqa: BLE001
            self.failed.emit(f"{type(err).__name__}: {err}\n{traceback.format_exc()}")
            return
        if self._cancel.is_set():
            self.cancelled.emit()
        self.succeeded.emit(res)
