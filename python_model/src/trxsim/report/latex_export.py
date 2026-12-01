"""LaTeX export in the macros and table layout of RF_PROJECT.tex / integrator.tex (PLAN.md §13).

- :func:`requirements_rows` → ``\\req[status]{ID}{parameter}{text}{ref}`` lines;
- :func:`changelog` → ``\\change{date}{integrator}{label: A $\\to$ B}{reason}{block}{proposed}``;
- :func:`noise_table`, :func:`iip3_table`, :func:`level_plan_table`, :func:`tx_level_table`:
  ``tabularx`` blocks in the same layout as the integrator chapter;
- :func:`budget_results_table`: the "Budget and results" table (parameter | budget | stub |
  design | status). *stub* = the chain with ``source=budget`` for every block, *design* =
  the chain with the measured values where a block has them.

Text is escaped (``%``, ``_``, ``&``, ``#``) and unicode symbols become math (Ω, µ, √Hz, ≥ …);
numbers and units are joined with ``\\,`` like in the documents.
"""

from __future__ import annotations

import datetime as _dt
import math
from typing import Any, Iterable

from pydantic import BaseModel

from trxsim.analysis.budget import compute_budget
from trxsim.analysis.requirements import Requirement, evaluate, load_requirements
from trxsim.analysis.results import LevelPlan, LinearityBreakdown, NoiseBreakdown, ReqResult, TxBudget
from trxsim.params import paths
from trxsim.params.schema import BlockBase, ParamSet

_ESC = {"\\": r"\textbackslash{}", "%": r"\%", "_": r"\_", "&": r"\&", "#": r"\#",
        "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\^{}", "$": r"\$"}
_SYM = [("√Hz", r"$\sqrt{\mathrm{Hz}}$"), ("Ω", r"$\Omega$"), ("µ", r"$\mu$"), ("μ", r"$\mu$"),
        ("≥", r"$\geq$"), ("≤", r"$\leq$"), ("±", r"$\pm$"), ("−", r"$-$"), ("→", r"$\to$"),
        ("∥", r"$\parallel$"), ("·", r"$\cdot$"), ("°", r"$^\circ$"), ("Δ", r"$\Delta$"),
        ("…", r"\dots{}"), ("²", r"$^2$")]
#: Units printed with an SI prefix (12e6 Hz → 12\,MHz), as in the documents.
_SI_UNITS = {"Hz", "F", "Ω", "s", "A", "W"}
_BLOCK_NAMES = {"lna": "LNA", "dmix": "DMIX", "ac": "AC", "vga": "VGA", "lpf": "LPF", "adc": "ADC",
                "dac": "DAC", "umix": "UMIX", "bpf": "BPF", "drv": "DRV", "pa": "PA"}


def escape(text: str) -> str:
    """Escape LaTeX specials, then turn unicode symbols into math."""
    out = "".join(_ESC.get(ch, ch) for ch in str(text))
    for a, b in _SYM:
        out = out.replace(a, b)
    # ASCII comparison operators: a bare < or > prints as ¡/¿ in the OT1 font encoding.
    for a, b in (("<=", "≤"), (">=", "≥"), ("+-", "±")):
        out = out.replace(a, b)
    out = out.replace("<", "$<$").replace(">", "$>$")
    return out.replace("≤", r"$\leq$").replace("≥", r"$\geq$").replace("±", r"$\pm$")


def num(v: float | None, unit: str = "", digits: int = 3) -> str:
    """``v`` with ``digits`` significant digits and a ``\\,`` before the unit; ``--`` for None/nan."""
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "--"
    if isinstance(v, float) and math.isinf(v):
        return r"$\infty$"
    if unit in _SI_UNITS and v != 0:
        for exp, pre in ((9, "G"), (6, "M"), (3, "k"), (0, ""), (-3, "m"), (-6, "µ"), (-9, "n"),
                         (-12, "p"), (-15, "f")):
            if abs(v) >= 10.0 ** exp * (1 - 1e-12):
                v, unit = v / 10.0 ** exp, pre + unit
                break
    s = f"{v:.{digits}g}"
    if "e" in s:
        m, e = s.split("e")
        s = rf"{m}\cdot10^{{{int(e)}}}"
        s = f"${s}$"
    elif s.startswith("-"):
        s = f"${s}$"
    return f"{s}\\,{escape(unit)}" if unit else s


