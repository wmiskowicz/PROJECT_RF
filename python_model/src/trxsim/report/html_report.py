"""Single-file HTML report with embedded PNG plots (PLAN.md §13).

:func:`write` puts the parameter set (YAML), the requirement table, the RX noise / IIP3
cascades, the level plans, the interface check and the given figures into one
self-contained HTML file (PNG as base64). matplotlib is used only here (PLAN.md §0 rule 4),
with the non-interactive ``Agg`` backend.
"""

from __future__ import annotations

import base64
import html
import io
import math
from pathlib import Path
from typing import Iterable

import numpy as np

from trxsim.analysis.budget import compute_budget
from trxsim.analysis.interfaces import check_interfaces
from trxsim.analysis.requirements import evaluate
from trxsim.analysis.results import BudgetResults, ReqResult
from trxsim.analysis.rx_cascade import nf_vs_code
from trxsim.params import io as pio
from trxsim.params.schema import ParamSet

_CSS = """
body{font-family:Segoe UI,Helvetica,Arial,sans-serif;max-width:1100px;margin:2em auto;color:#222}
h1{font-size:1.6em}h2{font-size:1.25em;border-bottom:1px solid #ccc;padding-bottom:.2em;margin-top:1.6em}
table{border-collapse:collapse;margin:.6em 0;font-size:.9em}
th,td{border:1px solid #ccc;padding:.25em .6em;text-align:left}th{background:#f2f2f2}
td.num{text-align:right;font-variant-numeric:tabular-nums}
.met{color:#1a7f37}.notmet{color:#c62828;font-weight:600}.open{color:#777}.waived{color:#8a6d00}
.warn{color:#c62828}.ok{color:#1a7f37}
pre{background:#f7f7f7;padding:.8em;overflow:auto;font-size:.8em;max-height:30em}
img{max-width:100%;border:1px solid #eee;margin:.4em 0}
"""


def _f(v: float | None, fmt: str = ".3g") -> str:
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    if isinstance(v, float) and math.isinf(v):
        return "∞"
    return format(v, fmt)


def _table(header: list[str], rows: Iterable[list[str]], num_cols: Iterable[int] = ()) -> str:
    nc = set(num_cols)
    head = "".join(f"<th>{html.escape(h)}</th>" for h in header)
    body = "".join(
        "<tr>" + "".join(f'<td class="num">{c}</td>' if i in nc else f"<td>{c}</td>" for i, c in enumerate(r)) + "</tr>"
        for r in rows)
    return f"<table><tr>{head}</tr>{body}</table>"


def png_base64(fig: object) -> str:
    """A matplotlib figure as a base64 PNG string."""
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, bbox_inches="tight")  # type: ignore[attr-defined]
    return base64.b64encode(buf.getvalue()).decode("ascii")


