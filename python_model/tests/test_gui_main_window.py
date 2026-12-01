"""Phase 4 'Done when' as a test: edit, see BUD-02 change, simulate, save, reset, reload."""

import pytest
from gui_helpers import wait_until
from PySide6.QtCore import QEvent, QPointF, QSettings, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QLabel

from trxsim.gui.main_window import MainWindow
from trxsim.params import io
from trxsim.sim.signal import RxStimulus, TxStimulus


@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("TRXSIM_FAKE_SIM", "1")
    s = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    w = MainWindow(s)
    w.ps.sim.t_meas_s = 2e-6  # keep the fake runs short
    w._saved = w.ps.model_copy(deep=True)
    yield w
    w._saved = w.ps.model_copy(deep=True)  # never prompt on teardown
    w.close()


def _bud02b(w):
    return w.req_tab.row_for("BUD-02b")


def test_startup_state(win):
    assert not win.dirty and win.budget is not None and len(win.req_results) > 50
    assert win.windowTitle().endswith("(default)")
    assert not any(a.isEnabled() for a in win.phase5)  # Compare / Sweep / MC / Export disabled
    assert not win.tabs.isTabEnabled(win.tabs.indexOf(win.tabs.widget(5)))  # Sweeps placeholder


def test_edit_dmix_iip3_changes_bud02_after_debounce(win):
    before = _bud02b(win)
    assert before.status == "met"
    win.panel.show_block("rx.dmix")
    ed = win.panel.field_editor("iip3_vpk")
    ed.lineEdit().setText("0.3 V pk")
    ed.editingFinished.emit()
    assert win.dirty and win.windowTitle().endswith("*")
    assert win._debounce.pending                      # recompute is debounced, not synchronous
    assert _bud02b(win).value == before.value
    assert wait_until(lambda: _bud02b(win).value != before.value, 3.0)
    after = _bud02b(win)
    assert after.status == "not met" and after.value < before.value
    assert win.schematic.sc.blocks["rx.dmix"].status == "not met"
    # the same edit back to the default clears the dirty flag
    ed.lineEdit().setText("0.7 V pk")
    ed.editingFinished.emit()
    assert not win.dirty


def test_pin_and_vga_controls(win):
    win.pin_spin.setValue(-30.0)
    assert wait_until(lambda: win.budget.rx.pin_dbm == -30.0, 3.0)
    win.vga_mode.setCurrentIndex(1)
    win.vga_code.setValue(10)
    win.recompute()
    assert win.ps.rx.vga.code_mode == "manual" and win.budget.rx.code == 10 and win.dirty


def test_noise_convention_radio(win):
    win.rx_tab._radios["dsb"].setChecked(True)
    assert win.ps.system.noise_convention == "dsb" and win.dirty
    win.recompute()
    assert "dsb" in win.conv_label.text()


def test_waive_and_filter(win):
    n_unmet = sum(r.status == "not met" for r in win.req_results)
    assert n_unmet >= 1
    rid = next(r.id for r in win.req_results if r.status == "not met")
    win._toggle_waive(rid)
    assert win.req_tab.row_for(rid).status == "waived"
    win.req_tab.filter.setCurrentIndex(1)  # not met
    assert win.req_tab.proxy.rowCount() == n_unmet - 1
    win.req_tab.filter.setCurrentIndex(2)  # RX
    assert 0 < win.req_tab.proxy.rowCount() < len(win.req_results)


def test_rx_simulation_waveforms_and_spectrum(win):
    win.schematic.sc.set_probes({"lna_out", "adc_in"}, emit=True)
    done = []
    win.simulationFinished.connect(done.append)
    stim = RxStimulus(kind="tone", pin_dbm=-60.0, offset_hz=1e6)
    win.start_simulation("rx", stim, win.schematic.sc.probes(), show_progress=False)
    assert wait_until(lambda: done, 30.0) and done[0] is not None
    res = win.last_result
    assert set(res.signals) == {"lna_out", "adc_in"}
    assert win.wave_tab.selected_nodes() == ["lna_out", "adc_in"]
    assert len(win.wave_tab._curves["time"]) == 2 and len(win.wave_tab._curves["spectrum"]) == 2
    assert "FAKE" in win.sim_label.text()
    assert wait_until(lambda: win.worker.isFinished(), 5.0) and win.act_sim.isEnabled()
    win.wave_tab.env_check.setChecked(True)
    assert any(n.endswith("env") for n, _x, _y in win.wave_tab._curves["time"])
    win.wave_tab.tabs.setCurrentIndex(1)
    assert len(win.wave_tab.current_curves()) == 2


def test_waveform_csv_export(win, tmp_path):
    win.start_simulation("tx", TxStimulus(), {"tx_out"}, show_progress=False)
    assert wait_until(lambda: win.last_result is not None, 30.0)
    out = tmp_path / "w.csv"
    win.wave_tab.tabs.setCurrentIndex(0)
    win.wave_tab.write_csv(str(out))
    lines = out.read_text().splitlines()
    assert lines[0] == "trace,x,y" and len(lines) > 100 and lines[1].startswith("tx_out,")


