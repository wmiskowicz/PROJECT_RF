"""GUI logic that needs no window: form generation, eng parsing, status mapping, fake sim."""

import numpy as np
import pytest

from trxsim.analysis import compute_budget, evaluate
from trxsim.gui import fake_sim, sim_backend
from trxsim.gui.dialogs import coherence_warnings, estimate_run, snapped_frequency, unit_from_name
from trxsim.gui.form_model import PANEL_PATHS, field_specs, get_by_path, grouped, req_matches
from trxsim.gui.status import block_status, blocks_for_req, format_limit, req_domain
from trxsim.gui.waveform_view import (
    REAL_MIXER_CAVEAT, WaveformView, evm_caveat, level_at, pick_markers, span_range, spectrum_unit,
    tx_constellation, wanted_frequency,
)
from trxsim.gui.widgets import format_eng, parse_eng, split_unit
from trxsim.params import io
from trxsim.params.schema import GROUPS, BlockBase, LnaParams, ParamSet, VgaParams
from trxsim.sim import engine, measure
from trxsim.sim.signal import RX_NODES, TX_NODES, RxStimulus, Signal, SimCancelled, TxStimulus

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
    assert res.meta["snapped"]["offset_hz"] == pytest.approx(3.0e6) and res.meta["snapped"]["f_lo_hz"] > 5e9
    s = res.signals["adc_in"]
    assert s.duration == pytest.approx(ps.sim.t_settle_s + ps.sim.t_meas_s, rel=1e-3)  # whole record
    sp = measure.spectrum(s, res.meta["t_meas_s"], "rect", "lin")
    top = sp.f_hz[np.argsort(sp.value)[-2:]]
    assert set(np.round(top / 1e6, 1)) == {3.0, 4.0}


def test_fake_tone_has_no_second_tone():
    res = fake_sim.run_rx(io.load_default(), RxStimulus(kind="tone", pin_dbm=-60, offset_hz=3e6), {"adc_in"}, None)
    s = res.signals["adc_in"]
    t_meas = res.meta["t_meas_s"]
    assert abs(measure.tone_amp(s, 3e6, t_meas)) > 100 * abs(measure.tone_amp(s, 4e6, t_meas))
    assert set(res.meta["snapped"]) == {"f_lo_hz", "offset_hz"}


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


def test_backend_env_forces_fake(monkeypatch):
    monkeypatch.setenv("TRXSIM_FAKE_SIM", "1")

    def boom(*a, **k):
        raise AssertionError("the real simulator must not be called")

    monkeypatch.setattr(engine, "run_rx", boom)
    res = sim_backend.run_rx(io.load_default(), RxStimulus(), {"lna_out"}, None)
    assert res.meta["fake"] is True


def test_backend_default_is_the_real_engine(monkeypatch):
    """Fake is opt-in: no fallback by default, NotImplementedError propagates."""
    monkeypatch.delenv("TRXSIM_FAKE_SIM", raising=False)
    assert sim_backend.FAKE_FALLBACK is False

    def ni(*a, **k):
        raise NotImplementedError

    monkeypatch.setattr(engine, "run_rx", ni)
    with pytest.raises(NotImplementedError):
        sim_backend.run_rx(io.load_default(), RxStimulus(), None, None)
    monkeypatch.setattr(sim_backend, "FAKE_FALLBACK", True)
    assert sim_backend.run_rx(io.load_default(), RxStimulus(), {"lna_out"}, None).meta["fake"]


# ---- dialog and waveform helpers -------------------------------------------------------------
def test_estimate_and_units():
    ps = io.load_default()
    est = estimate_run(ps, "rx", {"lna_out", "adc_in"}, RxStimulus(offset_hz=1.04e6, kind="tone"))
    assert est["snapped"]["f1"] == pytest.approx(1.0e6) and est["n_probes"] == 2
    assert est["n_rf"] == round(48e9 * 10e-6) and est["mem_mb"] > 0
    assert snapped_frequency(3.04e6, 10e-6) == pytest.approx(3.0e6)
    assert unit_from_name("pin_dbm") == "dBm" and unit_from_name("offset_hz") == "Hz"
    assert unit_from_name("amp_vpk") == "V pk" and unit_from_name("n_symbols") == ""


