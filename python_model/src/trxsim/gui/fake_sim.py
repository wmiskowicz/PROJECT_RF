"""Stand-in simulator for the GUI (PLAN.md §16). Imported only inside ``trxsim.gui``.

``run_rx`` / ``run_tx`` have the signatures of :mod:`trxsim.sim.engine` and return a
:class:`SimResult` with a signal at every requested node: two tones plus white noise, the
right ``fs``, ``domain`` and ``node``. The tone amplitudes follow the analytic level plan, so
the waveforms look plausible. For modulated stimuli ``meta["constellation"]`` (complex
symbols) and ``meta["evm_pct"]`` are filled, as a contract proposal for the real simulator.
"""

from __future__ import annotations

import time

import numpy as np

from trxsim.analysis.rx_cascade import rx_level_plan
from trxsim.analysis.tx_cascade import tx_budget
from trxsim.gui.nodes import NODE_DOMAIN
from trxsim.params.schema import ParamSet
from trxsim.sim.signal import (
    RX_NODES, TX_NODES, ProgressFn, RxStimulus, SimCancelled, SimResult, Signal, TxStimulus,
    resolve_node,
)

_MAX_SAMPLES = 2_000_000  # keep the stand-in light


def _fs(ps: ParamSet, node: str) -> float:
    dom = NODE_DOMAIN[node]
    if dom == "rf":
        return ps.sim.fs_rf_hz
    if node == "adc_out":
        return ps.rx.adc.fs_hz
    return ps.sim.fs_bb_hz


def _snap(f: float, t_meas: float) -> float:
    return round(f * t_meas) / t_meas


def _probes(nodes: tuple[str, ...], probes: set[str] | None) -> list[str]:
    if probes is None:
        return list(nodes)
    want = {resolve_node(p) for p in probes}
    return [n for n in nodes if n in want]


def _make(ps: ParamSet, node: str, amp: tuple[float, float], offsets: tuple[float, float],
          t_meas: float, rng: np.random.Generator) -> Signal:
    fs = _fs(ps, node)
    n = int(min(round(fs * t_meas), _MAX_SAMPLES))
    t = np.arange(n) / fs
    dom = NODE_DOMAIN[node]
    f_lo = ps.lo.f_hz
    if node in ("lo_rx", "lo_tx"):
        data = 0.5 * ps.lo.amp_vpp_diff * np.cos(2 * np.pi * f_lo * t)
        return Signal(data, fs, 0.0, "rf", node)
    carrier = f_lo if dom == "rf" else 0.0
    offs = offsets
    data = np.zeros(n)
    for a, o in zip(amp, offs):
        data += a * np.cos(2 * np.pi * (carrier + o) * t)
    sigma = 1e-3 * max(abs(amp[0]), 1e-6) + 2e-6
    data += sigma * rng.standard_normal(n)
    unit = "V"
    if node == "adc_out":
        unit = "code"
        full = 0.5 * ps.rx.adc.fs_vpp_diff
        data = np.round(data / full * (2 ** (ps.rx.adc.bits - 1)))
    return Signal(data, fs, 0.0, dom, node, unit)  # type: ignore[arg-type]


def _constellation(rng: np.random.Generator, kind: str) -> tuple[np.ndarray, float]:
    m = {"qpsk": 4, "qam16": 16, "qam64": 64}.get(kind, 16)
    k = int(np.sqrt(m))
    lv = np.arange(-(k - 1), k, 2)
    pts = (lv[None, :] + 1j * lv[:, None]).ravel()
    pts = pts / np.sqrt(np.mean(np.abs(pts) ** 2))
    sym = rng.choice(pts, 400)
    noise = 0.03 * (rng.standard_normal(400) + 1j * rng.standard_normal(400))
    rx = sym + noise
    evm = float(100 * np.sqrt(np.mean(np.abs(rx - sym) ** 2) / np.mean(np.abs(sym) ** 2)))
    return rx, evm


def _run(ps: ParamSet, mode: str, nodes: list[str], amps: dict[str, float], offsets: tuple[float, float],
         stim, progress: ProgressFn | None, extra_meta: dict) -> SimResult:
    t0 = time.perf_counter()
    seed = ps.sim.seed if stim.seed is None else stim.seed
    rng = np.random.default_rng(seed)
    t_meas = ps.sim.t_meas_s
    snapped = tuple(_snap(o, t_meas) for o in offsets)
    res = SimResult()
    for i, node in enumerate(nodes):
        if progress is not None and not progress(node, i / max(len(nodes), 1)):
            raise SimCancelled("cancelled")
        a = amps.get(node, 1e-3)
        res.signals[node] = _make(ps, node, (a, a), snapped, t_meas, rng)
    if progress is not None:
        progress("done", 1.0)
    res.meta = dict(
        mode=mode, snapped={"f1_hz": snapped[0], "f2_hz": snapped[1]}, run_time_s=time.perf_counter() - t0,
        seed=seed, t_settle_s=ps.sim.t_settle_s, t_meas_s=t_meas, fake=True,
        warnings=["FAKE SIMULATOR: the waveforms are synthetic (two tones + noise), not a simulation."],
    )
    res.meta.update(extra_meta)
    if getattr(stim, "kind", "") == "modulated":
        sym, evm = _constellation(rng, stim.modulation)
        res.meta["constellation"] = sym
        res.meta["evm_pct"] = evm
    return res


def run_rx(ps: ParamSet, stim: RxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult:
    """Fake RX run (same signature as ``trxsim.sim.engine.run_rx``)."""
    nodes = _probes(RX_NODES, probes)
    col = rx_level_plan(ps, [stim.pin_dbm], code=stim.vga_code, include_lpf_at_tone=False).columns[0]
    amps = {n.node: n.vpk for n in col.nodes}
    amps["adc_out"] = amps.get("adc_in", 0.1)
    offs2 = stim.offset2_hz if stim.kind == "two_tone" else stim.blocker_offset_hz \
        if stim.kind == "tone_plus_blocker" else 0.0
    if stim.kind == "noise_only":
        amps = {k: 0.0 for k in amps}
    return _run(ps, "rx", nodes, amps, (stim.offset_hz, offs2), stim, progress, {"vga_code": col.code})


def run_tx(ps: ParamSet, stim: TxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult:
    """Fake TX run (same signature as ``trxsim.sim.engine.run_tx``)."""
    nodes = _probes(TX_NODES, probes)
    b = tx_budget(ps)
    scale = 1.0
    if stim.amp_vpk is not None and b.v_dac_vpk > 0:
        scale = stim.amp_vpk / b.v_dac_vpk
    amps = {r.node: r.vpk * scale for r in b.rows}
    f2 = stim.f2_bb_hz if stim.kind == "two_tone" else 0.0
    return _run(ps, "tx", nodes, amps, (stim.f_bb_hz, f2), stim, progress, {})