def vpp(v_vpk: float) -> str:
    """Peak amplitude [V] → ``x\\,mVpp`` / ``x\\,µVpp`` / ``x\\,Vpp`` (as in the level plan)."""
    p = 2.0 * v_vpk
    if p >= 1.0:
        return num(p, "Vpp")
    if p >= 1e-3:
        return num(p * 1e3, "mVpp")
    return num(p * 1e6, "µVpp")


def _op_text(op: str, limit: Any, unit: str) -> str:
    if op == "in":
        return f"{num(limit[0])}\\dots{num(limit[1], unit)}"
    sym = {">=": r"$\geq$", "<=": r"$\leq$", ">": "$>$", "<": "$<$", "==": "$=$"}.get(op, escape(op))
    return f"{sym} {num(limit, unit)}"


# =========================================================================================
# Requirements and changelog
# =========================================================================================

def requirements_rows(results: Iterable[ReqResult], with_value: bool = True) -> str:
    """One ``\\req[status]{ID}{parameter}{text}{ref}`` line per result.

    The text is the requirement text; with ``with_value`` the computed value and margin are
    appended. ``ref`` is the parent requirement (empty → ``--``).
    """
    lines = []
    for r in results:
        text = escape(r.text)
        if with_value and r.value is not None:
            text += f" (value {num(r.value, r.unit)}, margin {num(r.margin, r.unit, 2)})"
        lines.append(rf"\req[{r.status}]{{{escape(r.id)}}}{{{escape(r.parameter or r.metric)}}}"
                     rf"{{{text}}}{{{escape(r.ref) or '--'}}}")
    return "\n".join(lines) + "\n"


def _block_of(path: str) -> str:
    parts = path.split(".")
    if parts[0] in ("rx", "tx") and len(parts) > 1:
        return _BLOCK_NAMES.get(parts[1], parts[1].upper())
    return {"lo": "LO", "system": "all", "sim": "model"}.get(parts[0], parts[0])


def _label_of(path: str) -> tuple[str, str]:
    try:
        m = paths.meta(path)
    except (KeyError, AttributeError, ValueError):
        return path, ""
    label = m.get("label", path.rsplit(".", 1)[-1])
    blk = _block_of(path)
    if ".measured." in path:
        label += " (measured)"
    return (f"{blk} {label}" if blk not in ("all", "model") else label), m.get("unit", "")


def changelog(
    diff: Iterable[tuple[str, Any, Any]],
    date: str | None = None,
    who: str = "integrator",
    reason: str = "",
    status: str = "proposed",
) -> str:
    """``\\change{}`` lines from :func:`trxsim.params.io.diff` (PLAN.md §12.8).

    One line per changed parameter: ``\\change{date}{who}{<label>: A $\\to$ B}{reason}{block}{status}``.
    ``meta.*`` entries are skipped.
    """
    date = date or _dt.date.today().isoformat()
    lines = []
    for path, a, b in diff:
        if path.startswith("meta."):
            continue
        label, unit = _label_of(path)

        def v(x: Any) -> str:
            if isinstance(x, bool) or x is None or isinstance(x, str):
                return escape("--" if x is None else str(x))
            return num(float(x), unit, 4)

        lines.append(rf"\change{{{date}}}{{{escape(who)}}}{{{escape(label)}: {v(a)} $\to$ {v(b)}}}"
                     rf"{{{escape(reason)}}}{{{escape(_block_of(path))}}}{{{escape(status)}}}")
    return "\n".join(lines) + ("\n" if lines else "")


