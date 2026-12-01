"""GUI logic that needs no window: form generation, eng parsing, status mapping, fake sim."""

import numpy as np
import pytest

from trxsim.analysis import compute_budget, evaluate
from trxsim.gui import fake_sim, sim_backend
from trxsim.gui.dialogs import estimate_run, snapped_frequency, unit_from_name
from trxsim.gui.form_model import PANEL_PATHS, field_specs, get_by_path, grouped, req_matches
from trxsim.gui.status import block_status, blocks_for_req, format_limit, req_domain
from trxsim.gui.waveform_view import amp_to_db, amplitude_spectrum, pick_markers, span_range
from trxsim.gui.widgets import format_eng, parse_eng, split_unit
from trxsim.params import io
from trxsim.params.schema import GROUPS, BlockBase, LnaParams, ParamSet, VgaParams
from trxsim.sim import engine
from trxsim.sim.signal import RX_NODES, TX_NODES, RxStimulus, SimCancelled, TxStimulus

OHM = "Ω"
MICRO = "µ"


# ---- engineering notation -------------------------------------------------------------
@pytest.mark.parametrize("text,unit,expected", [
    ("80 fF", "F", 80e-15), ("80f", "F", 80e-15), ("6 GHz", "Hz", 6e9), ("6G", "Hz", 6e9),
    ("6e9", "Hz", 6e9), ("1.5 MHz", "Hz", 1.5e6), ("500k", "Hz", 500e3), (f"2 k{OHM}", OHM, 2000.0),
    ("700 mV pk", "V pk", 0.7), ("0.7", "V pk", 0.7), ("3m", "V pk", 3e-3), (f"10 {MICRO}s", "s", 10e-6),
    ("2 us", "s", 2e-6), ("-12.5", "dBm", -12.5), ("-12.5 dBm", "dBm", -12.5), ("4,5", "dB", 4.5),
    ("100 MHz/V", "Hz/V", 100e6), ("1e-6", "s", 1e-6),
])
def test_parse_eng(text, unit, expected):
    assert parse_eng(text, unit) == pytest.approx(expected, rel=1e-12)


@pytest.mark.parametrize("text,unit", [("", "Hz"), ("abc", "Hz"), ("1 x", "dB"), ("--3", "dB")])
def test_parse_eng_errors(text, unit):
    with pytest.raises(ValueError):
        parse_eng(text, unit)


@pytest.mark.parametrize("v,unit,text", [
    (80e-15, "F", "80 fF"), (6e9, "Hz", "6 GHz"), (0.7, "V pk", "700 mV pk"), (2000.0, OHM, f"2 k{OHM}"),
    (0.0, "Hz", "0 Hz"), (12.7e9, "Hz", "12.7 GHz"), (1.0, "dB", "1"),
])
def test_format_eng(v, unit, text):
    assert format_eng(v, unit) == text


@pytest.mark.parametrize("v,unit", [(80e-15, "F"), (5.5e6, "Hz"), (3e-3, "V pk"), (1e-6, "s"), (12.7e9, "Hz")])
def test_eng_round_trip(v, unit):
    assert parse_eng(format_eng(v, unit, digits=6), unit) == pytest.approx(v, rel=1e-5)


def test_split_unit():
    assert split_unit("V pk") == ("V", " pk")
    assert split_unit("dB") is None and split_unit("Hz") == ("Hz", "")


# ---- form generation from the metadata ----------------------------------------------------
def test_field_specs_from_metadata():
    specs = {s.name: s for s in field_specs(LnaParams)}
    g = specs["gain_db"]
    assert (g.unit, g.req, g.group, g.kind, g.step) == ("dB", "LNA-13", "Gain", "float", 0.1)
    assert specs["q_loaded"].assumption is True
    assert specs["gain_tol_db"].tol_of == "gain_db"
    for sw in BlockBase.model_fields:
        assert sw not in specs


