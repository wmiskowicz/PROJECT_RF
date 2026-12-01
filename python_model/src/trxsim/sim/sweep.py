"""Simulated sweeps: one behavioural run per X point → one measurement (PLAN.md §12.7, F7).

X is the same as for :func:`trxsim.analysis.sweep.analytic_sweep` (``"pin_dbm"``,
``"vga_code"`` or a parameter path). The measurements:

=================  ==================================================================
``rx_gain_db``     tone gain ``rx_in → adc_in`` at ``offset_hz`` (noise off)
``rx_im3_dbc``     two-tone IM3 at ``adc_in`` relative to the fundamentals (noise off),
                   tones at Δ1/Δ2 = ``offset_hz``/``offset2_hz``, Pin per tone
``rx_nf_db``       ``nf_sim`` (``ssb_folded``), one seed, at the VGA code
``tx_pout_dbm``    wanted sideband at ``tx_out`` for a DAC tone (noise off)
``tx_evm_pct``     waveform EVM at ``tx_out`` for a modulated DAC signal (real mixer:
                   ≈100 % by construction, see PLAN.md §15; ``quadrature=True`` for I/Q)
=================  ==================================================================
"""

from __future__ import annotations

import math
from typing import Callable, Iterable, Literal

import numpy as np

from trxsim import units
from trxsim.analysis.sweep import X_CODE, X_PIN, SweepResult, limit_lines, x_is_int, x_unit
from trxsim.params import paths
from trxsim.params.schema import ParamSet
from trxsim.sim import measure
from trxsim.sim.engine import run_rx, simulate_tx
from trxsim.sim.signal import RxStimulus, TxStimulus

SimMeasurement = Literal["rx_gain_db", "rx_im3_dbc", "rx_nf_db", "tx_pout_dbm", "tx_evm_pct"]
SIM_MEASUREMENTS: tuple[str, ...] = ("rx_gain_db", "rx_im3_dbc", "rx_nf_db", "tx_pout_dbm", "tx_evm_pct")
#: Requirement metric that a simulated measurement corresponds to (for the limit lines).
_REQ_METRIC = {"rx_gain_db": "rx.gain_db", "tx_pout_dbm": "tx.pout_dbm",
               "rx_nf_db": "rx.nf_selected_db_maxgain"}


def _quiet(ps: ParamSet) -> ParamSet:
    q = ps.model_copy(deep=True)
    q.sim.noise_enabled = False
    return q


def _measure(p: ParamSet, what: str, pin_dbm: float, code: int | None,
             offset_hz: float, offset2_hz: float, f_bb_hz: float, quadrature: bool) -> float:
    """One measurement at one operating point."""
    if what == "rx_gain_db":
        return measure.rx_tone_gain_db(p, pin_dbm, offset_hz, code=code)
    if what == "rx_im3_dbc":
        sim = run_rx(_quiet(p), RxStimulus(kind="two_tone", pin_dbm=pin_dbm, offset_hz=offset_hz,
                                           offset2_hz=offset2_hz, vga_code=code), probes={"adc_in"})
        s, t = sim.signals["adc_in"], sim.meta["t_meas_s"]
        f1, f2 = sim.meta["snapped"]["offset_hz"], sim.meta["snapped"]["offset2_hz"]
        a = math.hypot(abs(measure.tone_amp(s, f1, t)), abs(measure.tone_amp(s, f2, t)))
        i = math.hypot(abs(measure.tone_amp(s, 2 * f1 - f2, t)), abs(measure.tone_amp(s, 2 * f2 - f1, t)))
        return float(units.db20(max(i, 1e-300) / a))
    if what == "rx_nf_db":
        return measure.nf_sim(p, code=code, seeds=(1,)).nf_ssb_folded_db
    if what == "tx_pout_dbm":
        sim = simulate_tx(_quiet(p), TxStimulus(kind="tone", f_bb_hz=f_bb_hz), probes={"tx_out"},
                          quadrature=quadrature)
        return measure.tx_tones(sim).wanted_dbm
    if what == "tx_evm_pct":
        sim = simulate_tx(p, TxStimulus(kind="modulated"), probes={"tx_out"}, quadrature=quadrature)
        return measure.tx_evm(sim).evm_pct
    raise ValueError(f"unknown simulated measurement {what!r}; choose from {SIM_MEASUREMENTS}")


def sim_sweep(
    ps: ParamSet,
    x: str,
    values: Iterable[float],
    measurements: list[str],
    pin_dbm: float = -60.0,
    code: int | None = None,
    offset_hz: float = 1.0e6,
    offset2_hz: float = 4.0e6,
    f_bb_hz: float = 1.0e6,
    quadrature: bool = False,
    progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> SweepResult:
    """Run the behavioural simulator at each X point and collect the measurements.

    ``x == "pin_dbm"`` sets the RX Pin (per tone for ``rx_im3_dbc``); ``"vga_code"`` forces
    the code; a parameter path is set on a copy. ``cancel()`` is checked between runs.
    The result keys are the measurement names; limits come from the matching analytic
    requirement metrics.
    """
    for m in measurements:
        if m not in SIM_MEASUREMENTS:
            raise ValueError(f"unknown simulated measurement {m!r}; choose from {SIM_MEASUREMENTS}")
    xs = np.asarray(list(values), dtype=float)
    ys = {m: np.full(xs.size, math.nan) for m in measurements}
    errors: list[str] = []
    is_int = x_is_int(ps, x)
    if x not in (X_PIN, X_CODE):
        paths.get(ps, x)
    total, done = xs.size * len(measurements), 0
    for i, v in enumerate(xs):          # loop over sweep points (PLAN.md §0 rule 5)
        val = int(round(v)) if is_int else float(v)
        try:
            p = ps if x in (X_PIN, X_CODE) else paths.set_value(ps, x, val)
        except ValueError as e:
            errors.append(f"{x} = {val:g}: {e}".splitlines()[0])
            done += len(measurements)
            continue
        pin = float(val) if x == X_PIN else pin_dbm
        c = int(val) if x == X_CODE else code
        for m in measurements:
            if cancel is not None and cancel():
                errors.append(f"cancelled after {i} of {xs.size} points")
                return _result(x, xs, ys, measurements, errors)
            try:
                ys[m][i] = _measure(p, m, pin, c, offset_hz, offset2_hz, f_bb_hz, quadrature)
            except (ValueError, ZeroDivisionError) as e:
                errors.append(f"{m} at {x} = {val:g}: {e}".splitlines()[0])
            done += 1
            if progress is not None:
                progress(done, total)
    return _result(x, xs, ys, measurements, errors)


def _result(x: str, xs: np.ndarray, ys: dict[str, np.ndarray], measurements: list[str],
            errors: list[str]) -> SweepResult:
    lim = limit_lines([_REQ_METRIC[m] for m in measurements if m in _REQ_METRIC])
    limits = {m: lim[_REQ_METRIC[m]] for m in measurements if _REQ_METRIC.get(m) in lim}
    return SweepResult(x_name=x, x_unit=x_unit(x), x=xs, y=ys, limits=limits, errors=tuple(errors))
