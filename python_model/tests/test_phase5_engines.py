"""Phase 5 engine parts: sweeps (F7), interface check (F12), export (F11), compare (F9), CSV import."""
from __future__ import annotations

import math

import numpy as np
import pytest

from trxsim.analysis import sweep as asw
from trxsim.analysis.budget import compute_budget
from trxsim.analysis.interfaces import CONTRACTS, check_interfaces
from trxsim.analysis.requirements import evaluate
from trxsim.analysis.rx_cascade import rx_linearity
from trxsim.params import io, paths
from trxsim.report import html_report, latex_export as lx


@pytest.fixture()
def ps():  # noqa: ANN201
    return io.load_default()


# --- F7 sweeps ---------------------------------------------------------------------------

def test_sweep_points() -> None:
    assert np.allclose(asw.sweep_points(0, 1, 5), [0, .25, .5, .75, 1])
    assert np.allclose(asw.sweep_points(1, 100, 3, "log"), [1, 10, 100])
    assert list(asw.sweep_points(0, 28, 10, is_int=True)) == sorted(set(np.round(np.linspace(0, 28, 10))))
    with pytest.raises(ValueError):
        asw.sweep_points(0, 1, 3, "log")


def test_param_sweep_matches_direct_budget(ps) -> None:  # noqa: ANN001
    vals = [0.5, 0.7, 0.9]
    r = asw.analytic_sweep(ps, "rx.dmix.iip3_vpk", vals, ["rx.iip3_dbm_mingain", "param:rx.dmix.iip3_vpk"])
    for i, v in enumerate(vals):
        direct = compute_budget(paths.set_value(ps, "rx.dmix.iip3_vpk", v)).rx.iip3_dbm_mingain
        assert r.y["rx.iip3_dbm_mingain"][i] == pytest.approx(direct)
        assert r.y["param:rx.dmix.iip3_vpk"][i] == pytest.approx(v)
    assert np.all(np.diff(r.y["rx.iip3_dbm_mingain"]) > 0)           # more DMIX IIP3 → better chain
    assert [ln.req_id for ln in r.limits["rx.iip3_dbm_mingain"]] == ["BUD-02b"]
    assert r.x_unit == "V pk" and "rx.iip3_dbm_mingain" in r.to_csv().splitlines()[0]


def test_code_and_pin_sweeps(ps) -> None:  # noqa: ANN001
    codes = asw.sweep_points(0, ps.rx.vga.code_max, 3, is_int=True)
    r = asw.analytic_sweep(ps, "vga_code", codes, ["rx.gain_db"], pin_dbm=-60.0)
    assert r.y["rx.gain_db"][0] == pytest.approx(21.0) and r.y["rx.gain_db"][-1] == pytest.approx(77.0)
    p = asw.analytic_sweep(ps, "pin_dbm", [-82, -30], ["rx.snr_db"])
    assert p.y["rx.snr_db"][1] > p.y["rx.snr_db"][0]


def test_invalid_points_are_nan_and_cancel(ps) -> None:  # noqa: ANN001
    r = asw.analytic_sweep(ps, "rx.lpf.fc_hz", [0.0, 12e6], ["rx.gain_db"])   # fc = 0: filter design fails
    assert math.isnan(r.y["rx.gain_db"][0]) and not math.isnan(r.y["rx.gain_db"][1]) and r.errors
    c = asw.analytic_sweep(ps, "pin_dbm", [-80, -70, -60], ["rx.gain_db"], cancel=lambda: True)
    assert np.all(np.isnan(c.y["rx.gain_db"])) and "cancelled" in c.errors[0]
    with pytest.raises(KeyError):
        asw.analytic_sweep(ps, "rx.nope", [1.0], ["rx.gain_db"])


