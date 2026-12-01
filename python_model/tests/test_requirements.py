"""Requirement checker, CLI, sensitivity and Monte Carlo (PLAN.md §7.5, §9, Phase 2)."""

import json
import time
from pathlib import Path

import pytest

from trxsim import cli
from trxsim.analysis import montecarlo, sensitivity
from trxsim.analysis.budget import compute_budget
from trxsim.analysis.requirements import (
    Requirement,
    evaluate,
    load_requirements,
    margin_of,
    status_of,
)
from trxsim.params import paths
from trxsim.params.io import load_default


@pytest.fixture(scope="module")
def ps():  # noqa: ANN201
    return load_default()


@pytest.fixture(scope="module")
def results(ps):  # noqa: ANN001, ANN201
    return evaluate(ps, compute_budget(ps))


def test_requirement_file_loads() -> None:
    reqs = load_requirements()
    ids = [r.id for r in reqs]
    for rid in ("SYS-06", "BUD-01", "BUD-02a", "BUD-05a", "SYS-08", "PA-18", "LO-12", "VGA-22c"):
        assert rid in ids
    assert len(ids) == len(set(ids))


def test_every_metric_resolves(results) -> None:  # noqa: ANN001
    assert [r.id for r in results if r.status == "open"] == []


def test_status_and_margin() -> None:
    assert margin_of(7.3, "<=", 7.5) == pytest.approx(0.2) and status_of(7.3, "<=", 7.5) == "met"
    assert status_of(10.0, "<", 10.0) == "not met"
    assert margin_of(-11.4, ">=", -12) == pytest.approx(0.6)
    assert margin_of(1.0, "in", (0.8, 1.2)) == pytest.approx(0.2)
    assert status_of(1.3, "in", (0.8, 1.2)) == "not met" and margin_of(1.3, "in", (0.8, 1.2)) < 0


def test_rx_requirements_met(results) -> None:  # noqa: ANN001
    st = {r.id: r.status for r in results}
    for rid in ("SYS-06", "BUD-01", "BUD-02a", "BUD-02b", "BUD-03a", "BUD-03b", "BUD-03c",
                "BUD-08", "BUD-09", "VGA-22a", "VGA-22b", "VGA-22c", "UMIX-12a", "UMIX-12b", "LO-12"):
        assert st[rid] == "met", rid
    # Owner decision 2026-12-01: the analytic IIP2 includes the DMIX LO-leak IM2, so the
    # default 3 mV leak at 0° gives 31.8 dBm and BUD-04 is not met by the preset.
    assert st["BUD-04"] == "not met"
    assert st["DMIX-15b"] == "met"


def test_measured_param_row(ps) -> None:  # noqa: ANN001
    p2 = paths.set_value(ps, "rx.lna.measured.gain_db", 13.5)
    p2 = paths.set_value(p2, "rx.lna.source", "measured")
    st = {r.id: r for r in evaluate(p2, compute_budget(p2))}
    assert st["LNA-13"].value == 13.5 and st["LNA-13"].status == "not met"


def test_open_and_waived(ps) -> None:  # noqa: ANN001
    reqs = [Requirement("X-1", "missing", "rx.nope", "<=", 1.0, "dB"),
            Requirement("BUD-01", "NF", "rx.nf_selected_db_maxgain", "<=", 1.0, "dB")]
    rr = {r.id: r for r in evaluate(ps, compute_budget(ps), reqs, waived={"BUD-01"})}
    assert rr["X-1"].status == "open" and rr["X-1"].margin is None
    assert rr["BUD-01"].status == "waived" and rr["BUD-01"].margin < 0


def test_budget_is_fast(ps) -> None:  # noqa: ANN001
    compute_budget(ps)
    t = time.perf_counter()
    for _ in range(20):
        compute_budget(ps)
    assert (time.perf_counter() - t) / 20 < 0.02  # target < 5 ms; loose bound for slow CI


def test_f_lo_mismatch_warning(ps) -> None:  # noqa: ANN001
    assert compute_budget(ps).warnings == ()
    p2 = paths.set_value(ps, "system.f_lo_hz", 6.1e9)
    assert any("f_lo_hz" in w for w in compute_budget(p2).warnings)


def test_cli_budget(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    out = tmp_path / "b.json"
    assert cli.main(["budget", "--pin", "-60", "--code", "20", "--json", str(out)]) == 0
    text = capsys.readouterr().out
    assert "BUD-02b" in text and "RX level plan" in text and "TX OP1dB cascade" in text
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["metrics"]["rx.code"] == 20.0
    assert any(r["id"] == "BUD-01" for r in data["requirements"])


def test_cli_bad_params(tmp_path: Path) -> None:
    bad = tmp_path / "bad.yaml"
    bad.write_text("rx:\n  lna:\n    gainn_db: 1.0\n", encoding="utf-8")
    assert cli.main(["budget", "--params", str(bad)]) == 2


def test_sensitivity_tornado(ps) -> None:  # noqa: ANN001
    rows = sensitivity.tornado(ps, ["rx.iip3_dbm_mingain"],
                               params=["rx.dmix.iip3_vpk", "rx.lna.gain_db", "rx.lna.nf_db"])
    by = {r.param: r for r in rows}
    assert "rx.lna.nf_db" not in by  # NF does not change IIP3
    assert by["rx.dmix.iip3_vpk"].derivative > 0 and by["rx.lna.gain_db"].derivative < 0
    assert abs(rows[0].delta) >= abs(rows[-1].delta)


def test_montecarlo_small(ps) -> None:  # noqa: ANN001
    res = montecarlo.run(ps, n=40, seed=3)
    varied = {p.path for p in res.varied}
    assert {"rx.lna.gain_db", "rx.dmix.conv_gain_db", "tx.pa.gain_db", "rx.vga.gain_min_db"} <= varied
    g = res.samples["rx.gain_db_maxcode"]
    assert g.shape == (40,) and g.std() > 0 and abs(g.mean() - 77.0) < 1.5
    assert 0.0 <= res.yield_by_req["BUD-03b"] < 1.0
    again = montecarlo.run(ps, n=40, seed=3)
    assert (again.samples["rx.gain_db_maxcode"] == g).all()