# =========================================================================================
# Cascade tables (layout of integrator.tex)
# =========================================================================================

def _table(colspec: str, header: list[str], rows: list[list[str]], foot: list[list[str]] | None = None) -> str:
    out = [r"\par\medskip\noindent\small", rf"\begin{{tabularx}}{{\textwidth}}{{@{{}}{colspec}@{{}}}}",
           r"	\toprule", "\t" + " & ".join(rf"\textbf{{{h}}}" for h in header) + r" \\", r"	\midrule"]
    out += ["\t" + " & ".join(r) + r" \\" for r in rows]
    if foot:
        out.append(r"	\midrule")
        out += ["\t" + " & ".join(r) + r" \\" for r in foot]
    out += [r"	\bottomrule", r"\end{tabularx}\par\normalsize"]
    return "\n".join(out) + "\n"


def noise_table(nb: NoiseBreakdown) -> str:
    """Noise table: block | gain before | own noise | referred to input pin | share (selected convention)."""
    share = "share_project_pct" if nb.convention == "project" else "share_folded_pct"
    rows = []
    for c in nb.contributions:
        name = "Source 50\\,$\\Omega$" if c.block == "source" else _BLOCK_NAMES.get(c.block, c.block.upper())
        gain = "--" if c.block == "source" else num(c.gain_before_db, "dB", 3)
        own = "--" if c.block == "source" else num(c.own_vn_nv_rthz, "nV/√Hz")
        rows.append([name, gain, own, num(c.pin_vn_nv_rthz, "nV/√Hz"), num(getattr(c, share), "%", 2)])
    nf_name = {"project": "NF", "ssb_folded": r"NF$_\mathrm{SSB}$", "dsb": r"NF$_\mathrm{DSB}$"}[nb.convention]
    foot = [[r"\textbf{Chain}", "", "", rf"\textbf{{{nf_name} = {num(nb.nf_selected_db, 'dB')}}} "
             rf"(code {nb.code})", r"100\,\%"]]
    return _table("l l l L r", ["Block", "Gain before", "Own noise", "Referred to input pin", "Share"], rows, foot)


def iip3_table(lb: LinearityBreakdown) -> str:
    """IIP3 table: block | local IIP3 | referred to RX input | share."""
    rows = [[_BLOCK_NAMES.get(c.block, c.block.upper()), num(c.local_vpk, "V pk"),
             num(c.referred_dbm, "dBm"), num(c.share_pct, "%", 2)] for c in lb.iip3_contributions]
    foot = [[rf"\textbf{{Chain}} (code {lb.code})", "", rf"\textbf{{{num(lb.iip3_dbm, 'dBm')}}}", r"100\,\%"]]
    return _table("l L l r", ["Block", "IIP3 at the block input", "Referred to RX input", "Share"], rows, foot)


def level_plan_table(lp: LevelPlan) -> str:
    """RX level plan: node | one column per Pin (Vpp diff., code in the header)."""
    cols: list = []
    for c in lp.columns:                       # the user-Pin column often repeats a fixed one
        if not any(c.pin_dbm == d.pin_dbm and c.code == d.code for d in cols):
            cols.append(c)
    header = ["Node"] + [f"{num(c.pin_dbm, 'dBm')} (code {c.code})" for c in cols]
    nodes = [n.node for n in cols[0].nodes] if cols else []
    rows = [[escape(n)] + [vpp(c.node(n).vpk) for c in cols] for n in nodes]
    return _table("l " + "L " * len(cols), header, rows)


def tx_level_table(tx: TxBudget) -> str:
    """TX level table: node | gain | nominal | OP1dB of the driving block | back-off."""
    rows = []
    for r in tx.rows:
        nominal = num(r.vpk, "V pk") + (f" = {num(r.dbm, 'dBm')}" if r.dbm is not None else "")
        rows.append([escape(r.node), num(r.gain_db, "dB"), nominal,
                     num(r.op1db_local_vpk, "V pk") if r.op1db_local_vpk is not None else "--",
                     num(r.backoff_db, "dB") if r.backoff_db is not None else "--"])
    return _table("l l L L l", ["Node", "Gain", "Nominal (CW)", "OP1dB", "Back-off"], rows)