def test_sim_sweep_gain_matches_analytic(ps) -> None:  # noqa: ANN001
    from trxsim.sim.sweep import sim_sweep
    r = sim_sweep(ps, "pin_dbm", [-70.0], ["rx_gain_db"], code=20)
    assert r.y["rx_gain_db"][0] == pytest.approx(compute_budget(ps, code=20).rx.gain_db, abs=0.2)
    with pytest.raises(ValueError):
        sim_sweep(ps, "pin_dbm", [-70.0], ["nope"])


# --- F12 interface check ------------------------------------------------------------------

def test_interfaces_default_only_i10_op1db_warns(ps) -> None:  # noqa: ANN001
    rows = check_interfaces(ps)
    assert [r.iface for r in rows] == [c.iface for c in CONTRACTS] == [f"I{i}" for i in range(1, 11)]
    warns = [(r.iface, c.kind) for r in rows for c in r.checks if c.status == "warn"]
    assert warns == [("I10", "op1db")]          # chain OP1dB 20.96 dBm < +24 dBm (= BUD-05a)
    i2 = rows[1]
    assert i2.min_vpk == pytest.approx(25.12e-6 * 10 ** (15 / 20), rel=1e-3)   # -82 dBm through the LNA
    assert i2.max_vpk == pytest.approx(10e-3 * 10 ** (15 / 20), rel=1e-3)      # -30 dBm
    st = {r.iface: r.status for r in rows}
    assert st["I7"] == "open" and st["I9"] == "open"        # UMIX LO input and PA input not in the set


@pytest.mark.parametrize(("path", "value", "iface", "kind"), [
    ("rx.vga.rin_ohm", 20e3, "I4", "load_r"),
    ("rx.dmix.cin_f", 200e-15, "I2", "load_c"),
    ("rx.vga.out_cm_v", 0.62, "I5", "cm"),
    ("tx.dac.cm_v", 0.7, "I6", "cm"),
    ("lo.amp_vpp_diff", 1.5, "I3", "range_high"),
    ("lo.amp_vpp_diff", 1.4, "I7", "range_high"),
    ("rx.lna.gain_db", 8.0, "I2", "range_low"),
    ("rx.lna.gain_db", 8.0, "I4", "range_low"),
    ("tx.pa.op1db_dbm", 20.0, "I10", "op1db"),
    ("rx.lna.s11_db", -6.0, "I1", "match"),
    ("tx.pa.s22_db", -5.0, "I10", "match"),
])
def test_interface_violation_warns(ps, path: str, value: float, iface: str, kind: str) -> None:  # noqa: ANN001
    rows = {r.iface: r for r in check_interfaces(paths.set_value(ps, path, value))}
    assert any(c.kind == kind and c.status == "warn" for c in rows[iface].checks)
    assert rows[iface].status == "warn"


def test_rail_headroom_warns(ps) -> None:  # noqa: ANN001
    # A 1.2 V pk swing at the DAC on a 0.55 V CM leaves 0.55 − 0.6 < 0.2 V.
    p = paths.set_value(ps, "tx.dac.level_vrms_diff", 1.2 / math.sqrt(2))
    rows = {r.iface: r for r in check_interfaces(p)}
    assert any(c.kind == "rail" and c.status == "warn" for c in rows["I6"].checks)


# --- F11 export -------------------------------------------------------------------------

def test_escape_and_num() -> None:
    assert lx.escape("a_b & 5% #1") == r"a\_b \& 5\% \#1"
    assert lx.escape("R ≥ 2 kΩ, NF <= 7.5") == r"R $\geq$ 2 k$\Omega$, NF $\leq$ 7.5"
    assert lx.escape("x < 10") == "x $<$ 10"
    assert lx.num(7.275, "dB") == r"7.28\,dB" and lx.num(-82.0, "dBm") == r"$-82$\,dBm"
    assert lx.num(None) == "--" and lx.vpp(25.12e-6) == r"50.2\,$\mu$Vpp"


