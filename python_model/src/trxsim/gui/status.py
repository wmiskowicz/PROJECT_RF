"""Requirement status per block, block summaries and number formatting (pure logic, no Qt).

The block to requirement mapping comes from the ID prefix (PLAN.md §12.2).
"""

from __future__ import annotations

import re
from typing import Iterable

from trxsim.analysis.results import BudgetResults, ReqResult
from trxsim.params.schema import ParamSet, effective_set

RX_BLOCKS = ("rx.lna", "rx.dmix", "rx.ac", "rx.vga", "rx.lpf", "rx.adc")
TX_BLOCKS = ("tx.dac", "tx.umix", "tx.bpf", "tx.drv", "tx.pa")

#: Exact ID base (``"VGA-22"``) or whole-chapter prefix (``"LNA"``) to blocks. The longest
#: matching key wins.
REQ_BLOCKS: dict[str, tuple[str, ...]] = {
    "LNA": ("rx.lna",), "DMIX": ("rx.dmix",), "VGA": ("rx.vga",), "VGA-03": ("rx.ac",),
    "VGA-22": ("rx.lpf",), "UMIX": ("tx.umix",), "UMIX-12": ("tx.bpf",), "DRV": ("tx.drv",),
    "PA": ("tx.pa",), "LO": ("lo",), "DAC": ("tx.dac",), "ADC": ("rx.adc",),
    "BUD-01": ("rx.lna", "rx.dmix", "rx.vga", "rx.adc"),
    "BUD-02": ("rx.lna", "rx.dmix", "rx.vga"),
    "BUD-03": ("rx.lna", "rx.dmix", "rx.vga"),
    "BUD-04": ("rx.ac", "rx.dmix"),
    "BUD-05": ("tx.umix", "tx.drv", "tx.pa"),
    "BUD-06": ("tx.dac", "tx.umix", "tx.drv", "tx.pa"),
    "BUD-07": ("lo",),
    "BUD-08": RX_BLOCKS + ("lo",),
    "BUD-09": TX_BLOCKS + ("lo",),
    "SYS-06": ("rx.lna", "rx.dmix", "rx.vga", "rx.adc"),
    "SYS-08": ("tx.umix", "tx.drv", "tx.pa"),
}

_ID = re.compile(r"^([A-Z]+)-(\d+)")


def blocks_for_req(req_id: str) -> tuple[str, ...]:
    """Blocks a requirement ID belongs to (``"VGA-22a"`` gives ``("rx.lpf",)``)."""
    m = _ID.match(req_id)
    if not m:
        return ()
    chapter, base = m.group(1), f"{m.group(1)}-{m.group(2)}"
    for key in (base, chapter):
        if key in REQ_BLOCKS:
            return REQ_BLOCKS[key]
    return ()


def block_status(reqs: Iterable[ReqResult]) -> dict[str, str]:
    """``"met"`` / ``"not met"`` / ``"open"`` per block path (``open`` = no requirement)."""
    out: dict[str, str] = {}
    for r in reqs:
        if r.status in ("waived", "open"):
            continue
        for b in blocks_for_req(r.id):
            if r.status == "not met":
                out[b] = "not met"
            elif out.get(b) != "not met":
                out[b] = "met"
    return out


def req_domain(r: ReqResult) -> str:
    """``"rx"``, ``"tx"`` or ``"other"`` for the RX / TX filter of the requirement table."""
    m = r.metric[len("param:"):] if r.metric.startswith("param:") else r.metric
    if m.startswith("rx"):
        return "rx"
    if m.startswith("tx"):
        return "tx"
    blocks = blocks_for_req(r.id)
    if blocks and all(b in RX_BLOCKS for b in blocks):
        return "rx"
    if blocks and all(b in TX_BLOCKS for b in blocks):
        return "tx"
    return "other"


def _num(v: float, unit: str = "") -> str:
    if v is None:
        return "-"
    txt = f"{v:.3g}" if abs(v) < 1e5 else f"{v:.4g}"
    if abs(v) >= 1e5 or (v != 0 and abs(v) < 1e-3):
        txt = f"{v:.3e}"
    return f"{txt} {unit}".strip()


def format_value(v: float | None, unit: str) -> str:
    """Value with unit; ``-`` when the metric is unavailable."""
    return "-" if v is None else _num(v, unit)


def format_limit(op: str, limit: float | tuple[float, float], unit: str) -> str:
    """``"<= 7.5 dB"`` or ``"14 ... 16 dB"``."""
    if op == "in":
        lo, hi = limit  # type: ignore[misc]
        return f"{_num(lo)} ... {_num(hi, unit)}"
    sym = {"<=": "≤", ">=": "≥"}.get(op, op)
    return f"{sym} {_num(float(limit), unit)}"  # type: ignore[arg-type]


def block_summary(ps: ParamSet, results: BudgetResults | None) -> dict[str, str]:
    """Key numbers shown inside the schematic blocks (effective values)."""
    e = effective_set(ps)
    r, t, tb = e.rx, e.tx, results
    out = {
        "rx.lna": f"{r.lna.gain_db:g} dB / {r.lna.nf_db:g} dB / {r.lna.iip3_dbm:g} dBm",
        "rx.dmix": f"{r.dmix.conv_gain_db:g} dB / {r.dmix.vn_nv_rthz:g} nV",
        "rx.ac": f"fc {1 / (6.283185307 * r.ac.r_ohm * r.ac.c_f) / 1e3:.1f} kHz",
        "rx.vga": (f"code {tb.rx.code}: {tb.rx.vga_gain_db:g} dB" if tb else f"{r.vga.gain_min_db:g} dB .."),
        "rx.lpf": f"{r.lpf.type} {r.lpf.order} / {r.lpf.fc_hz / 1e6:g} MHz",
        "rx.adc": f"{r.adc.bits} b / {r.adc.fs_hz / 1e6:g} MS/s",
        "tx.dac": f"{t.dac.level_vrms_diff * 1e3:.1f} mVrms",
        "tx.umix": f"{t.umix.conv_gain_db:g} dB / OP1 {t.umix.op1db_vpk:g} V",
        "tx.bpf": f"Q {t.bpf.q_loaded:g} / order {t.bpf.order}",
        "tx.drv": f"{t.drv.gain_db:g} dB / OP1 {t.drv.op1db_vpk:g} V",
        "tx.pa": f"{t.pa.gain_db:g} dB / OP1 {t.pa.op1db_dbm:g} dBm",
        "lo": f"{e.lo.f_hz / 1e9:g} GHz",
    }
    if tb:
        out["lo"] = f"{e.lo.f_hz / 1e9:g} GHz  code {tb.lo.dco_code}  vtune {tb.lo.vtune_v:.3f} V"
        out["tx.pa"] += f" / {tb.tx.pout_dbm:.1f} dBm"
    return out
