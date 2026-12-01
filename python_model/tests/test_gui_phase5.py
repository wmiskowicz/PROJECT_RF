"""Phase 5 GUI entries (headless): every feature opens, runs its engine and shows a result."""

import numpy as np
import pytest
from gui_helpers import wait_until
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from trxsim.gui.main_window import MainWindow
from trxsim.params import io, paths


@pytest.fixture
def win(qapp, tmp_path):
    s = QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat)
    w = MainWindow(s)
    w._saved = w.ps.model_copy(deep=True)
    yield w
    for d in w._dialogs:
        worker = getattr(d, "worker", None)
        if worker is not None:
            worker.cancel()
            worker.wait(10000)
        d.close()
    if w.sweep_tab.worker is not None:
        w.sweep_tab.worker.wait(10000)
    w._saved = w.ps.model_copy(deep=True)
    w.close()


def test_analytic_sweep_tab(win):
    st = win.sweep_tab
    st.x_combo.setCurrentText("rx.dmix.iip3_vpk")
    st.start.setValue(0.4)
    st.stop.setValue(1.0)
    st.points.setValue(4)
    st.set_checked_y(["rx.iip3_dbm_mingain"])
    w = st.run()
    assert w is not None and wait_until(lambda: st.result is not None and not w.isRunning(), 20)
    r = st.result
    assert np.allclose(r.x, [0.4, 0.6, 0.8, 1.0]) and np.all(np.diff(r.y["rx.iip3_dbm_mingain"]) > 0)
    assert [ln.req_id for ln in r.limits["rx.iip3_dbm_mingain"]] == ["BUD-02b"]
    assert st.csv_btn.isEnabled() and len(st.plot.getPlotItem().listDataItems()) == 1


def test_sweep_x_defaults_and_csv(win, tmp_path):
    st = win.sweep_tab
    st.x_combo.setCurrentText("vga_code")
    assert st.start.value() == 0 and st.stop.value() == win.ps.rx.vga.code_max
    assert st.points.value() == win.ps.rx.vga.code_max + 1
    st.set_checked_y(["rx.gain_db"])
    w = st.run()
    assert wait_until(lambda: st.result is not None and not w.isRunning(), 20)
    st.export_csv(tmp_path / "s.csv")
    lines = (tmp_path / "s.csv").read_text().splitlines()
    assert lines[0] == "vga_code,rx.gain_db" and len(lines) == win.ps.rx.vga.code_max + 2


def test_simulated_sweep_tab(win):
    st = win.sweep_tab
    st.simulated.setChecked(True)
    st.x_combo.setCurrentText("pin_dbm")
    st.start.setValue(-70.0)
    st.stop.setValue(-60.0)
    st.points.setValue(2)
    st.set_checked_y(["rx_gain_db"])
    w = st.run()
    assert wait_until(lambda: st.result is not None and not w.isRunning(), 60)
    assert np.all(np.isfinite(st.result.y["rx_gain_db"]))


def test_sweep_needs_a_y(win):
    win.sweep_tab.set_checked_y([])
    assert win.sweep_tab.run() is None and "at least one" in win.sweep_tab.status.text()


def test_tone_plan_tab_and_use_for_simulation(win):
    tp = win.tone_tab
    assert tp.plan is not None and tp.plan.ok                    # default 3/4 MHz pair
    tp.set_pair("rx", 1e6, 2e6)                                   # the bad example
    assert not tp.plan.ok and "collision" in tp.flags.toPlainText()
    tp.set_pair("rx", 3e6, 4e6)
    tp.use_btn.click()
    s = win.stims["rx"]
    assert s.kind == "two_tone" and s.offset_hz == 3e6 and s.offset2_hz == 4e6
    tp.set_pair("tx", 1e6, 1.5e6)
    tp.use_btn.click()
    assert win.stims["tx"].kind == "two_tone" and win.stims["tx"].f2_bb_hz == 1.5e6 and win.mode == "tx"