def test_requirements_rows_macro(ps) -> None:  # noqa: ANN001
    rr = evaluate(ps, compute_budget(ps))
    text = lx.requirements_rows(rr)
    lines = text.strip().splitlines()
    assert len(lines) == len(rr)
    assert lines[0].startswith(r"\req[met]{SYS-06}{RX noise figure}{")
    assert any(ln.startswith(r"\req[not met]{BUD-04}") for ln in lines)
    assert all(ln.count("{") == ln.count("}") for ln in lines)


def test_changelog_lines(ps) -> None:  # noqa: ANN001
    b = paths.set_value(ps, "rx.dmix.iip3_vpk", 0.6)
    b = paths.set_value(b, "rx.lna.measured.gain_db", 14.2)
    text = lx.changelog(io.diff(ps, b), date="2026-12-02", reason="tuned")
    lines = text.strip().splitlines()
    assert lines[0] == (r"\change{2026-12-02}{integrator}{DMIX IIP3 (per tone, RF input): 0.7\,V pk $\to$ "
                        r"0.6\,V pk}{tuned}{DMIX}{proposed}")
    assert "LNA" in lines[1] and r"-- $\to$ 14.2\,dB" in lines[1]
    assert lx.changelog([]) == ""


def test_cascade_tables_reproduce_integrator_numbers(ps) -> None:  # noqa: ANN001
    res = compute_budget(ps)
    nt = lx.noise_table(res.rx.noise_maxgain)
    assert r"0.711\,nV/$\sqrt{\mathrm{Hz}}$ & 47\,\%" in nt and r"\begin{tabularx}" in nt
    it = lx.iip3_table(res.rx.linearity_mingain)
    assert r"$-8.1$\,dBm & 46\,\%" in it and r"$-11.4$\,dBm" in it
    lp = lx.level_plan_table(res.rx.level_plan)
    assert r"lna\_out & 283\,$\mu$Vpp & 112\,mVpp" in lp
    tt = lx.tx_level_table(res.tx)
    assert r"2\,V pk = 16\,dBm" in tt


def test_budget_results_table_stub_vs_design(ps) -> None:  # noqa: ANN001
    meas = paths.set_value(ps, "rx.lna.measured.gain_db", 14.0)
    meas = paths.set_value(meas, "rx.lna.source", "measured")
    t = lx.budget_results_table(ps, meas, ids=["BUD-03b"])
    row = [ln for ln in t.splitlines() if "BUD-03b" in ln][0]
    # stub 77 dB (all budget), design 76 dB (LNA measured 1 dB low) → not met
    assert r"& 77\,dB & 76\,dB & \textit{not met}" in row
    assert lx.all_budget(meas).rx.lna.source == "budget"


def test_html_report(ps, tmp_path) -> None:  # noqa: ANN001
    p = html_report.write(tmp_path / "r.html", ps)
    text = p.read_text(encoding="utf-8")
    assert text.startswith("<!DOCTYPE html>") and "BUD-04" in text and "data:image/png;base64," in text
    assert "Interface check" in text and "schema_version" in text
    assert "<script" not in text


def test_html_report_with_sim_spectra(ps) -> None:  # noqa: ANN001
    from trxsim.sim.engine import run_rx
    from trxsim.sim.signal import RxStimulus
    sim = run_rx(ps, RxStimulus(kind="tone"), probes={"adc_in"})
    figs = html_report.default_figures(ps, [sim])
    assert any("adc_in" in k for k in figs)


# --- F9 compare / CSV import ---------------------------------------------------------------

