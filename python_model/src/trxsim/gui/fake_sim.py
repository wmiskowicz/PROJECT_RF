"""Opt-in stand-in simulator (``TRXSIM_FAKE_SIM=1``) for developing the GUI without the engine.

``run_rx`` / ``run_tx`` have the signatures of :mod:`trxsim.sim.engine` and follow its
contract: every signal holds the whole record (``t_settle + t_meas``, ``t0 = 0``), ``meta``
has ``snapped`` (``f_lo_hz`` + the stimulus keys), ``t_meas_s``, ``t_settle_s`` and, for
``adc_out``, codes with ``meta["adc_lsb_v"]``. Content: two tones plus white noise
(``kind == "tone"``: the second tone has amplitude 0). Imported only by ``sim_backend``.
"""

from __future__ import annotations

import time

import numpy as np

from trxsim.analysis.rx_cascade import rx_level_plan
from trxsim.analysis.tx_cascade import tx_budget
from trxsim.gui.nodes import NODE_DOMAIN
from trxsim.params.schema import ParamSet
from trxsim.sim.signal import (
    RX_NODES, TX_NODES, ProgressFn, RxStimulus, Signal, SimCancelled, SimResult, TxStimulus,
    resolve_node,
)

_MAX_SAMPLES = 2_000_000  # keep the stand-in light


def _fs(ps: ParamSet, node: str) -> float:
    if NODE_DOMAIN[node] == "rf":
        return ps.sim.fs_rf_hz
    return ps.rx.adc.fs_hz if node == "adc_out" else ps.sim.fs_bb_hz


def _snap(f: float, t_meas: float) -> float:
    return round(f * t_meas) / t_meas


def _probes(nodes: tuple[str, ...], probes: set[str] | None) -> list[str]:
    if probes is None:
        return list(nodes)
    want = {resolve_node(p) for p in probes}
    return [n for n in nodes if n in want]


def _make(ps: ParamSet, node: str, amp: tuple[float, float], offsets: tuple[float, float],
          f_lo: float, rng: np.random.Generator, lsb: float) -> Signal:
    fs = _fs(ps, node)
    t_rec = ps.sim.t_settle_s + ps.sim.t_meas_s
    n = int(min(round(fs * t_rec), _MAX_SAMPLES))
    t = np.arange(n) / fs - ps.sim.t_settle_s  # tones are phase-coherent at the window start
    dom = NODE_DOMAIN[node]
    if node in ("lo_rx", "lo_tx"):
        return Signal(0.5 * ps.lo.amp_vpp_diff * np.cos(2 * np.pi * f_lo * t), fs, 0.0, "rf", node)
    carrier = f_lo if dom == "rf" else 0.0
    data = np.zeros(n)
    for a, o in zip(amp, offsets):
        data += a * np.cos(2 * np.pi * (carrier + o) * t)
    data += (1e-3 * max(abs(amp[0]), 1e-6) + 2e-6) * rng.standard_normal(n)
    unit = "V"
    if node == "adc_out":
        unit = "code"
        data = np.round(data / lsb)
    return Signal(data, fs, 0.0, dom, node, unit)  # type: ignore[arg-type]


def _run(ps: ParamSet, mode: str, nodes: list[str], amps: dict[str, float], offsets: tuple[float, float],
         second: float, stim, progress: ProgressFn | None, snapped: dict[str, float],
         extra_meta: dict) -> SimResult:
    t0 = time.perf_counter()
    seed = ps.sim.seed if stim.seed is None else stim.seed
    rng = np.random.default_rng(seed)
    f_lo = _snap(ps.lo.f_hz, ps.sim.t_meas_s)
    lsb = ps.rx.adc.fs_vpp_diff / 2 ** ps.rx.adc.bits
    res = SimResult()
    for i, node in enumerate(nodes):
        if progress is not None and not progress(node, i / max(len(nodes), 1)):
            raise SimCancelled("cancelled")
        a = amps.get(node, 1e-3)
        res.signals[node] = _make(ps, node, (a, a * second), offsets, f_lo, rng, lsb)
    if progress is not None:
        progress("done", 1.0)
    res.meta = dict(
        mode=mode, kind=stim.kind, snapped={"f_lo_hz": f_lo, **snapped}, f_lo_hz=f_lo,
        run_time_s=time.perf_counter() - t0, seed=seed, t_settle_s=ps.sim.t_settle_s,
        t_meas_s=ps.sim.t_meas_s, fake=True, adc_lsb_v=lsb,
        warnings=["FAKE SIMULATOR: the waveforms are synthetic (two tones + noise), not a simulation."],
    )
    res.meta.update(extra_meta)
    return res


def run_rx(ps: ParamSet, stim: RxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult:
    """Fake RX run (same signature as ``trxsim.sim.engine.run_rx``)."""
    nodes = _probes(RX_NODES, probes)
    col = rx_level_plan(ps, [stim.pin_dbm], code=stim.vga_code, include_lpf_at_tone=False).columns[0]
    amps = {n.node: n.vpk for n in col.nodes}
    amps["adc_out"] = amps.get("adc_in", 0.1)
    tm = ps.sim.t_meas_s
    snapped = {"offset_hz": _snap(stim.offset_hz, tm)}
    offs2, second = 0.0, 0.0
    if stim.kind == "two_tone":
        offs2, second = _snap(stim.offset2_hz, tm), 1.0
        snapped["offset2_hz"] = offs2
    elif stim.kind == "tone_plus_blocker":
        offs2, second = _snap(stim.blocker_offset_hz, tm), 1.0
        snapped["blocker_offset_hz"] = offs2
    if stim.kind == "noise_only":
        amps = {k: 0.0 for k in amps}
    return _run(ps, "rx", nodes, amps, (snapped["offset_hz"], offs2), second, stim,
                progress, snapped, {"vga_code": col.code})


def run_tx(ps: ParamSet, stim: TxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult:
    """Fake TX run (same signature as ``trxsim.sim.engine.run_tx``)."""
    nodes = _probes(TX_NODES, probes)
    b = tx_budget(ps)
    scale = 1.0 if stim.amp_vpk is None or b.v_dac_vpk <= 0 else stim.amp_vpk / b.v_dac_vpk
    amps = {r.node: r.vpk * scale for r in b.rows}
    snapped = {"f_bb_hz": _snap(stim.f_bb_hz, ps.sim.t_meas_s)}
    f2, second = 0.0, 0.0
    if stim.kind == "two_tone":
        f2, second = _snap(stim.f2_bb_hz, ps.sim.t_meas_s), 1.0
        snapped["f2_bb_hz"] = f2
    return _run(ps, "tx", nodes, amps, (snapped["f_bb_hz"], f2), second, stim, progress, snapped, {})