def test_compare_dialog(win, tmp_path):
    win.ps = paths.set_value(win.ps, "rx.dmix.iip3_vpk", 0.6)
    d = win.compare_dialog()
    assert d.diff_table.rowCount() == 1 and d.diff_table.item(0, 0).text() == "rx.dmix.iip3_vpk"
    assert r"\change{" in d.change_text.toPlainText() and "0.6" in d.change_text.toPlainText()
    d.reason.setText("DMIX cannot reach 0.7 V")
    assert "DMIX cannot reach 0.7 V" in d.change_text.toPlainText()
    other = paths.set_value(io.load_default(), "tx.pa.op1db_dbm", 25.0)
    d.set_sets(io.load_default(), other, "defaults", "pa25")
    ids = [d.req_table.item(i, 0).text() for i in range(d.req_table.rowCount())]
    assert "BUD-05a" in ids


def test_monte_carlo_dialog(win):
    d = win.monte_carlo_dialog()
    d.n.setValue(60)
    w = d.run()
    assert wait_until(lambda: d.mc_result is not None and not w.isRunning(), 60)
    assert d.mc_result.n == 60 and d.yield_table.rowCount() == len(d.mc_result.yield_by_req) + 1
    assert d.yield_table.item(0, 0).text() == "ALL"
    assert any(p.getPlotItem().listDataItems() or p.getPlotItem().items for p in d.hists)


def test_sensitivity_dialog(win):
    d = win.sensitivity_dialog()
    d.metric_box.setCurrentText("rx.iip3_dbm_mingain")
    d.top.setValue(5)
    w = d.run()
    assert wait_until(lambda: d.rows and not w.isRunning(), 60)
    assert len(d.rows) == 5 and d.rows[0].param == "rx.lna.gain_db"
    assert d.table.rowCount() == 5


def test_interface_dialog(win):
    d = win.interface_dialog()
    assert d.table.rowCount() >= 10
    assert "1 interface(s) with warnings" in d.summary.text()       # I10 OP1dB (= BUD-05a)
    d.set_paramset(paths.set_value(win.ps, "rx.vga.rin_ohm", 20e3))
    assert "2 interface(s) with warnings" in d.summary.text()


def test_exports(win, tmp_path):
    p = win.export_latex(tmp_path / "t.tex")
    text = p.read_text(encoding="utf-8")
    assert r"\begin{tabularx}" in text and r"\req[met]{SYS-06}" in text
    h = win.export_html(tmp_path / "r.html", block=True)
    assert "data:image/png;base64," in h.read_text(encoding="utf-8")
    rows = win.copy_req_rows()
    assert QApplication.clipboard().text() == rows and rows.count(r"\req[") == len(win.req_results)


def test_import_csv(win, tmp_path):
    f = tmp_path / "m.csv"
    f.write_text("path,value,unit\nrx.dmix.iip3_vpk,0.5,V pk\n", encoding="utf-8")
    before = win.req_tab.row_for("BUD-02b")
    msgs = win.import_csv(f)
    assert "1 block(s)" in msgs[0]
    assert win.ps.rx.dmix.source == "measured" and win.ps.rx.dmix.measured == {"iip3_vpk": 0.5}
    assert win.dirty and win.windowTitle().endswith("*")
    assert win.req_tab.row_for("BUD-02b") != before        # requirements recomputed


def test_html_export_runs_in_worker(win, tmp_path):
    w = win.export_html(tmp_path / "bg.html")
    assert w is not None and wait_until(lambda: not w.isRunning() and (tmp_path / "bg.html").exists(), 30)


def test_close_stops_running_sweep(win):
    st = win.sweep_tab
    st.simulated.setChecked(True)
    st.x_combo.setCurrentText("pin_dbm")
    st.start.setValue(-80.0)
    st.stop.setValue(-30.0)
    st.points.setValue(40)
    st.set_checked_y(["rx_gain_db"])
    w = st.run()
    assert wait_until(lambda: "running" in st.status.text(), 5)
    win.stop_workers()
    assert not w.isRunning()


def test_sensitivity_cancel_button(win):
    d = win.sensitivity_dialog()
    w = d.run()
    d.cancel_btn.click()
    assert wait_until(lambda: not w.isRunning(), 60)
    assert "cancelled" in d.status.text() or d.rows