def test_import_measured_csv(ps) -> None:  # noqa: ANN001
    text = ("path;value;unit\n# comment\nrx.lna.gain_db;14,2;dB\nrx.dmix.measured.iip3_vpk;0,65;V pk\n"
            "tx.pa.gain_db;11;dBm\nrx.nope.x;1\nrx.vga.oip3_vpk;abc\n")
    new, msgs = io.import_measured_csv(ps, text=text)
    assert new.rx.lna.measured == {"gain_db": 14.2} and new.rx.lna.source == "measured"
    assert new.rx.dmix.measured == {"iip3_vpk": 0.65} and new.rx.dmix.source == "measured"
    assert new.tx.pa.measured == {} and new.tx.pa.source == "budget"     # unit mismatch: skipped
    assert ps.rx.lna.measured == {}                                        # input unchanged
    assert len(msgs) == 4 and "2 block(s)" in msgs[0]
    assert rx_linearity(new, 0).iip3_dbm != rx_linearity(ps, 0).iip3_dbm
    kept, _ = io.import_measured_csv(ps, text="rx.lna.gain_db,14.2\n", set_source=False)
    assert kept.rx.lna.source == "budget" and kept.rx.lna.measured == {"gain_db": 14.2}


def test_import_measured_csv_file(ps, tmp_path) -> None:  # noqa: ANN001
    f = tmp_path / "m.csv"
    f.write_text("path,value\nrx.lna.nf_db,2.3\n", encoding="utf-8")
    new, _ = io.import_measured_csv(ps, f)
    assert new.rx.lna.measured == {"nf_db": 2.3}


def test_cli_phase5_commands(tmp_path, capsys) -> None:  # noqa: ANN001
    from trxsim.cli import main
    assert main(["sweep", "--x", "rx.dmix.iip3_vpk", "--start", "0.5", "--stop", "0.9", "--points", "3",
                 "--y", "rx.iip3_dbm_mingain", "--csv", str(tmp_path / "s.csv")]) == 0
    assert (tmp_path / "s.csv").read_text().startswith("rx.dmix.iip3_vpk,rx.iip3_dbm_mingain")
    assert main(["tones"]) == 0 and main(["tones", "--f1", "1e6", "--f2", "2e6"]) == 1
    assert main(["tornado", "--metric", "rx.iip3_dbm_mingain", "--top", "3"]) == 0
    assert main(["mc", "--n", "20"]) == 0
    assert main(["iface"]) == 0
    (tmp_path / "m.csv").write_text("rx.lna.gain_db,14.2,dB\n", encoding="utf-8")
    assert main(["import-csv", str(tmp_path / "m.csv"), "--out", str(tmp_path / "m.yaml")]) == 0
    assert main(["compare", str(tmp_path / "m.yaml"), "--changelog", str(tmp_path / "c.tex")]) == 0
    assert r"\change{" in (tmp_path / "c.tex").read_text(encoding="utf-8")
    assert main(["export", "--measured", str(tmp_path / "m.yaml"), "--latex", str(tmp_path / "x.tex"),
                 "--html", str(tmp_path / "r.html")]) == 0
    assert r"\req[" in (tmp_path / "x.tex").read_text(encoding="utf-8")
    assert main(["sweep", "--x", "pin_dbm", "--start", "-80", "--stop", "-60", "--points", "2"]) == 2   # no --y
    capsys.readouterr()


# --- review fixes ------------------------------------------------------------------------

def test_full_export_wraps_req_rows(ps) -> None:  # noqa: ANN001
    text = lx.full_export(ps)
    i, j = text.index(r"\begin{requirements}"), text.index(r"\end{requirements}")
    assert i < text.index(r"\req[") < j
    assert text.count(r"\begin{tabularx}") == text.count(r"\end{tabularx}") == 5


def test_num_si_prefix_and_level_plan_dedup(ps) -> None:  # noqa: ANN001
    assert lx.num(12e6, "Hz") == r"12\,MHz" and lx.num(80e-15, "F") == r"80\,fF"
    assert lx.num(2000.0, "Ω") == r"2\,k$\Omega$"
    lp = lx.level_plan_table(compute_budget(ps).rx.level_plan)
    header = [ln for ln in lp.splitlines() if "Node" in ln][0]
    assert header.count("code 27") == 1                              # the repeated user-Pin column is dropped


