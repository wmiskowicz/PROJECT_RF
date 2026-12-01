"""Widget tests (headless, QT_QPA_PLATFORM=offscreen; no pytest-qt)."""

import time

import pytest
from gui_helpers import wait_until

from trxsim.gui.dialogs import SimDialog
from trxsim.gui.form_model import PANEL_PATHS
from trxsim.gui.property_panel import PropertyPanel
from trxsim.gui.schematic import NODE_DEFS, SchematicView
from trxsim.gui.widgets import Debouncer, EngSpinBox
from trxsim.gui.workers import SimRequest, SimWorker
from trxsim.params import io
from trxsim.sim.signal import NODES, RxStimulus, TxStimulus


@pytest.fixture(autouse=True)
def _app(qapp):
    return qapp


def test_eng_spin_box_parses_and_emits():
    sb = EngSpinBox("F")
    got = []
    sb.valueChanged.connect(got.append)
    sb.setValue(80e-15)
    assert sb.lineEdit().text() == "80 fF" and got == []  # setValue is silent
    sb.lineEdit().setText("1.5 pF")
    sb.editingFinished.emit()
    assert sb.value() == pytest.approx(1.5e-12) and got == [pytest.approx(1.5e-12)]
    sb.lineEdit().setText("garbage")
    sb.editingFinished.emit()
    assert sb.value() == pytest.approx(1.5e-12) and sb.lineEdit().text() == "1.5 pF"  # reverted
    sb.stepBy(1)
    assert sb.value() > 1.5e-12


def test_eng_spin_box_limits_and_plain_unit():
    sb = EngSpinBox("dB", minimum=0.0, maximum=10.0, step=0.5, decimals=2)
    sb.setValue(3.0)
    sb.stepBy(2)
    assert sb.value() == 4.0 and sb.lineEdit().text() == "4.00"
    sb.lineEdit().setText("99")
    sb.editingFinished.emit()
    assert sb.value() == 10.0


def test_debouncer_collapses_bursts():
    d = Debouncer(60)
    n = []
    d.fired.connect(lambda: n.append(1))
    for _ in range(6):
        d.trigger()
        time.sleep(0.005)
    assert d.pending and n == []
    assert wait_until(lambda: n, 2.0)
    time.sleep(0.15)
    wait_until(lambda: False, 0.1)
    assert n == [1] and not d.pending
    d.trigger()
    d.flush()
    assert n == [1, 1]


def test_property_panel_builds_every_block():
    ps = io.load_default()
    panel = PropertyPanel(ps)
    for p in PANEL_PATHS:
        panel.show_block(p)
        assert panel.path == p and panel.field_editor(next(iter(panel._editors))) is not None


def test_property_panel_edit_reset_and_measured():
    ps = io.load_default()
    panel = PropertyPanel(ps)
    hits = []
    panel.paramsChanged.connect(lambda: hits.append(1))
    panel.show_block("rx.dmix")
    ed = panel.field_editor("iip3_vpk")
    assert ed.lineEdit().text() == "700 mV pk" and panel.chip_text("iip3_vpk") == "DMIX-15"
    ed.lineEdit().setText("0.3")
    ed.editingFinished.emit()
    assert ps.rx.dmix.iip3_vpk == pytest.approx(0.3) and hits == [1]
    assert panel._reset_btns["iip3_vpk"].isHidden() is False
    assert panel._reset_btns["conv_gain_db"].isHidden() is True
    panel._reset_btns["iip3_vpk"].click()
    assert ps.rx.dmix.iip3_vpk == pytest.approx(0.7) and ed.lineEdit().text() == "700 mV pk"
    # switches
    panel.field_editor("ideal").setChecked(True)
    assert ps.rx.dmix.ideal is True
    # measured mode shows the second column and writes the measured dict
    panel.field_editor("source").setCurrentText("measured")
    assert ps.rx.dmix.source == "measured" and "conv_gain_db" in panel._meas_edits
    me = panel._meas_edits["conv_gain_db"]
    me.setText("7.5")
    me.editingFinished.emit()
    assert ps.rx.dmix.measured == {"conv_gain_db": 7.5}
    me.setText("")
    me.editingFinished.emit()
    assert ps.rx.dmix.measured == {}


