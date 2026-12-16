"""Chain runner of the behavioural simulator (PLAN.md §8).

``run_rx`` / ``run_tx`` keep the frozen signatures of :mod:`trxsim.sim.signal`.

Time base: the record covers ``0 … t_settle + t_meas``; measurements use only the last
``t_meas`` (:func:`trxsim.sim.measure.window`). Internally the RF part runs on a record
that is longer by a pad of ``n_pad_bb`` baseband samples at each end, so that the edge
transients of the multirate filters (``resample_poly`` pads with zeros) and of the FFT
Hilbert transform stay outside the recorded signals. Every recorded signal has
``t0 = 0``.

Coherence (PLAN.md §8.1): ``fs_rf/fs_bb`` must be an integer; the LO and every stimulus
frequency are snapped to ``1/t_meas``; ``t_settle`` is rounded up so that the ADC and DAC
sample grids line up with the record.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np

from trxsim import units
from trxsim.analysis.agc import select_code
from trxsim.params.schema import ParamSet, effective_set
from trxsim.sim import blocks, dsp, stimulus
from trxsim.sim.signal import (
    RX_NODES, TX_NODES, ProgressFn, RxStimulus, Signal, SimCancelled, SimResult, TxStimulus,
    resolve_node,
)

#: Minimum pad at each end of the internal record [baseband samples]. ``resample_poly``
#: filters reach 10 low-rate samples; the PA Hilbert transform and the RF filters settle
#: in a few ns.
MIN_PAD_BB = 40


@dataclass(frozen=True)
class Timing:
    """Sample counts of one run."""

    fs_rf: float
    fs_bb: float
    r_rf: int            # fs_rf / fs_bb
    t_meas: float        # snapped measurement window = coherent grid period
    n_settle_bb: int
    n_meas_bb: int
    n_pad_bb: int

    @property
    def n_bb(self) -> int:
        """Recorded baseband samples (settle + meas)."""
        return self.n_settle_bb + self.n_meas_bb

    @property
    def t_settle(self) -> float:
        """Snapped settle time [s]."""
        return self.n_settle_bb / self.fs_bb

    def rf_index(self) -> np.ndarray:
        """RF sample indices of the padded record (index 0 = t 0)."""
        p = self.n_pad_bb * self.r_rf
        return np.arange(-p, self.n_bb * self.r_rf + p, dtype=np.int64)

    def bb_index(self) -> np.ndarray:
        """Baseband sample indices of the padded record."""
        return np.arange(-self.n_pad_bb, self.n_bb + self.n_pad_bb, dtype=np.int64)

    def trim_rf(self, x: np.ndarray) -> np.ndarray:
        """Remove the pad from a padded RF array."""
        p = self.n_pad_bb * self.r_rf
        return x[p:x.size - p]


def _multiple(n: int, m: int) -> int:
    """Smallest multiple of ``m`` that is ≥ ``n``."""
    return int(math.ceil(n / m) * m)


def make_timing(ps: ParamSet, warnings: list[str], adc_fs_hz: float | None = None,
                dac_fs_hz: float | None = None) -> Timing:
    """Sample counts and coherence checks (PLAN.md §8.1).

    Raises ``ValueError`` when ``fs_rf/fs_bb`` is not an integer or ``t_meas`` does not fit the
    converter grid. ``t_settle`` is rounded up to the converter grid (warning).
    """
    s = ps.sim
    r = dsp.int_ratio(s.fs_rf_hz, s.fs_bb_hz, "fs_rf/fs_bb")
    n_meas = int(round(s.t_meas_s * s.fs_bb_hz))
    if n_meas < 16:
        raise ValueError("t_meas is shorter than 16 baseband samples")
    if not dsp.is_int(s.t_meas_s * s.fs_bb_hz):
        warnings.append(f"t_meas·fs_bb is not an integer; t_meas snapped to {n_meas / s.fs_bb_hz:g} s")
    t_meas = n_meas / s.fs_bb_hz
    mult = 1
    pad_mult = 1
    if adc_fs_hz is not None and dsp.is_int(s.fs_bb_hz / adc_fs_hz):
        mult = int(round(s.fs_bb_hz / adc_fs_hz))
    if dac_fs_hz is not None:
        fr = dsp.rate_fraction(dac_fs_hz, s.fs_bb_hz)
        mult = pad_mult = fr.numerator
    if n_meas % mult:
        raise ValueError(f"t_meas·fs_bb = {n_meas} must be a multiple of {mult} (converter rate ratio)")
    n_settle = _multiple(max(int(round(s.t_settle_s * s.fs_bb_hz)), 0), mult)
    if abs(n_settle / s.fs_bb_hz - s.t_settle_s) > 0.5 / s.fs_bb_hz:
        warnings.append(f"t_settle rounded to {n_settle / s.fs_bb_hz:g} s (converter sample grid)")
    return Timing(fs_rf=s.fs_rf_hz, fs_bb=s.fs_bb_hz, r_rf=r, t_meas=t_meas,
                  n_settle_bb=n_settle, n_meas_bb=n_meas, n_pad_bb=_multiple(MIN_PAD_BB, pad_mult))


def _probe_set(probes: set[str] | None, nodes: tuple[str, ...], warnings: list[str]) -> set[str]:
    if probes is None:
        return set(nodes)
    out = set()
    for p in probes:
        n = resolve_node(p)
        if n in nodes:
            out.add(n)
        else:
            warnings.append(f"probe {p!r} is not a node of this chain; ignored")
    return out


class _Runner:
    """Records probes and calls the progress callback."""

    def __init__(self, probes: set[str], progress: ProgressFn | None, n_steps: int) -> None:
        self.probes = probes
        self.progress = progress
        self.n_steps = n_steps
        self.k = 0
        self.signals: dict[str, Signal] = {}

    def step(self, block: str) -> None:
        self.k += 1
        if self.progress is not None and self.progress(block, min(self.k / self.n_steps, 1.0)) is False:
            raise SimCancelled(f"simulation cancelled at block {block!r}")

    def record(self, node: str, data: np.ndarray, fs: float, domain: str, unit: str = "V") -> None:
        if node in self.probes:
            self.signals[node] = Signal(data=np.ascontiguousarray(data), fs=fs, t0=0.0,
                                        domain=domain, node=node, unit=unit)  # type: ignore[arg-type]

    def record_sig(self, sig: Signal, trim: Timing | None = None) -> None:
        data = sig.data if trim is None else trim.trim_rf(sig.data)
        self.record(sig.node, data, sig.fs, sig.domain, sig.unit)


def _ctx(eff: ParamSet, tm: Timing, seed: int, warnings: list[str]) -> blocks.SimContext:
    return blocks.SimContext(
        ps=eff, fs_rf=tm.fs_rf, fs_bb=tm.fs_bb, r_rf=tm.r_rf, t_grid=tm.t_meas, n_pad_bb=tm.n_pad_bb,
        seed=seed, noise=eff.sim.noise_enabled, flicker=eff.sim.flicker_enabled, warnings=warnings,
    )


def _snapped_lo(eff: ParamSet, tm: Timing, warnings: list[str]) -> float:
    f_lo = dsp.snap(eff.lo.f_hz, tm.t_meas)
    if abs(f_lo - eff.lo.f_hz) > 1e-3:
        warnings.append(f"LO frequency snapped to {f_lo:.1f} Hz (grid 1/t_meas)")
    if 3.0 * f_lo >= tm.fs_rf / 2.0:
        warnings.append("fs_rf/2 is below 3·f_LO: LO harmonics alias")
    return f_lo


# =========================================================================================
# RX
# =========================================================================================

def run_rx(ps: ParamSet, stim: RxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult:
    """Run the RX chain ``rx_in → lna_out → dmix_out → vga_in → vga_out → adc_in → adc_out``.

    The source is the pin voltage of the matched port plus ``k·T·R_s`` noise. The VGA code
    is ``stim.vga_code`` or the manual/AGC code at ``stim.pin_dbm`` (budget gains, like the
    controller). ``probes=None`` records every RX node (incl. ``lo_rx``). ``adc_out`` is in
    codes; ``meta["adc_lsb_v"]`` converts to volts.
    """
    t_start = time.perf_counter()
    warnings: list[str] = []
    eff = effective_set(ps)
    tm = make_timing(eff, warnings, adc_fs_hz=eff.rx.adc.fs_hz)
    seed = eff.sim.seed if stim.seed is None else int(stim.seed)
    pr = _probe_set(probes, RX_NODES, warnings)
    run = _Runner(pr, progress, 8)
    ctx = _ctx(eff, tm, seed, warnings)
    f_lo = _snapped_lo(eff, tm, warnings)
    code = select_code(ps, stim.pin_dbm, stim.vga_code)

    n_rf = tm.rf_index()
    x_stim, snapped, ref = stimulus.rx_rf(
        stim, f_lo_hz=f_lo, fs_rf_hz=tm.fs_rf, fs_bb_hz=tm.fs_bb, n_rf=n_rf, n_bb=tm.bb_index(),
        t_grid_s=tm.t_meas, z0_ohm=eff.system.z0_ohm, rng=ctx.rng("symbols"))
    t0 = float(n_rf[0]) / tm.fs_rf
    x = blocks.source(x_stim, stim.include_source_noise and eff.sim.noise_enabled, ctx, t0)
    del x_stim
    run.record_sig(x, tm)
    run.step("source")

    ctx.lo = blocks.lo_waveform(eff.lo, ctx, n_rf)
    if "lo_rx" in pr:
        run.record("lo_rx", tm.trim_rf(ctx.lo.amp_vpk * ctx.lo.w), tm.fs_rf, "rf")
    run.step("lo")

    x = blocks.lna(x, eff.rx.lna, ctx)
    run.record_sig(x, tm)
    run.step("lna")

    g_lna = float(units.from_db20(eff.rx.lna.gain_db)) if eff.rx.lna.enabled else 1.0
    x = blocks.dmix(x, eff.rx.dmix, ctx, g_lna)
    ctx.lo = None                                   # release the RF arrays
    run.record_sig(x)
    run.step("dmix")

    x = blocks.ac_coupling(x, eff.rx.ac, ctx)
    run.record_sig(x)
    run.step("ac")
    x = blocks.vga(x, eff.rx.vga, ctx, code)
    run.record_sig(x)
    run.step("vga")
    x = blocks.lpf(x, eff.rx.lpf, ctx)
    run.record_sig(x)
    run.step("lpf")
    x = blocks.adc(x, eff.rx.adc, ctx)
    run.record_sig(x)
    run.step("adc")

    meta = {
        "mode": "rx", "kind": stim.kind, "snapped": {"f_lo_hz": f_lo, **snapped}, "vga_code": int(code),
        "run_time_s": 0.0, "seed": seed, "t_settle_s": tm.t_settle, "t_meas_s": tm.t_meas,
        "warnings": warnings, "f_lo_hz": f_lo, "pin_dbm": stim.pin_dbm,
        "adc_lsb_v": ctx.info.get("adc_lsb_v"), "adc_clip_samples": ctx.info.get("adc_clip_samples", 0),
        "vga_clip_samples": ctx.info.get("vga_clip_samples", 0),
    }
    if ref:
        rb = ref.pop("ref_bb", None)
        if rb is not None:
            meta["ref_bb"] = rb[tm.n_pad_bb:rb.size - tm.n_pad_bb]
            meta["ref_fs_hz"] = tm.fs_bb
        meta["ref"] = ref
    meta["run_time_s"] = time.perf_counter() - t_start
    return SimResult(signals=run.signals, meta=meta)


# =========================================================================================
# TX
# =========================================================================================

def run_tx(ps: ParamSet, stim: TxStimulus, probes: set[str] | None = None,
           progress: ProgressFn | None = None) -> SimResult:
    """Run the TX chain ``dac_out → umix_out → drv_in → pa_in → tx_out`` (one real up-mixer).

    A baseband tone at ``f`` leaves as the two sidebands ``f_LO ± f`` of ``G_c·A`` each plus the
    LO feedthrough. ``tx_out`` is the 50 Ω single-ended voltage. ``probes=None`` records
    every TX node (incl. ``lo_tx``).
    """
    return simulate_tx(ps, stim, probes, progress)


def simulate_tx(ps: ParamSet, stim: TxStimulus, probes: set[str] | None = None,
                progress: ProgressFn | None = None, *, quadrature: bool = False) -> SimResult:
    """TX run; :func:`run_tx` with an extra measurement switch.

    ``quadrature=True`` drives the up-mixer with an **ideal I/Q** pair (I = Re z, Q = Im z):
    only the sideband ``f_LO + f`` leaves, with the same per-sideband gain ``G_c``. The RF
    chain then sees one CW tone, which is the condition of the analytic OP1dB cascade and
    Pout (PLAN.md §7.4). With one real mixer (``False``, the chain of PLAN.md §2) the DRV
    and PA see two tones and compress earlier.
    """
    t_start = time.perf_counter()
    warnings: list[str] = []
    eff = effective_set(ps)
    dacp = eff.tx.dac
    tm = make_timing(eff, warnings, dac_fs_hz=dacp.fs_hz)
    seed = eff.sim.seed if stim.seed is None else int(stim.seed)
    pr = _probe_set(probes, TX_NODES, warnings)
    run = _Runner(pr, progress, 6)
    ctx = _ctx(eff, tm, seed, warnings)
    f_lo = _snapped_lo(eff, tm, warnings)

    # DAC sample grid of the padded record (pad and record are multiples of `up`)
    fr = dsp.rate_fraction(dacp.fs_hz, tm.fs_bb)
    up, down = fr.numerator, fr.denominator
    pad = tm.n_pad_bb
    n_dac = np.arange(-pad * down // up, (tm.n_bb + pad) * down // up, dtype=np.int64)
    v_nom = float(units.vrms_to_vpk(dacp.level_vrms_diff))
    z, snapped, ref = stimulus.tx_bb(stim, v_nom_vpk=v_nom, fs_hz=dacp.fs_hz, n=n_dac,
                                     t_grid_s=tm.t_meas, rng=ctx.rng("symbols"))
    xb = blocks.dac(z if quadrature else z.real, dacp, ctx, 0.0)
    if xb.size != tm.n_bb + 2 * pad:
        raise RuntimeError(f"internal: DAC output length {xb.size} != {tm.n_bb + 2 * pad}")
    if "dac_out" in pr:
        run.record("dac_out", np.real(xb)[pad:xb.size - pad], tm.fs_bb, "bb")
    run.step("dac")

    n_rf = tm.rf_index()
    ctx.lo = blocks.lo_waveform(eff.lo, ctx, n_rf, quadrature=quadrature)
    if "lo_tx" in pr:
        run.record("lo_tx", tm.trim_rf(ctx.lo.amp_vpk * ctx.lo.w), tm.fs_rf, "rf")
    run.step("lo")

    y = blocks.umix(xb, eff.tx.umix, ctx, v_nom)
    x = Signal(data=y, fs=tm.fs_rf, t0=float(n_rf[0]) / tm.fs_rf, domain="rf", node="umix_out")
    ctx.lo = None
    run.record_sig(x, tm)
    run.step("umix")

    x = blocks.bpf(x, eff.tx.bpf, ctx)
    run.record_sig(x, tm)
    run.step("bpf")

    g_umix = float(units.from_db20(eff.tx.umix.conv_gain_db)) if eff.tx.umix.enabled else 1.0
    l_bpf = float(units.from_db20(-eff.tx.bpf.loss_db)) if eff.tx.bpf.enabled else 1.0
    g_drv = float(units.from_db20(eff.tx.drv.gain_db)) if eff.tx.drv.enabled else 1.0
    x = blocks.drv(x, eff.tx.drv, ctx)
    run.record_sig(x, tm)
    run.step("drv")

    x = blocks.pa(x, eff.tx.pa, ctx, v_nom * g_umix * l_bpf * g_drv)
    run.record_sig(x, tm)
    run.step("pa")

    meta = {
        "mode": "tx", "kind": stim.kind, "snapped": {"f_lo_hz": f_lo, **snapped}, "vga_code": None,
        "run_time_s": 0.0, "seed": seed, "t_settle_s": tm.t_settle, "t_meas_s": tm.t_meas,
        "warnings": warnings, "f_lo_hz": f_lo, "quadrature": quadrature,
        "amp_vpk": v_nom if stim.amp_vpk is None else stim.amp_vpk, "v_dac_nom_vpk": v_nom,
    }
    if stim.kind == "modulated":
        zr = dsp.resample(z, dacp.fs_hz, tm.fs_bb)
        meta["ref_bb"] = zr[pad:zr.size - pad]
        meta["ref_fs_hz"] = tm.fs_bb
        meta["ref"] = ref
    meta["run_time_s"] = time.perf_counter() - t_start
    return SimResult(signals=run.signals, meta=meta)