def test_design_column_uses_measured_entries_without_source_switch(ps) -> None:  # noqa: ANN001
    meas = paths.set_value(ps, "rx.lna.measured.gain_db", 14.0)      # source stays "budget"
    row = [ln for ln in lx.budget_results_table(ps, meas, ids=["BUD-03b"]).splitlines() if "BUD-03b" in ln][0]
    assert r"& 77\,dB & 76\,dB &" in row
    assert lx.all_measured(meas).rx.lna.source == "measured" and lx.all_measured(meas).rx.dmix.source == "budget"


def test_import_rejects_nonfinite_and_missing_file(ps, tmp_path) -> None:  # noqa: ANN001
    new, msgs = io.import_measured_csv(ps, text="rx.lna.nf_db,nan\nrx.lna.gain_db,inf\nrx.lna.s11_db,-12\n")
    assert new.rx.lna.measured == {"s11_db": -12.0}
    assert sum("not finite" in m for m in msgs) == 2
    with pytest.raises(FileNotFoundError):
        io.import_measured_csv(ps, tmp_path / "missing.csv")
    tsv, _ = io.import_measured_csv(ps, text="path\tvalue\nrx.lna.gain_db\t14,5\n")
    assert tsv.rx.lna.measured == {"gain_db": 14.5}


def test_monte_carlo_cancel_normalises_by_runs_done(ps) -> None:  # noqa: ANN001
    from trxsim.analysis import montecarlo
    calls = {"n": 0}

    def cancel() -> bool:
        calls["n"] += 1
        return calls["n"] >= 7

    r = montecarlo.run(ps, n=100, cancel=cancel)
    assert r.n == 7 and all(s.size == 7 for s in r.samples.values())
    assert all(0.0 <= y <= 1.0 for y in r.yield_by_req.values())
    assert r.yield_by_req["SYS-06"] == 1.0


def test_tornado_progress_and_cancel(ps) -> None:  # noqa: ANN001
    from trxsim.analysis.sensitivity import tornado
    seen: list[tuple[int, int]] = []
    rows = tornado(ps, ["rx.iip3_dbm_mingain"], params=["rx.lna.gain_db", "rx.dmix.iip3_vpk"],
                   progress=lambda d, t: seen.append((d, t)))
    assert seen[-1] == (2, 2) and len(rows) == 2
    assert tornado(ps, ["rx.iip3_dbm_mingain"], cancel=lambda: True) == []


def test_sim_sweep_defaults_and_notes(ps) -> None:  # noqa: ANN001
    import inspect

    from trxsim.analysis.tone_plan import DEFAULT_PAIR_HZ, rx_tone_plan
    from trxsim.sim.sweep import notes_for, sim_sweep
    sig = inspect.signature(sim_sweep).parameters
    assert (sig["offset_hz"].default, sig["offset2_hz"].default) == DEFAULT_PAIR_HZ
    assert rx_tone_plan(ps, *DEFAULT_PAIR_HZ).ok
    n = notes_for(ps, "pin_dbm", ["tx_evm_pct", "tx_pout_dbm", "rx_nf_db"], quadrature=False)
    assert any("100 %" in s for s in n) and any("0.44 dB" in s for s in n)
    assert any("ssb_folded" in s for s in n) and any("do not depend" in s for s in n)
    assert notes_for(ps, "tx.dac.level_vrms_diff", ["tx_evm_pct"], quadrature=True) == []


def test_sim_sweep_im3_at_default_pair(ps) -> None:  # noqa: ANN001
    from trxsim.sim.sweep import sim_sweep
    r = sim_sweep(ps, "pin_dbm", [-40.0], ["rx_im3_dbc"], code=0)
    # analytic: IM3 dBc = 2·(Pin − IIP3) at code 0 (IIP3 −11.42 dBm) → about −57 dBc
    expect = 2 * (-40.0 - compute_budget(ps).rx.iip3_dbm_mingain)
    assert r.y["rx_im3_dbc"][0] == pytest.approx(expect, abs=1.5)