# =========================================================================================
# Budget and results
# =========================================================================================

def all_budget(ps: ParamSet) -> ParamSet:
    """Copy with ``source = "budget"`` on every block (the *stub* chain)."""
    out = ps.model_copy(deep=True)

    def walk(obj: BaseModel) -> None:
        if isinstance(obj, BlockBase):
            obj.source = "budget"
        for name in type(obj).model_fields:
            v = getattr(obj, name)
            if isinstance(v, BaseModel):
                walk(v)

    walk(out)
    return out


def all_measured(ps: ParamSet) -> ParamSet:
    """Copy with ``source = "measured"`` on every block that has measured entries (the *design* chain)."""
    out = ps.model_copy(deep=True)

    def walk(obj: BaseModel) -> None:
        if isinstance(obj, BlockBase) and obj.measured:
            obj.source = "measured"
        for name in type(obj).model_fields:
            v = getattr(obj, name)
            if isinstance(v, BaseModel):
                walk(v)

    walk(out)
    return out


def full_export(ps: ParamSet, ps_measured: ParamSet | None = None, version: str = "") -> str:
    """All tables in one ``.tex`` snippet: budget and results, ``\\req`` rows, RX noise (max
    gain), RX IIP3 (min gain), RX level plan, TX levels. ``ps_measured`` fills the *design*
    column and the requirement rows (default ``ps``)."""
    design = all_measured(ps_measured if ps_measured is not None else ps)
    res = compute_budget(design)
    parts = [f"% trxsim {version} export".replace("  ", " "),
             "% --- Budget and results (integrator.tex placeholder)", budget_results_table(ps, ps_measured),
             "% --- Requirements (RF_PROJECT.tex environment)",
             "\\begin{requirements}\n" + requirements_rows(evaluate(design, res)) + "\\end{requirements}\n",
             "% --- RX noise (max gain)", noise_table(res.rx.noise_maxgain),
             "% --- RX IIP3 (min gain)", iip3_table(res.rx.linearity_mingain),
             "% --- RX level plan", level_plan_table(res.rx.level_plan),
             "% --- TX levels", tx_level_table(res.tx)]
    return "\n".join(parts)


def budget_results_table(
    ps_budget: ParamSet,
    ps_measured: ParamSet | None = None,
    reqs: Iterable[Requirement] | None = None,
    ids: Iterable[str] | None = None,
) -> str:
    """parameter | budget | stub | design | status (PLAN.md §13).

    *budget* = the requirement limit, *stub* = the value of the all-budget chain, *design* =
    the value with the measured entries of ``ps_measured`` (default: ``ps_budget`` as is),
    *status* = the status of the design value. Rows: the requirements whose metric is a
    computed result (not ``param:``), or the given ``ids``.
    """
    reqs = load_requirements() if reqs is None else list(reqs)
    keep = set(ids) if ids is not None else None
    reqs = [r for r in reqs if (r.id in keep if keep is not None else not r.metric.startswith("param:"))]
    stub_ps = all_budget(ps_budget)
    design_ps = all_measured(ps_measured if ps_measured is not None else ps_budget)
    stub = {r.id: r for r in evaluate(stub_ps, compute_budget(stub_ps), reqs)}
    design = {r.id: r for r in evaluate(design_ps, compute_budget(design_ps), reqs)}
    rows = []
    for q in reqs:
        s, d = stub[q.id], design[q.id]
        rows.append([f"{escape(q.id)} {escape(q.parameter)}", _op_text(q.op, q.limit, q.unit),
                     num(s.value, q.unit), num(d.value, q.unit), rf"\textit{{{d.status}}}"])
    return _table("L l l l l", ["Parameter", "Budget", "Stub", "Design", "Status"], rows)