def test_save_reset_open_roundtrip(win, tmp_path):
    win.ps.rx.dmix.iip3_vpk = 0.45
    win.ps.rx.lna.nf_db = 2.5
    win.on_params_changed()
    assert win.dirty
    path = tmp_path / "mine.yaml"
    assert win.save_path(path) and not win.dirty and win.path == path
    saved = io.load(path)
    assert saved.rx.dmix.iip3_vpk == pytest.approx(0.45)
    # reset to the LaTeX defaults: the file link stays, the set differs from the file
    win.reset_to_defaults()
    assert win.ps.rx.dmix.iip3_vpk == pytest.approx(0.7) and win.dirty
    assert win.panel._ps is win.ps
    assert wait_until(lambda: _bud02b(win).status == "met", 3.0)
    # reload the saved file (discard the reset)
    win._prompt_unsaved = lambda: "discard"
    assert win.open_path(path)
    assert win.ps.rx.dmix.iip3_vpk == pytest.approx(0.45) and win.ps.rx.lna.nf_db == 2.5
    assert not win.dirty and str(path) in win.recent_files()
    assert win.panel._ps is win.ps


def test_open_invalid_file_reports(win, tmp_path, monkeypatch):
    bad = tmp_path / "bad.yaml"
    bad.write_text("schema_version: 1\nrx:\n  lna:\n    gain_dbb: 3\n", encoding="utf-8")
    msgs = []
    monkeypatch.setattr(win, "_error", lambda t, m: msgs.append((t, m)))
    assert win.open_path(bad) is False
    assert msgs and "gain_dbb" in msgs[0][1]
    assert win.path is None


def test_unsaved_prompt_cancel_blocks_open(win, tmp_path):
    win.ps.rx.lna.nf_db = 3.0
    win.on_params_changed()
    win._prompt_unsaved = lambda: "cancel"
    p = tmp_path / "x.yaml"
    io.save(io.load_default(), p)
    assert win.open_path(p) is False and win.ps.rx.lna.nf_db == 3.0


def test_mode_switch_and_session(win, tmp_path):
    win.set_mode("tx")
    assert win.schematic.sc.blocks["rx.lna"].opacity() < 1.0
    win.stims["rx"].pin_dbm = -55.0
    win._save_stims()
    again = MainWindow(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat))
    assert again.stims["rx"].pin_dbm == -55.0
    again._saved = again.ps.model_copy(deep=True)
    again.close()


def test_real_engine_rx_tone_end_to_end(qapp, tmp_path, monkeypatch):
    """No fake: the real run_rx through the worker, waveform view populated (PLAN.md Phase 4)."""
    monkeypatch.delenv("TRXSIM_FAKE_SIM", raising=False)
    w = MainWindow(QSettings(str(tmp_path / "real.ini"), QSettings.Format.IniFormat))
    w.ps.sim.t_meas_s = 2e-6
    w._saved = w.ps.model_copy(deep=True)
    done = []
    w.simulationFinished.connect(done.append)
    w.schematic.sc.set_probes({"lna_out", "adc_in"}, emit=True)
    w.start_simulation("rx", RxStimulus(kind="tone", pin_dbm=-60.0, offset_hz=1e6),
                       w.schematic.sc.probes(), show_progress=False)
    assert wait_until(lambda: done, 120.0) and done[0] is not None
    res = w.last_result
    assert "fake" not in res.meta and set(res.signals) == {"lna_out", "adc_in"}
    assert "FAKE" not in w.sim_label.text()
    assert w.wave_tab.selected_nodes() == ["lna_out", "adc_in"]
    assert len(w.wave_tab._curves["time"]) == 2 and len(w.wave_tab._curves["spectrum"]) == 2
    # the spectrum covers only the measurement window and the legend names carry the unit
    names = [n for n, _x, _y in w.wave_tab._curves["spectrum"]]
    assert all("dBV" in n for n in names)
    assert w.wave_tab.const_label.text().startswith("RX EVM not available")
    w.wave_tab.win_combo.setCurrentIndex(1)  # bh4
    assert len(w.wave_tab._curves["spectrum"]) == 2
    w._saved = w.ps.model_copy(deep=True)
    w.close()


def test_noise_convention_from_settings_shows_dirty(qapp, tmp_path):
    ini = str(tmp_path / "conv.ini")
    s = QSettings(ini, QSettings.Format.IniFormat)
    s.setValue("noise_convention", "dsb")
    s.sync()
    w = MainWindow(QSettings(ini, QSettings.Format.IniFormat))
    assert w.ps.system.noise_convention == "dsb" and w.dirty and w.windowTitle().endswith("*")
    w.reset_to_defaults()  # same rule after a reset
    assert w.ps.system.noise_convention == "dsb" and w.dirty
    w._saved = w.ps.model_copy(deep=True)
    w.close()


def test_chip_tooltip_and_click_select_row(win):
    win.panel.show_block("rx.dmix")
    chip = win.panel.findChild(QLabel, "chip_iip3_vpk")
    tip = chip.toolTip()
    assert "DMIX-15a" in tip and "limit:" in tip and "0.7" in tip
    win.tabs.setCurrentWidget(win.wave_tab)
    ev = QMouseEvent(QEvent.Type.MouseButtonPress, QPointF(1, 1), Qt.MouseButton.LeftButton,
                     Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier)
    chip.mousePressEvent(ev)
    assert win.tabs.currentWidget() is win.req_tab
    sel = win.req_tab.view.selectionModel().selectedRows()
    assert sel and sel[0].data() in ("DMIX-15a", "DMIX-15b")