@pytest.mark.parametrize("path", PANEL_PATHS)
def test_every_panel_model_yields_specs(path):
    model = get_by_path(ParamSet(), path)
    specs = field_specs(type(model))
    names = {s.name for s in specs}
    expected = {n for n in type(model).model_fields if n not in BlockBase.model_fields}
    expected -= {"schema_version"}
    assert names == expected
    assert {s.kind for s in specs} <= {"float", "int", "bool", "choice", "str"}
    order = [g for g, _ in grouped(specs)]
    assert order == [g for g in GROUPS if g in order]


def test_choice_and_int_kinds():
    sp = {s.name: s for s in field_specs(VgaParams)}
    assert sp["code_mode"].kind == "choice" and sp["code_mode"].choices == ("agc", "manual")
    assert sp["code"].kind == "int" and sp["code"].maximum == 31


def test_req_matches():
    assert req_matches("LNA-15", "LNA-15a") and req_matches("LNA-15", "LNA-15")
    assert not req_matches("LNA-1", "LNA-15a") and not req_matches(None, "LNA-15")


# ---- status mapping ---------------------------------------------------------------------
def test_blocks_for_req():
    assert blocks_for_req("LNA-15a") == ("rx.lna",)
    assert blocks_for_req("VGA-22b") == ("rx.lpf",)
    assert blocks_for_req("VGA-03") == ("rx.ac",)
    assert blocks_for_req("VGA-13a") == ("rx.vga",)
    assert blocks_for_req("UMIX-12a") == ("tx.bpf",)
    assert blocks_for_req("BUD-01") == ("rx.lna", "rx.dmix", "rx.vga", "rx.adc")
    assert blocks_for_req("LO-12b") == ("lo",)
    assert blocks_for_req("XYZ-1") == ()


def test_block_status_and_domain():
    ps = io.load_default()
    reqs = evaluate(ps, compute_budget(ps, -60.0))
    assert block_status(reqs)["rx.lna"] == "met"
    ps.rx.dmix.iip3_vpk = 0.2
    reqs2 = evaluate(ps, compute_budget(ps, -60.0))
    st2 = block_status(reqs2)
    assert st2["rx.dmix"] == "not met" and st2["rx.lna"] == "not met"  # BUD-02 covers both
    assert {req_domain(r) for r in reqs} == {"rx", "tx", "other"}
    assert req_domain(next(r for r in reqs if r.id == "LNA-13")) == "rx"
    assert format_limit("<=", 7.5, "dB").endswith("7.5 dB")
    assert "..." in format_limit("in", (14.0, 16.0), "dB")


# ---- fake simulator ---------------------------------------------------------------------
def test_fake_rx_all_nodes_metadata():
    ps = io.load_default()
    res = fake_sim.run_rx(ps, RxStimulus(kind="two_tone", offset_hz=3e6, offset2_hz=4e6), None, None)
    assert set(res.signals) == set(RX_NODES)
    for n, s in res.signals.items():
        assert s.node == n and s.data.ndim == 1 and s.data.size > 100
    assert res.signals["lna_out"].domain == "rf" and res.signals["lna_out"].fs == ps.sim.fs_rf_hz
    assert res.signals["adc_in"].domain == "bb" and res.signals["adc_in"].fs == ps.sim.fs_bb_hz
    assert res.signals["adc_out"].domain == "digital" and res.signals["adc_out"].unit == "code"
    for k in ("mode", "snapped", "run_time_s", "seed", "t_settle_s", "t_meas_s", "warnings"):
        assert k in res.meta
    assert res.meta["mode"] == "rx"


def test_fake_two_tones_at_snapped_frequencies():
    ps = io.load_default()
    res = fake_sim.run_rx(ps, RxStimulus(kind="two_tone", pin_dbm=-60, offset_hz=3.04e6, offset2_hz=4e6),
                          {"adc_in"}, None)
    s = res.signals["adc_in"]
    f, amp = amplitude_spectrum(s.data, s.fs)
    top = f[np.argsort(amp)[-2:]]
    assert set(np.round(top / 1e6, 1)) == {3.0, 4.0}  # 3.04 MHz snaps to the 100 kHz grid