def _two_tone_signal():
    fs, n = 240e6, 2400
    t = np.arange(n) / fs
    x = 0.1 * np.cos(2 * np.pi * 3e6 * t) + 0.01 * np.cos(2 * np.pi * 7e6 * t) + 0.02
    return Signal(x, fs, 0.0, "bb", "adc_in")


def test_markers_use_measure_spectrum_and_wanted_reference():
    sig = _two_tone_signal()
    sp = measure.spectrum(sig, 10e-6, "rect", "dBV")
    assert sp.value[0] == pytest.approx(20 * np.log10(0.02), abs=1e-6)  # DC stays in bin 0
    m = pick_markers(sp.f_hz, sp.value, n=3)
    assert {round(p[0] / 1e6) for p in m} == {0, 3, 7}
    # dBc relative to the wanted tone (7 MHz here), not to the strongest peak
    ref = level_at(sp.f_hz, sp.value, 7e6)
    m = pick_markers(sp.f_hz, sp.value, n=3, ref_db=ref)
    by_f = {round(p[0] / 1e6): p[2] for p in m}
    assert by_f[7] == pytest.approx(0.0, abs=1e-6) and by_f[3] == pytest.approx(20.0, abs=0.01)
    assert level_at(sp.f_hz, sp.value, 1e9) is None
    assert spectrum_unit("tx_out") == "dBm50" and spectrum_unit("adc_in") == "dBV"


def test_wanted_frequency_mapping():
    rx = {"mode": "rx", "snapped": {"f_lo_hz": 6e9, "offset_hz": 3e6, "offset2_hz": 4e6}}
    assert wanted_frequency(rx, "adc_in", "bb") == 3e6
    assert wanted_frequency(rx, "lna_out", "rf") == 6e9 + 3e6
    assert wanted_frequency(rx, "adc_out", "digital") == 3e6
    assert wanted_frequency(rx, "lo_rx", "rf") == 6e9
    tx = {"mode": "tx", "snapped": {"f_lo_hz": 6e9, "f_bb_hz": 1e6}}
    assert wanted_frequency(tx, "dac_out", "bb") == 1e6
    assert wanted_frequency(tx, "tx_out", "rf") == 6e9 + 1e6
    assert wanted_frequency({"mode": "rx", "snapped": {"f_lo_hz": 6e9}}, "adc_in", "bb") is None


def test_coherence_warnings():
    ps = io.load_default()
    assert coherence_warnings(ps) == []
    ps.sim.fs_bb_hz = 247e6
    ps.lo.f_hz = 6.00000005e9
    w = " ".join(coherence_warnings(ps))
    assert "fs_rf / fs_bb" in w and "f_LO" in w


# ---- real engine (no fake) ------------------------------------------------------------------
def test_real_engine_rx_tone_wanted_marker_is_0_dbc():
    ps = io.load_default()
    ps.sim.t_meas_s = 2e-6
    res = engine.run_rx(ps, RxStimulus(kind="tone", pin_dbm=-60.0, offset_hz=1e6), {"lna_out", "adc_in"}, None)
    assert "fake" not in res.meta
    for node in ("lna_out", "adc_in"):
        sig = measure.volts(res, node)
        sp = measure.spectrum(sig, res.meta["t_meas_s"], "rect", "dBV")
        f0 = wanted_frequency(res.meta, node, sig.domain)
        ref = level_at(sp.f_hz, sp.value, f0)
        top = pick_markers(sp.f_hz, sp.value, n=1, ref_db=ref)[0]
        assert top[0] == pytest.approx(f0, abs=sp.f_hz[1]) and top[2] == pytest.approx(0.0, abs=0.01)