def default_figures(ps: ParamSet, sims: Iterable[object] = ()) -> dict[str, str]:
    """NF/IIP3 vs. VGA code, plus one spectrum per probed node of each given ``SimResult``."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    figs: dict[str, str] = {}
    codes, nf, iip3 = nf_vs_code(ps)
    fig, ax = plt.subplots(1, 2, figsize=(10, 3.2))
    for conv, y in nf.items():
        ax[0].plot(codes, y, label=conv)
    ax[0].set(xlabel="VGA code", ylabel="NF [dB]", title="NF vs. VGA code")
    ax[0].legend()
    ax[0].grid(alpha=.3)
    ax[1].plot(codes, iip3, color="C3")
    ax[1].set(xlabel="VGA code", ylabel="IIP3 [dBm]", title="IIP3 vs. VGA code")
    ax[1].grid(alpha=.3)
    figs["NF and IIP3 vs. VGA code (analytic)"] = png_base64(fig)
    plt.close(fig)

    from trxsim.sim import measure   # the simulator is optional for the report
    for k, sim in enumerate(sims):
        t = sim.meta["t_meas_s"]  # type: ignore[attr-defined]
        for node in sim.signals:  # type: ignore[attr-defined]
            s = measure.volts(sim, node) if sim.signals[node].unit == "code" else sim.signals[node]  # type: ignore[attr-defined]
            unit = "dBm50" if node in ("rx_in", "tx_out") else "dBV"
            sp = measure.spectrum(s, t, window_kind="bh4", unit=unit)
            fig, ax = plt.subplots(figsize=(10, 3))
            ax.plot(sp.f_hz / 1e6, np.maximum(sp.value, -200.0), lw=.7)
            ax.set(xlabel="f [MHz]", ylabel="dBm" if unit == "dBm50" else "dBV pk",
                   title=f"Run {k + 1} ({sim.meta.get('mode', '')}): {node}")  # type: ignore[attr-defined]
            ax.grid(alpha=.3)
            figs[f"Run {k + 1}: spectrum at {node}"] = png_base64(fig)
            plt.close(fig)
    return figs


def _status_cls(s: str) -> str:
    return {"met": "met", "not met": "notmet", "open": "open", "waived": "waived"}.get(s, "")


def render(ps: ParamSet, results: BudgetResults | None = None, reqs: list[ReqResult] | None = None,
           figures: dict[str, str] | None = None, title: str = "trxsim report") -> str:
    """The report as an HTML string. ``figures``: {caption: base64 PNG}."""
    res = compute_budget(ps) if results is None else results
    rr = evaluate(ps, res) if reqs is None else reqs
    parts = [f"<!DOCTYPE html><html><head><meta charset='utf-8'><title>{html.escape(title)}</title>"
             f"<style>{_CSS}</style></head><body><h1>{html.escape(title)}</h1>"]
    n_bad = sum(r.status == "not met" for r in rr)
    parts.append(f"<p>Parameter set: <b>{html.escape(ps.meta.name)}</b> · {len(rr)} requirements, "
                 f"<span class='{'notmet' if n_bad else 'met'}'>{n_bad} not met</span>.</p>")

    parts.append("<h2>Requirements</h2>")
    parts.append(_table(
        ["ID", "Requirement", "Value", "Limit", "Margin", "Unit", "Status"],
        ([html.escape(r.id), html.escape(r.text), _f(r.value, ".4g"),
          html.escape(f"{r.op} {r.limit}"), _f(r.margin, ".3g"), html.escape(r.unit),
          f"<span class='{_status_cls(r.status)}'>{r.status}</span>"] for r in rr), num_cols=(2, 4)))

    nb = res.rx.noise_maxgain
    parts.append(f"<h2>RX noise (max gain, code {nb.code}, convention {nb.convention})</h2>")
    parts.append(_table(["Block", "Gain before [dB]", "Own [nV/√Hz]", "Pin-referred [nV/√Hz]",
                         "Share project [%]", "Share folded [%]"],
                        ([c.block, _f(c.gain_before_db), _f(c.own_vn_nv_rthz), _f(c.pin_vn_nv_rthz),
                          _f(c.share_project_pct, ".2g"), _f(c.share_folded_pct, ".2g")] for c in nb.contributions),
                        num_cols=range(1, 6)))
    parts.append(f"<p>NF project {nb.nf_project_db:.2f} dB · SSB folded {nb.nf_ssb_folded_db:.2f} dB · "
                 f"DSB {nb.nf_dsb_db:.2f} dB · sensitivity {nb.sensitivity_dbm:.1f} dBm</p>")

    lb = res.rx.linearity_mingain
    parts.append(f"<h2>RX linearity (min gain, code {lb.code})</h2>")
    parts.append(_table(["Block", "IIP3 local [V pk]", "Referred [dBm]", "Share [%]"],
                        ([c.block, _f(c.local_vpk), _f(c.referred_dbm), _f(c.share_pct, ".2g")]
                         for c in lb.iip3_contributions), num_cols=(1, 2, 3)))
    parts.append(f"<p>IIP3 {lb.iip3_dbm:.2f} dBm · IP1dB {lb.ip1db_dbm:.2f} dBm · IIP2 {lb.iip2_dbm:.2f} dBm · "
                 f"ADC clip at Pin {lb.adc_clip_pin_dbm:.2f} dBm</p>")

    lp = res.rx.level_plan
    parts.append("<h2>RX level plan [mVpp diff.]</h2>")
    nodes = [n.node for n in lp.columns[0].nodes] if lp.columns else []
    parts.append(_table(["Node"] + [f"{c.pin_dbm:g} dBm (code {c.code})" for c in lp.columns],
                        ([n] + [_f(2e3 * c.node(n).vpk, ".4g") for c in lp.columns] for n in nodes),
                        num_cols=range(1, len(lp.columns) + 1)))

    parts.append("<h2>TX level plan</h2>")
    parts.append(_table(["Node", "Gain [dB]", "V pk", "dBm", "OP1dB local [V pk]", "Back-off [dB]"],
                        ([r.node, _f(r.gain_db), _f(r.vpk), _f(r.dbm), _f(r.op1db_local_vpk), _f(r.backoff_db)]
                         for r in res.tx.rows), num_cols=range(1, 6)))
    tx = res.tx
    parts.append(f"<p>Pout {tx.pout_dbm:.2f} dBm · chain OP1dB {tx.op1db_dbm:.2f} dBm · back-off "
                 f"{tx.backoff_db:.2f} dB · PAE {tx.pae_pct:.1f} %</p>")

    parts.append("<h2>Interface check</h2>")
    rows = []
    for ir in check_interfaces(ps, res):
        msgs = "<br>".join(f"<span class='{'warn' if c.status == 'warn' else ('open' if c.status == 'open' else 'ok')}'>"
                           f"{html.escape(c.message)}</span>" for c in ir.checks)
        rows.append([ir.iface, html.escape(ir.node), html.escape(f"{ir.driver} → {ir.receiver}"),
                     f"<span class='{ir.status}'>{ir.status}</span>", msgs])
    parts.append(_table(["I/F", "Node", "Driver → receiver", "Status", "Checks"], rows))

    if res.warnings:
        parts.append("<h2>Warnings</h2><ul>" + "".join(f"<li>{html.escape(w)}</li>" for w in res.warnings) + "</ul>")

    for cap, b64 in (figures or {}).items():
        parts.append(f"<h2>{html.escape(cap)}</h2><img alt='{html.escape(cap)}' src='data:image/png;base64,{b64}'>")

    parts.append("<h2>Parameter set (YAML)</h2><pre>" + html.escape(pio.dumps(ps)) + "</pre>")
    parts.append("</body></html>")
    return "".join(parts)


def write(path: str | Path, ps: ParamSet, results: BudgetResults | None = None,
          reqs: list[ReqResult] | None = None, figures: dict[str, str] | None = None,
          sims: Iterable[object] = (), title: str = "trxsim report") -> Path:
    """Write the self-contained HTML report. ``figures=None`` → :func:`default_figures` (with ``sims``)."""
    figs = default_figures(ps, sims) if figures is None else figures
    p = Path(path)
    p.write_text(render(ps, results, reqs, figs, title), encoding="utf-8")
    return p
