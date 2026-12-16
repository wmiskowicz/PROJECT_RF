"""Command-line interface (Phases 2, 3 and 5).

::

    trxsim budget [--params file.yaml] [--pin -82] [--code N] [--json out.json] [--reqs file.yaml]
    trxsim sim --mode rx --stim tone --pin -60 --offset 1e6 --probe adc_in --probe lna_out --out out/run1
    trxsim sweep --x rx.dmix.iip3_vpk --start 0.4 --stop 1.0 --points 7 --y rx.iip3_dbm_mingain [--csv s.csv]
    trxsim sweep --x pin_dbm --start -80 --stop -30 --points 6 --sim rx_gain_db
    trxsim tones [--mode rx] --f1 3e6 --f2 4e6
    trxsim tornado --metric rx.iip3_dbm_mingain [--top 15]
    trxsim mc [--n 2000] [--dist uniform] [--seed 1]
    trxsim iface
    trxsim compare a.yaml [b.yaml] [--changelog out.tex]
    trxsim export [--measured m.yaml] [--latex out.tex] [--html out.html]
    trxsim import-csv measured.csv --out set.yaml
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


# =========================================================================================
# Phase 5 commands
# =========================================================================================

def _load(path: str | None) -> Any:
    return io.load(path) if path else io.load_default()


def _write(path: str, text: str) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    print(f"written to {p}")


def cmd_sweep(args: argparse.Namespace) -> int:
    """``trxsim sweep``: analytic (``--y``) or simulated (``--sim``) sweep over one X."""
    from trxsim.analysis import sweep as asw

    ps = _load(args.params)
    vals = asw.sweep_points(args.start, args.stop, args.points, "log" if args.log else "lin",
                            asw.x_is_int(ps, args.x))
    if args.sim:
        from trxsim.sim.sweep import sim_sweep
        kw: dict[str, Any] = {"quadrature": args.quadrature}
        if args.offset is not None:
            kw["offset_hz"] = args.offset
        if args.offset2 is not None:
            kw["offset2_hz"] = args.offset2
        res = sim_sweep(ps, args.x, vals, args.sim, pin_dbm=args.pin if args.pin is not None else -60.0,
                        code=args.code, **kw)
    else:
        if not args.y:
            raise ValueError("give at least one --y metric (or --sim measurement)")
        res = asw.analytic_sweep(ps, args.x, vals, args.y, pin_dbm=args.pin, code=args.code)
    keys = list(res.y)
    rows = [[_f(float(x), ".6g")] + [_f(float(res.y[k][i]), ".4g") for k in keys] for i, x in enumerate(res.x)]
    print(_table([f"{res.x_name} [{res.x_unit}]" if res.x_unit else res.x_name, *keys], rows, "Sweep"))
    for k, lines in res.limits.items():
        print(f"limit {k}: " + ", ".join(f"{ln.req_id} {ln.op} {_f(ln.limit, 'g')}" for ln in lines))
    for e in res.errors:
        print(f"WARNING: {e}")
    for n in res.notes:
        print(f"NOTE: {n}")
    if args.csv:
        _write(args.csv, res.to_csv())
    return 0


def cmd_tones(args: argparse.Namespace) -> int:
    """``trxsim tones``: two-tone product map and collision check (F8)."""
    from trxsim.analysis import tone_plan as tp

    ps = _load(args.params)
    plan = (tp.rx_tone_plan(ps, args.f1, args.f2, args.t_meas) if args.mode == "rx"
            else tp.tx_tone_plan(ps, args.f1, args.f2, args.t_meas))
    rows = [[p.name, _f(p.f_hz / 1e6, ".6g"), p.kind, p.domain] for p in plan.products]
    print(_table(["Product", "f [MHz]", "Kind", "Domain"], rows, f"Tone plan ({args.mode.upper()}, bin {plan.bin_hz:g} Hz)"))
    for fl in plan.flags:
        print(f"FLAG {fl.kind}: {fl.message}")
    print("no collisions" if plan.ok else f"{len(plan.flags)} flag(s)")
    return 0 if plan.ok else 1


def cmd_tornado(args: argparse.Namespace) -> int:
    """``trxsim tornado``: sensitivity of metrics to every parameter (F10)."""
    from trxsim.analysis.sensitivity import tornado

    rows = tornado(_load(args.params), args.metric)
    out = [[r.metric, r.param, _f(r.step, ".3g"), _f(r.low, ".4g"), _f(r.high, ".4g"), _f(r.delta, "+.3g")]
           for r in rows[: args.top]]
    print(_table(["Metric", "Parameter", "± step", "Low", "High", "Δ"], out, f"Tornado (top {args.top})"))
    return 0


def cmd_mc(args: argparse.Namespace) -> int:
    """``trxsim mc``: tolerance Monte Carlo and yield (F10)."""
    from trxsim.analysis import montecarlo

    r = montecarlo.run(_load(args.params), n=args.n, distribution=args.dist, seed=args.seed)
    print(f"Monte Carlo: {r.n} runs, {r.distribution}, seed {r.seed}, {len(r.varied)} toleranced parameters")
    rows = [[k, _f(100 * v, ".1f")] for k, v in sorted(r.yield_by_req.items(), key=lambda kv: kv[1])]
    print(_table(["Requirement", "Yield [%]"], rows, f"Yield (all requirements: {100 * r.yield_all:.1f} %)"))
    for m in args.metric or []:
        s = r.samples.get(m)
        if s is not None:
            print(f"{m}: mean {np.mean(s):.4g}, std {np.std(s):.3g}, min {np.min(s):.4g}, max {np.max(s):.4g}")
    return 0


def cmd_iface(args: argparse.Namespace) -> int:
    """``trxsim iface``: interface contract check I1…I10 (F12)."""
    from trxsim.analysis.interfaces import check_interfaces

    rows = []
    for r in check_interfaces(_load(args.params)):
        for i, c in enumerate(r.checks):
            rows.append([r.iface if i == 0 else "", f"{r.driver} → {r.receiver}" if i == 0 else "",
                         c.status.upper() if c.status == "warn" else c.status, c.message])
    print(_table(["I/F", "Driver → receiver", "Status", "Check"], rows, "Interface contracts (warnings only)"))
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    """``trxsim compare A B``: parameter diff, requirement changes and ``\\change{}`` lines (F9)."""
    from trxsim.report.latex_export import changelog

    a, b = io.load(args.a), io.load(args.b) if args.b else io.load_default()
    d = io.diff(a, b)
    print(_table(["Path", "A", "B"], [[p, str(x), str(y)] for p, x, y in d], f"Differences ({len(d)})"))
    ra = {r.id: r for r in evaluate(a, compute_budget(a))}
    rb = {r.id: r for r in evaluate(b, compute_budget(b))}
    rows = [[k, _f(ra[k].value, ".4g"), _f(rb[k].value, ".4g"), ra[k].status, rb[k].status]
            for k in ra if (ra[k].status != rb[k].status or ra[k].value != rb[k].value)]
    print(_table(["Requirement", "A", "B", "Status A", "Status B"], rows, "Requirement changes"))
    text = changelog(d, date=args.date, reason=args.reason or "")
    print(text)
    if args.changelog:
        _write(args.changelog, text)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    """``trxsim export``: LaTeX tables and/or the HTML report (F11)."""
    from trxsim.report import html_report, latex_export as lx

    ps = _load(args.params)
    meas = io.load(args.measured) if args.measured else None
    if not (args.latex or args.html):
        raise ValueError("give --latex and/or --html")
    if args.latex:
        _write(args.latex, lx.full_export(ps, meas, __version__))
    if args.html:
        p = html_report.write(args.html, meas or ps)
        print(f"written to {p}")
    return 0


def cmd_import_csv(args: argparse.Namespace) -> int:
    """``trxsim import-csv``: measured block values from a CSV into a parameter YAML."""
    ps = _load(args.params)
    new, msgs = io.import_measured_csv(ps, Path(args.csv), set_source=not args.keep_source)
    for m in msgs:
        print(m)
    io.save(new, args.out)
    print(f"written to {args.out}")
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

    def params(p: argparse.ArgumentParser) -> None:
        p.add_argument("--params", help="parameter YAML (default: bundled LaTeX v0.4 preset)")

    s = sub.add_parser("sweep", help="sweep one X (parameter path, pin_dbm or vga_code)")
    params(s)
    s.add_argument("--x", required=True, help="pin_dbm, vga_code or a parameter path (rx.dmix.iip3_vpk)")
    s.add_argument("--start", type=float, required=True)
    s.add_argument("--stop", type=float, required=True)
    s.add_argument("--points", type=int, default=11)
    s.add_argument("--log", action="store_true", help="logarithmic spacing")
    s.add_argument("--y", action="append", help="analytic metric (repeatable), e.g. rx.iip3_dbm_mingain")
    s.add_argument("--sim", action="append", help="simulated measurement (repeatable): rx_gain_db, rx_im3_dbc, "
                                                  "rx_nf_db, tx_pout_dbm, tx_evm_pct")
    s.add_argument("--pin", type=float, help="operating Pin [dBm]")
    s.add_argument("--code", type=int, help="force the VGA code")
    s.add_argument("--offset", type=float, help="simulated RX tone offset Δ1 [Hz] (default 3e6)")
    s.add_argument("--offset2", type=float, help="simulated RX second tone Δ2 [Hz] (default 4e6)")
    s.add_argument("--quadrature", action="store_true",
                   help="simulated TX with an ideal I/Q up-mixer (meaningful EVM; PLAN §15)")
    s.add_argument("--csv", help="write the result as CSV")
    s.set_defaults(func=cmd_sweep)

    t = sub.add_parser("tones", help="two-tone product map and collision check")
    params(t)
    t.add_argument("--mode", choices=["rx", "tx"], default="rx")
    t.add_argument("--f1", type=float, default=3.0e6, help="Δ1 (RX offset) or f1 (TX BB) [Hz]")
    t.add_argument("--f2", type=float, default=4.0e6, help="Δ2 or f2 [Hz]")
    t.add_argument("--t-meas", type=float, dest="t_meas", help="measurement window [s] (sets the bin)")
    t.set_defaults(func=cmd_tones)

    o = sub.add_parser("tornado", help="sensitivity of metrics to the parameters")
    params(o)
    o.add_argument("--metric", action="append", required=True, help="metric key (repeatable)")
    o.add_argument("--top", type=int, default=15)
    o.set_defaults(func=cmd_tornado)

    c = sub.add_parser("mc", help="tolerance Monte Carlo and yield")
    params(c)
    c.add_argument("--n", type=int, default=2000)
    c.add_argument("--dist", choices=["uniform", "gauss"], default="uniform")
    c.add_argument("--seed", type=int, default=1)
    c.add_argument("--metric", action="append", help="also print the statistics of this metric")
    c.set_defaults(func=cmd_mc)

    f = sub.add_parser("iface", help="interface contract check I1…I10")
    params(f)
    f.set_defaults(func=cmd_iface)

    d = sub.add_parser("compare", help="diff two parameter sets and generate \\change{} lines")
    d.add_argument("a", help="parameter YAML A")
    d.add_argument("b", nargs="?", help="parameter YAML B (default: the bundled preset)")
    d.add_argument("--date", help="date for \\change{} (default today)")
    d.add_argument("--reason", help="reason text for \\change{}")
    d.add_argument("--changelog", help="write the \\change{} lines to this file")
    d.set_defaults(func=cmd_compare)

    e = sub.add_parser("export", help="LaTeX tables and/or HTML report")
    params(e)
    e.add_argument("--measured", help="parameter YAML with measured values (design column)")
    e.add_argument("--latex", help="write the LaTeX tables to this .tex file")
    e.add_argument("--html", help="write the HTML report to this file")
    e.set_defaults(func=cmd_export)

    i = sub.add_parser("import-csv", help="measured block values from CSV (path,value[,unit])")
    params(i)
    i.add_argument("csv", help="CSV file")
    i.add_argument("--out", required=True, help="output parameter YAML")
    i.add_argument("--keep-source", action="store_true", dest="keep_source",
                   help="do not switch the blocks to source=measured")
    i.set_defaults(func=cmd_import_csv)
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