def test_fake_tx_and_probes():
    ps = io.load_default()
    res = fake_sim.run_tx(ps, TxStimulus(), {"I10", "dac_out"}, None)
    assert set(res.signals) == {"tx_out", "dac_out"} and res.meta["mode"] == "tx"
    assert res.signals["tx_out"].domain == "rf"
    assert set(fake_sim.run_tx(ps, TxStimulus(), None, None).signals) == set(TX_NODES)


def test_fake_progress_and_cancel():
    ps = io.load_default()
    seen = []
    fake_sim.run_rx(ps, RxStimulus(), {"lna_out", "adc_in"}, lambda b, f: seen.append((b, f)) or True)
    assert [b for b, _ in seen][:2] == ["lna_out", "adc_in"] and all(0 <= f <= 1 for _, f in seen)
    with pytest.raises(SimCancelled):
        fake_sim.run_rx(ps, RxStimulus(), None, lambda b, f: False)


def test_fake_modulated_has_constellation():
    res = fake_sim.run_rx(io.load_default(), RxStimulus(kind="modulated"), {"adc_in"}, None)
    assert np.iscomplexobj(res.meta["constellation"]) and res.meta["evm_pct"] > 0


def test_backend_env_forces_fake(monkeypatch):
    monkeypatch.setenv("TRXSIM_FAKE_SIM", "1")

    def boom(*a, **k):
        raise AssertionError("the real simulator must not be called")

    monkeypatch.setattr(engine, "run_rx", boom)
    res = sim_backend.run_rx(io.load_default(), RxStimulus(), {"lna_out"}, None)
    assert res.meta["fake"] is True


def test_backend_falls_back_on_not_implemented(monkeypatch):
    monkeypatch.delenv("TRXSIM_FAKE_SIM", raising=False)

    def ni(*a, **k):
        raise NotImplementedError

    monkeypatch.setattr(engine, "run_rx", ni)
    monkeypatch.setattr(engine, "run_tx", ni)
    assert sim_backend.run_rx(io.load_default(), RxStimulus(), {"lna_out"}, None).meta["fake"]
    assert sim_backend.run_tx(io.load_default(), TxStimulus(), {"tx_out"}, None).meta["fake"]
    monkeypatch.setattr(sim_backend, "FAKE_FALLBACK", False)
    with pytest.raises(NotImplementedError):
        sim_backend.run_rx(io.load_default(), RxStimulus(), None, None)


# ---- dialog and waveform helpers -------------------------------------------------------------
def test_estimate_and_units():
    ps = io.load_default()
    est = estimate_run(ps, "rx", {"lna_out", "adc_in"}, RxStimulus(offset_hz=1.04e6, kind="tone"))
    assert est["snapped"]["f1"] == pytest.approx(1.0e6) and est["n_probes"] == 2
    assert est["n_rf"] == round(48e9 * 10e-6) and est["mem_mb"] > 0
    assert snapped_frequency(3.04e6, 10e-6) == pytest.approx(3.0e6)
    assert unit_from_name("pin_dbm") == "dBm" and unit_from_name("offset_hz") == "Hz"
    assert unit_from_name("amp_vpk") == "V pk" and unit_from_name("n_symbols") == ""


def test_spectrum_amplitude_and_markers():
    fs, n = 240e6, 2400
    t = np.arange(n) / fs
    x = 0.1 * np.cos(2 * np.pi * 3e6 * t) + 0.01 * np.cos(2 * np.pi * 7e6 * t)
    f, a = amplitude_spectrum(x, fs)
    assert a[np.argmin(abs(f - 3e6))] == pytest.approx(0.1, rel=1e-3)
    db, unit = amp_to_db(a, "adc_in")
    assert unit == "dBV pk"
    m = pick_markers(f, db, n=2)
    assert [round(p[0] / 1e6) for p in m] == [3, 7]
    assert m[0][2] == pytest.approx(0.0) and m[1][2] == pytest.approx(-20.0, abs=0.5)
    dbm, u = amp_to_db(np.array([0.1]), "tx_out")  # 0.1 V pk into 50 ohm = -10 dBm
    assert u == "dBm" and dbm[0] == pytest.approx(-10.0, abs=1e-9)
    assert span_range("Auto", 6e9) is None and span_range("LO +/- 50 MHz", 6e9) == (5.95e9, 6.05e9)
