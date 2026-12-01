"""Command-line interface: ``trxsim budget`` (Phase 2) and ``trxsim sim`` (Phase 3).

::

    trxsim budget [--params file.yaml] [--pin -82] [--code N] [--json out.json] [--reqs file.yaml]
    trxsim sim --mode rx --stim tone --pin -60 --offset 1e6 --probe adc_in --probe lna_out --out out/run1
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from trxsim import __version__
from trxsim.analysis.budget import compute_budget
from trxsim.analysis.requirements import evaluate, load_requirements
from trxsim.analysis.results import BudgetResults, ReqResult
from trxsim.params import io


def _f(x: Any, fmt: str = ".2f") -> str:
    if x is None:
        return "-"
    if isinstance(x, tuple):
        return f"[{_f(x[0], 'g')}, {_f(x[1], 'g')}]"
    if isinstance(x, float) and not math.isfinite(x):
        return "inf" if x > 0 else "-inf"
    return format(x, fmt)


def _table(headers: list[str], rows: list[list[str]], title: str) -> str:
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    line = "  ".join(h.ljust(w) for h, w in zip(headers, widths))
    out = [title, "-" * len(title), line, "  ".join("-" * w for w in widths)]
    out += ["  ".join(c.ljust(w) for c, w in zip(r, widths)) for r in rows]
    return "\n".join(out) + "\n"


def format_requirements(rr: list[ReqResult]) -> str:
    """Plain-text requirement table."""
    rows = [[r.id, r.text[:52], _f(r.value, ".4g"), f"{r.op} {_f(r.limit, 'g')}", _f(r.margin, "+.3g"),
             r.unit, r.status.upper() if r.status == "not met" else r.status] for r in rr]
    n_bad = sum(r.status == "not met" for r in rr)
    return _table(["ID", "Requirement", "Value", "Limit", "Margin", "Unit", "Status"], rows,
                  f"Requirements ({len(rr)} checked, {n_bad} not met)")


def format_budget(res: BudgetResults) -> str:
    """Noise and linearity breakdowns, level plan, TX levels and power as text tables."""
    rx, tx = res.rx, res.tx
    parts = []
    for nb, label in ((rx.noise_maxgain, "max gain"), (rx.noise, f"Pin {rx.pin_dbm:g} dBm")):
        rows = [[c.block, _f(c.gain_before_db, ".1f"), _f(c.own_vn_nv_rthz, ".3g"), _f(c.pin_vn_nv_rthz, ".3f"),
                 _f(c.share_project_pct, ".1f"), _f(c.share_folded_pct, ".1f")] for c in nb.contributions]
        title = (f"RX noise, code {nb.code} ({label}, VGA {nb.vga_gain_db:g} dB): NF project {nb.nf_project_db:.2f} dB, "
                 f"ssb_folded {nb.nf_ssb_folded_db:.2f} dB, dsb {nb.nf_dsb_db:.2f} dB  [checks: {nb.convention}]")
        parts.append(_table(["Block", "G before dB", "own nV/rtHz", "pin nV/rtHz", "share proj %", "share fold %"],
                            rows, title))
    parts.append(
        f"Noise floor in {rx.noise_maxgain.noise_bw_hz / 1e6:g} MHz: {rx.noise_maxgain.noise_floor_dbm:.2f} dBm, "
        f"SNR at {res.rx.level_plan.columns[0].pin_dbm:g} dBm: {rx.snr_db_at_pin_min:.2f} dB, "
        f"sensitivity: {rx.sensitivity_dbm:.2f} dBm\n"
    )
    for lb, label in ((rx.linearity_mingain, "min gain"), (rx.linearity, f"Pin {rx.pin_dbm:g} dBm")):
        rows = [[a.block, _f(a.local_vpk, ".3g"), _f(b.local_vpk, ".3g"), _f(a.referred_dbm, ".2f"),
                 _f(a.share_pct, ".1f"), _f(b.referred_dbm, ".2f"), _f(b.share_pct, ".1f")]
                for a, b in zip(lb.iip3_contributions, lb.ip1db_contributions)]
        title = (f"RX linearity, code {lb.code} ({label}): IIP3 {_f(lb.iip3_dbm)} dBm, IP1dB {_f(lb.ip1db_dbm)} dBm, "
                 f"IIP2 {_f(lb.iip2_dbm)} dBm, ADC clip at Pin {_f(lb.adc_clip_pin_dbm)} dBm")
        parts.append(_table(["Block", "IIP3 local Vpk", "IP1dB local Vpk", "IIP3 pin dBm", "share %",
                             "IP1dB pin dBm", "share %"], rows, title))
    cols = rx.level_plan.columns
    nodes = [n.node for n in cols[0].nodes]
    rows = [[node] + [f"{1e3 * c.node(node).vpp:.4g} ({_f(c.node(node).headroom_db, '.1f')})" for c in cols]
            for node in nodes]
    rows.append(["VGA code"] + [f"{c.code} ({c.vga_gain_db:g} dB)" for c in cols])
    parts.append(_table(["Node"] + [f"{c.pin_dbm:g} dBm" for c in cols], rows,
                        "RX level plan: mVpp diff. (headroom dB)"))
    rows = [[r.node, _f(r.gain_db, ".1f"), _f(r.vpk, ".4g"), _f(r.dbm, ".2f"), _f(r.op1db_local_vpk, ".3g"),
             _f(r.backoff_db, ".1f")] for r in tx.rows]
    parts.append(_table(["Node", "Gain dB", "V pk", "dBm", "OP1dB V pk", "Back-off dB"], rows,
                        f"TX levels: Pout {tx.pout_dbm:.2f} dBm, chain OP1dB {_f(tx.op1db_dbm)} dBm, "
                        f"back-off {_f(tx.backoff_db)} dB"))
    rows = [[c.block, _f(c.referred_dbm, ".2f"), _f(c.share_pct, ".1f")] for c in tx.op1db_contributions]
    rows += [[f"{m.block} margin to PA", _f(m.margin_db, "+.2f"), ""] for m in tx.prepa_margins]
    parts.append(_table(["Stage", "OP1dB at antenna dBm", "share %"], rows, "TX OP1dB cascade"))
    parts.append(
        f"TX spurs: unwanted sideband {tx.unwanted_sideband_dbc:+.1f} dBc, LO feedthrough {_f(tx.lo_ft_dbm)} dBm, "
        f"BPF {tx.bpf_att_db_12g:.1f} dB @ 2·LO / {tx.bpf_att_db_18g:.1f} dB @ 3·LO; PAE {tx.pae_pct:.1f} %; "
        f"DAC peak {tx.dac_peak_vpk:.3f} V pk (headroom {tx.dac_peak_headroom_db:.1f} dB)\n"
    )
    lo = res.lo
    parts.append(
        f"LO: DCO code {lo.dco_code}, vtune {lo.vtune_v:.4f} V, f_res {lo.f_res_hz / 1e9:.6f} GHz, "
        f"phase error {lo.phase_rms_deg:.2f}° rms (EVM limit {lo.evm_limit_pct:.2f} %)\n"
    )
    parts.append(f"Power: RX {res.power.rx_mw:.1f} mW, TX {res.power.tx_mw:.1f} mW\n")
    for w in res.warnings:
        parts.append(f"WARNING: {w}\n")
    return "\n".join(parts)


def _json_default(o: Any) -> Any:
    if hasattr(o, "tolist"):
        return o.tolist()
    return str(o)


def _finite(o: Any) -> Any:
    """Replace ±inf / nan by ``None`` (standard JSON has no Infinity)."""
    if isinstance(o, float) and not math.isfinite(o):
        return None
    if isinstance(o, dict):
        return {k: _finite(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [_finite(v) for v in o]
    return o


def cmd_budget(args: argparse.Namespace) -> int:
    """``trxsim budget``: analytic budget and requirement table."""
    ps = io.load(args.params) if args.params else io.load_default()
    res = compute_budget(ps, pin_dbm=args.pin, code=args.code)
    reqs = load_requirements(args.reqs)
    rr = evaluate(ps, res, reqs)
    print(format_requirements(rr))
    print(format_budget(res))
    if args.json:
        out = Path(args.json)
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = {"version": __version__, "params": str(args.params or "default"),
                   "metrics": res.metrics(), "requirements": [r.to_dict() for r in rr],
                   "budget": res.to_dict()}
        out.write_text(json.dumps(_finite(payload), indent=2, default=_json_default, allow_nan=False),
                       encoding="utf-8")
        print(f"JSON written to {out}")
    return 0


def cmd_sim(args: argparse.Namespace) -> int:
    """``trxsim sim``: one behavioural run; writes ``waveforms.npz``, one spectrum PNG per probe and ``meta.json``."""
    from trxsim.sim import measure
    from trxsim.sim.engine import run_rx, run_tx
    from trxsim.sim.signal import RxStimulus, TxStimulus

    ps = io.load(args.params) if args.params else io.load_default()
    if args.no_noise:
        ps.sim.noise_enabled = False
    if args.seed is not None:
        ps.sim.seed = args.seed
    probes = set(args.probe) if args.probe else None
    if args.mode == "rx":
        kw: dict[str, Any] = dict(kind=args.stim, modulation=args.modulation, vga_code=args.code)
        for k, v in (("pin_dbm", args.pin), ("offset_hz", args.offset), ("offset2_hz", args.offset2),
                     ("blocker_dbm", args.blocker_dbm), ("blocker_offset_hz", args.blocker_offset)):
            if v is not None:
                kw[k] = v
        sim = run_rx(ps, RxStimulus(**kw), probes)
    else:
        kw = dict(kind=args.stim, modulation=args.modulation, amp_vpk=args.amp, level_vrms=args.level_vrms)
        for k, v in (("f_bb_hz", args.f_bb), ("f2_bb_hz", args.f2_bb)):
            if v is not None:
                kw[k] = v
        sim = run_tx(ps, TxStimulus(**kw), probes)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    arrays = {}
    for name, sig in sim.signals.items():
        arrays[name] = sig.data
        arrays[name + "_fs"] = np.array(sig.fs)
    np.savez_compressed(out / "waveforms.npz", **arrays)
    levels = measure.summary(sim)
    meta = {k: v for k, v in sim.meta.items() if k not in ("ref_bb", "ref")}
    meta.update(version=__version__, params=str(args.params or "default"), levels=levels,
                signals={n: {"fs": s.fs, "t0": s.t0, "domain": s.domain, "unit": s.unit, "n": int(s.data.size)}
                         for n, s in sim.signals.items()})
    (out / "meta.json").write_text(json.dumps(_finite(meta), indent=2, default=_json_default, allow_nan=False),
                                   encoding="utf-8")
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    t_meas = float(sim.meta["t_meas_s"])
    for name in sim.signals:
        sig = measure.volts(sim, name)
        unit = "dBm50" if name in ("rx_in", "tx_out") else "dBV"
        sp = measure.spectrum(sig, t_meas, "bh4", unit)  # type: ignore[arg-type]
        fig, ax = plt.subplots(figsize=(8, 4))
        ax.plot(sp.f_hz / 1e6, sp.value, lw=0.7)
        ax.set_xlabel("f [MHz]")
        ax.set_ylabel("dBm (50 Ω)" if unit == "dBm50" else "dBV pk")
        ax.set_title(f"{name}  (RBW {sp.rbw_hz / 1e3:.0f} kHz, last {t_meas * 1e6:g} µs)")
        ax.set_ylim(max(float(np.max(sp.value)) - 140.0, float(np.min(sp.value))), float(np.max(sp.value)) + 5.0)
        ax.grid(True, alpha=0.3)
        fig.tight_layout()
        fig.savefig(out / f"spectrum_{name}.png", dpi=110)
        plt.close(fig)

    print(f"trxsim sim: mode {sim.meta['mode']}, stimulus {sim.meta['kind']}, run time {sim.meta['run_time_s']:.3f} s")
    print(f"snapped: " + ", ".join(f"{k} = {v:.6g} Hz" for k, v in sim.meta["snapped"].items()))
    if sim.meta.get("vga_code") is not None:
        print(f"VGA code: {sim.meta['vga_code']}")
    keys = list(dict.fromkeys(k for row in levels.values() for k in row))
    rows = [[n] + [f"{row[k]:.4g}" if k in row else "-" for k in keys] for n, row in levels.items()]
    print(_table(["Node"] + keys, rows, "Levels (last t_meas)"))
    for w in sim.meta["warnings"]:
        print(f"WARNING: {w}")
    print(f"Results written to {out}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    """Argument parser with the sub-commands."""
    ap = argparse.ArgumentParser(prog="trxsim", description="6 GHz Wi-Fi TRX system model")
    ap.add_argument("--version", action="version", version=f"trxsim {__version__}")
    sub = ap.add_subparsers(dest="command", required=True)
    b = sub.add_parser("budget", help="analytic budget and requirement check")
    b.add_argument("--params", help="parameter YAML (default: bundled LaTeX v0.4 preset)")
    b.add_argument("--pin", type=float, default=None, help="RX input power [dBm] (default: rx_pin_min_dbm)")
    b.add_argument("--code", type=int, default=None, help="force the VGA code (default: AGC / manual)")
    b.add_argument("--json", help="also write the results to this JSON file")
    b.add_argument("--reqs", help="requirement YAML (default: bundled req_v0_4.yaml)")
    b.set_defaults(func=cmd_budget)

    m = sub.add_parser("sim", help="behavioural time-domain simulation (one run)")
    m.add_argument("--params", help="parameter YAML (default: bundled LaTeX v0.4 preset)")
    m.add_argument("--mode", choices=["rx", "tx"], default="rx")
    m.add_argument("--stim", default="tone",
                   choices=["tone", "two_tone", "tone_plus_blocker", "modulated", "noise_only"])
    m.add_argument("--modulation", default="qam16", choices=["qpsk", "qam16", "qam64", "ofdm"])
    m.add_argument("--pin", type=float, help="RX input power per tone [dBm]")
    m.add_argument("--offset", type=float, help="RX tone offset from the LO [Hz]")
    m.add_argument("--offset2", type=float, help="RX second tone offset [Hz]")
    m.add_argument("--blocker-dbm", type=float, dest="blocker_dbm")
    m.add_argument("--blocker-offset", type=float, dest="blocker_offset")
    m.add_argument("--code", type=int, help="force the VGA code")
    m.add_argument("--amp", type=float, help="TX tone amplitude at the DAC [V pk] (default nominal)")
    m.add_argument("--level-vrms", type=float, dest="level_vrms", help="TX modulated level [V rms]")
    m.add_argument("--f-bb", type=float, dest="f_bb", help="TX baseband frequency [Hz]")
    m.add_argument("--f2-bb", type=float, dest="f2_bb", help="TX second baseband tone [Hz]")
    m.add_argument("--seed", type=int)
    m.add_argument("--no-noise", action="store_true", dest="no_noise")
    m.add_argument("--probe", action="append", help="node or I1..I10 (repeatable; default all)")
    m.add_argument("--out", default="out/run1", help="output folder")
    m.set_defaults(func=cmd_sim)
    return ap


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    for stream in (sys.stdout, sys.stderr):  # Windows consoles: never fail on "°", "·"
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except (io.ParamsError, ValueError, KeyError, FileNotFoundError) as err:
        print(f"trxsim: error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