def test_property_panel_choice_int_bool():
    ps = io.load_default()
    panel = PropertyPanel(ps)
    panel.show_block("rx.vga")
    panel.field_editor("code_mode").setCurrentText("manual")
    assert ps.rx.vga.code_mode == "manual"
    panel.field_editor("code").setValue(12)
    assert ps.rx.vga.code == 12
    panel.show_block("sim")
    panel.field_editor("flicker_enabled").setChecked(True)
    assert ps.sim.flicker_enabled is True


def test_schematic_probes():
    v = SchematicView()
    seen = []
    v.probesChanged.connect(seen.append)
    blocks = []
    v.blockSelected.connect(blocks.append)
    assert {n.name for n in NODE_DEFS} == set(NODES)
    v.sc.toggle_probe("lna_out")
    v.sc.toggle_probe("adc_in")
    assert v.sc.probes() == {"lna_out", "adc_in"} and seen[-1] == {"lna_out", "adc_in"}
    v.sc.toggle_probe("lna_out")
    assert v.sc.probes() == {"adc_in"}
    v.sc.set_probes({"tx_out"})
    assert v.sc.probes() == {"tx_out"} and v.sc.nodes["tx_out"].probed and not v.sc.nodes["adc_in"].probed
    v.sc.blockSelected.emit("rx.lna")
    assert blocks == ["rx.lna"]
    v.sc.set_mode("tx")
    assert v.sc.blocks["rx.lna"].opacity() < 1.0 and v.sc.blocks["tx.pa"].opacity() == 1.0
    assert v.sc.blocks["lo"].opacity() == 1.0


def test_worker_runs_and_cancels(monkeypatch):
    monkeypatch.setenv("TRXSIM_FAKE_SIM", "1")
    ps = io.load_default()
    ps.sim.t_meas_s = 2e-6
    ok, prog = [], []
    w = SimWorker(SimRequest("rx", ps, RxStimulus(), {"lna_out", "adc_in"}))
    w.succeeded.connect(ok.append)
    w.progress.connect(lambda b, f: prog.append(b))
    w.start()
    assert wait_until(lambda: ok, 20) and set(ok[0].signals) == {"lna_out", "adc_in"} and prog
    w.wait()

    cancelled = []
    w2 = SimWorker(SimRequest("tx", ps, TxStimulus(), None))
    w2.cancelled.connect(lambda: cancelled.append(1))
    w2.cancel()  # cancel before the first block
    w2.start()
    assert wait_until(lambda: cancelled, 20)
    w2.wait()


def test_sim_dialog_stimulus_roundtrip():
    ps = io.load_default()
    stims = {"rx": RxStimulus(), "tx": TxStimulus()}
    dlg = SimDialog(ps, "rx", stims, {"lna_out"})
    dlg.kind_combo.setCurrentText("two_tone")
    s = dlg.current_stim()
    assert s.kind == "two_tone" and s.pin_dbm == -60.0 and s.offset2_hz == 4e6
    w, _opt, _ = dlg._widgets["pin_dbm"]
    w.lineEdit().setText("-45")
    w.editingFinished.emit()
    assert dlg.current_stim().pin_dbm == -45.0
    assert dlg.probes() == {"lna_out"}
    dlg.all_cb.setChecked(True)
    assert dlg.probes() is None
    assert "Snapped" in dlg.info.text() and "MHz" in dlg.info.text()
    dlg.tx_radio.setChecked(True)
    assert dlg.mode == "tx" and dlg.current_stim().kind == "tone"
    dlg.rx_radio.setChecked(True)
    assert dlg.all_stims()["rx"].pin_dbm == -45.0  # kept across the mode switch
    assert dlg.sim_overrides()["t_meas_s"] == pytest.approx(ps.sim.t_meas_s)
