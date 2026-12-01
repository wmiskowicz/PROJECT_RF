"""Regression tests for the Phase 2 review findings and the frozen interfaces."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from trxsim import cli
from trxsim.analysis import filters, montecarlo
from trxsim.analysis.budget import compute_budget
from trxsim.analysis.requirements import evaluate
from trxsim.analysis.tx_cascade import tx_budget
from trxsim.params import paths
from trxsim.params.io import load_default
from trxsim.sim import engine
from trxsim.sim.signal import INTERFACE_ALIASES, NODES, RxStimulus, SimResult, TxStimulus, resolve_node


@pytest.fixture(scope="module")
def ps():  # noqa: ANN201
    return load_default()


def test_tx_requirement_status_with_defaults(ps) -> None:  # noqa: ANN001
    """Records the current analytic status of the TX rows (owner decision pending on 05a/SYS-08).

    The §7.4 cascade gives a chain OP1dB of 20.96 dBm (PA 24.0, DRV 26.1, UMIX 28.0 dBm at
    the antenna), so BUD-05a (>= 24 dBm) and SYS-08 (back-off >= 8 dB) are not met.
    """
    st = {r.id: r.status for r in evaluate(ps, compute_budget(ps))}
    assert st["BUD-05b"] == "met" and st["BUD-06"] == "met" and st["PA-18"] == "met"
    assert st["BUD-05a"] == "not met" and st["SYS-08"] == "not met"
    assert st["LO-12"] == "met" and st["LO-12c"] == "met"
    assert st["LO-12b"] == "not met"  # f_max/div = 6.35 GHz < 6.45 GHz


def test_requirement_parent_and_parameter(ps) -> None:  # noqa: ANN001
    rr = {r.id: r for r in evaluate(ps, compute_budget(ps))}
    assert rr["BUD-05a"].ref == "SYS-08" and rr["BUD-05a"].parameter == "TX chain OP1dB"
    assert all(r.parameter for r in rr.values())


def test_ideal_pa_does_not_fail_bud05b(ps) -> None:  # noqa: ANN001
    tx = tx_budget(paths.set_value(ps, "tx.pa.ideal", True))
    assert tx.prepa_margin_db_min == math.inf


def test_nested_metrics(ps) -> None:  # noqa: ANN001
    m = compute_budget(ps, pin_dbm=-60.0, code=20).metrics()
    assert m["rx.noise.code"] == 20.0
    assert "rx.noise.nf_ssb_folded_db" in m and "rx.linearity.iip3_dbm" in m
    assert m["rx.noise_maxgain.nf_project_db"] == pytest.approx(m["rx.nf_selected_db_maxgain"])


def test_level_plan_p1db_column_keeps_minus30_code(ps) -> None:  # noqa: ANN001
    # integrator.tex: at -22 dBm with the gain still set for -30 dBm -> 710 mVpp at the ADC
    col = compute_budget(ps).rx.level_plan.columns[2]
    assert col.pin_dbm == -22.0 and col.code == 1
    assert col.node("adc_in").vpp == pytest.approx(0.710, rel=0.02)


def test_lo_band_edges(ps) -> None:  # noqa: ANN001
    lo = compute_budget(ps).lo
    assert 0.0 <= lo.vtune_at_tune_min_v <= 1.1
    assert lo.vtune_at_tune_max_v > 1.1 and not lo.tune_range_ok


def test_group_delay_finite_at_dc(ps) -> None:  # noqa: ANN001
    for zpk in (filters.ac_zpk(ps.rx.ac), filters.rlc_bandpass_zpk(6e9, 7.0, 2)):
        assert np.all(np.isfinite(filters.group_delay(zpk, [0.0, 1e3, 6e9])))


def test_montecarlo_keeps_agc_law(ps) -> None:  # noqa: ANN001
    res = montecarlo.run(ps, n=60, seed=5)
    err = res.samples["rx.agc_error_db_worst"]
    assert err.max() > 1.0  # gain spread is no longer hidden by the AGC
    assert set(res.samples["rx.agc_code_pin_min"]) == {27.0}


def test_json_is_standard(tmp_path: Path, ps) -> None:  # noqa: ANN001
    p = tmp_path / "ideal.yaml"
    from trxsim.params.io import save

    save(paths.set_value(ps, "tx.pa.ideal", True), p)
    out = tmp_path / "o.json"
    assert cli.main(["budget", "--params", str(p), "--json", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "Infinity" not in text and "NaN" not in text
    json.loads(text)


def test_frozen_sim_interface(ps) -> None:  # noqa: ANN001
    assert resolve_node("I5") == "adc_in" and set(INTERFACE_ALIASES.values()) <= set(NODES)
    with pytest.raises(KeyError):
        resolve_node("I11")
    with pytest.raises(ValueError):
        RxStimulus(kind="tone", nope=1)
    assert TxStimulus().kind == "tone"
    # Phase 3: the stubs are implemented; the frozen signatures return a SimResult
    rx = engine.run_rx(ps, RxStimulus(), probes={"adc_in"}, progress=lambda b, f: True)
    assert isinstance(rx, SimResult) and set(rx.signals) == {"adc_in"}
    assert isinstance(engine.run_tx(ps, TxStimulus(), probes={"tx_out"}), SimResult)
