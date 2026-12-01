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

def test_interfaces_default_has_no_warnings(ps) -> None:  # noqa: ANN001
    rows = check_interfaces(ps)
    assert [r.iface for r in rows] == [c.iface for c in CONTRACTS] == [f"I{i}" for i in range(1, 11)]
    assert all(r.status != "warn" for r in rows), [(r.iface, [c.message for c in r.checks]) for r in rows]
    st = {r.iface: r.status for r in rows}
    assert st["I7"] == "open" and st["I9"] == "open"        # UMIX LO input and PA input not in the set


@pytest.mark.parametrize(("path", "value", "iface", "kind"), [
    ("rx.vga.rin_ohm", 20e3, "I4", "load_r"),
    ("rx.dmix.cin_f", 200e-15, "I2", "load_c"),
    ("rx.vga.out_cm_v", 0.62, "I5", "cm"),
    ("tx.dac.cm_v", 0.7, "I6", "cm"),
    ("lo.amp_vpp_diff", 1.5, "I3", "swing_range"),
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
    assert any(c.kind == "swing_rail" and c.status == "warn" for c in rows["I6"].checks)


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
    new, msgs = io.import_measured_csv(ps, text)
    assert new.rx.lna.measured == {"gain_db": 14.2} and new.rx.lna.source == "measured"
    assert new.rx.dmix.measured == {"iip3_vpk": 0.65} and new.rx.dmix.source == "measured"
    assert new.tx.pa.measured == {} and new.tx.pa.source == "budget"     # unit mismatch: skipped
    assert ps.rx.lna.measured == {}                                        # input unchanged
    assert len(msgs) == 4 and "2 block(s)" in msgs[0]
    assert rx_linearity(new, 0).iip3_dbm != rx_linearity(ps, 0).iip3_dbm
    kept, _ = io.import_measured_csv(ps, "rx.lna.gain_db,14.2\n", set_source=False)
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