def test_real_engine_tx_evm_constellation():
    ps = io.load_default()
    stim = TxStimulus(kind="modulated", modulation="qam16", symbol_rate_hz=10e6, f_bb_hz=0.0)
    # the public run_tx drives one real mixer: both sidebands, so the EVM is large by construction
    res = engine.run_tx(ps, stim, {"tx_out"}, None)
    info = tx_constellation(res, stim.rrc_alpha)
    assert info is not None and info["evm"].evm_pct > 30.0 and info["ideal"].size == 16
    # an ideal I/Q drive (simulator option) gives a clean constellation near the reference points
    res = engine.simulate_tx(ps, stim, {"tx_out"}, quadrature=True)
    info = tx_constellation(res, stim.rrc_alpha)
    assert info is not None and 0.0 < info["evm"].evm_pct < 30.0
    assert info["rx"].size > 20
    d = np.min(np.abs(info["rx"][:, None] - info["ideal"][None, :]), axis=1)
    assert np.median(d) < 0.25
    # a tone run has no reference
    res2 = engine.run_tx(ps, TxStimulus(), {"tx_out"}, None)
    assert tx_constellation(res2, 0.25) is None


def test_evm_caveat_real_mixer_vs_quadrature(qapp):
    ps = io.load_default()
    stim = TxStimulus(kind="modulated", modulation="qam16", symbol_rate_hz=10e6, f_bb_hz=0.0)
    real = engine.run_tx(ps, stim, {"tx_out"}, None)
    iq = engine.simulate_tx(ps, stim, {"tx_out"}, quadrature=True)
    assert not real.meta["quadrature"] and iq.meta["quadrature"] is True
    assert evm_caveat(real.meta) == REAL_MIXER_CAVEAT and "100 %" in REAL_MIXER_CAVEAT
    assert "not a modulation-quality figure" in REAL_MIXER_CAVEAT and "Phase 6" in REAL_MIXER_CAVEAT
    assert evm_caveat(iq.meta) is None
    v = WaveformView()
    v.set_result(real, 6e9)
    txt = v.const_label.text()
    assert txt.startswith("EVM = ") and REAL_MIXER_CAVEAT in txt  # number is shown, with the caveat
    v.set_result(iq, 6e9)
    assert v.const_label.text().startswith("EVM = ") and "100 %" not in v.const_label.text()
    assert "Real mixer" not in v.const_label.text()


def test_wanted_frequency_uses_abs_at_baseband():
    m = {"mode": "rx", "snapped": {"f_lo_hz": 6e9, "offset_hz": -1e6}}
    assert wanted_frequency(m, "adc_in", "bb") == 1e6
    assert wanted_frequency(m, "adc_out", "digital") == 1e6
    assert wanted_frequency(m, "lna_out", "rf") == 6e9 - 1e6


def test_waveform_plots_draw_points_for_microsecond_records(qapp):
    """Regression: auto-downsampling against the [0, 1] s start-up view drew 0 points (empty plot)."""
    ps = io.load_default()
    res = engine.run_rx(ps, RxStimulus(kind="tone", pin_dbm=-60), {"adc_out", "lna_out"}, None)
    v = WaveformView()
    v.resize(1200, 700)
    v.show()
    for check in (["adc_out"], ["lna_out"], ["adc_out", "lna_out"]):
        v.set_result(res, ps.lo.f_hz, check)
        qapp.processEvents()
        t_end = max(float(res.signals[n].t[-1]) for n in check)
        x0, x1 = v.time_plot.getPlotItem().vb.viewRange()[0]
        assert x0 == pytest.approx(0.0, abs=1e-9) and x1 == pytest.approx(t_end, rel=1e-6)
        for plot in (v.time_plot, v.spec_plot):
            items = plot.getPlotItem().listDataItems()[: len(check)] if plot is v.time_plot else \
                [c for c in plot.getPlotItem().listDataItems() if c.getData()[0] is not None
                 and len(c.getData()[0]) > 10]
            assert items and all(len(c.getData()[0]) > 100 for c in items)
    v.close()
