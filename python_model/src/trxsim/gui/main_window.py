"""Main window (PLAN.md §12.1): toolbar, schematic, property panel, tabs, status bar, session."""

from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QCloseEvent
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDockWidget, QDoubleSpinBox, QFileDialog, QLabel, QMainWindow, QMenu,
    QMessageBox, QPlainTextEdit, QProgressDialog, QSpinBox, QSplitter, QTabWidget, QToolBar, QToolButton,
    QWidget,
)

from trxsim.analysis import compute_budget, evaluate, load_requirements
from trxsim.analysis.results import BudgetResults, ReqResult
from trxsim.gui.budget_view import LevelPlanTab, RequirementsTab, RxBudgetTab, TxBudgetTab
from trxsim.gui.dialogs import SimDialog
from trxsim.gui.phase5 import CompareDialog, InterfaceDialog, MonteCarloDialog, SensitivityDialog, TonePlanView
from trxsim.gui.sweep_view import SweepView
from trxsim.gui.form_model import BLOCK_TITLES, get_by_path
from trxsim.gui.property_panel import PropertyPanel
from trxsim.gui.schematic import SchematicView, badges_for
from trxsim.gui.status import block_status, block_summary
from trxsim.gui.waveform_view import WaveformView
from trxsim.gui.widgets import Debouncer
from trxsim.gui.workers import SimRequest, SimWorker, TaskWorker
from trxsim.params import io
from trxsim.params.schema import BLOCK_PATHS, ParamSet
from trxsim.sim.signal import RxStimulus, SimResult, TxStimulus

MAX_RECENT = 8


class MainWindow(QMainWindow):
    """The trxsim main window."""

    #: Emitted after every analytic recompute (tests, status).
    budgetUpdated = Signal()
    #: Emitted when a simulation run ends (result or None).
    simulationFinished = Signal(object)

    def __init__(self, settings: QSettings | None = None, ps: ParamSet | None = None) -> None:
        super().__init__()
        self.settings = settings if settings is not None else QSettings("trxsim", "trxsim-gui")
        self.ps: ParamSet = ps if ps is not None else io.load_default()
        self.path: Path | None = None
        self._saved: ParamSet = self.ps.model_copy(deep=True)
        self.mode = "rx"
        self.pin_dbm = -60.0
        self.waived: set[str] = set()
        self.reqs = load_requirements()
        self.budget: BudgetResults | None = None
        self.req_results: list[ReqResult] = []
        self.last_result: SimResult | None = None
        self.worker: SimWorker | None = None
        self._run_alpha = 0.25
        self.stims: dict[str, RxStimulus | TxStimulus] = self._load_stims()
        if ps is None:
            self._apply_saved_convention(self.ps)  # _saved stays as loaded: the set shows dirty

        self._debounce = Debouncer(150, self)
        self._debounce.fired.connect(self.recompute)

        self._build_ui()
        self._build_menu_and_toolbar()
        self._restore_geometry()
        self.recompute()
        self._update_title()

    # ====================================================================================
    # UI construction
    # ====================================================================================
    def _build_ui(self) -> None:
        self.schematic = SchematicView()
        self.panel = PropertyPanel(self.ps)
        self.req_tab = RequirementsTab()
        self.rx_tab = RxBudgetTab()
        self.tx_tab = TxBudgetTab()
        self.level_tab = LevelPlanTab()
        self.wave_tab = WaveformView()
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)

        self.tabs = QTabWidget()
        for w, name in ((self.req_tab, "Requirements"), (self.rx_tab, "RX budget"), (self.tx_tab, "TX budget"),
                        (self.level_tab, "Level plan"), (self.wave_tab, "Waveforms")):
            self.tabs.addTab(w, name)
        provider = lambda: (self.ps, self.pin_dbm)  # noqa: E731
        self.sweep_tab = SweepView(provider)
        self.tone_tab = TonePlanView(provider)
        self.tabs.addTab(self.sweep_tab, "Sweeps")
        self.tabs.addTab(self.tone_tab, "Tone plan")
        self.tone_tab.useForSimulation.connect(self.use_tone_pair)
        self._dialogs: list[QWidget] = []
        self._export_worker: TaskWorker | None = None
        self.tabs.addTab(self.log_view, "Log")

        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.schematic)
        split.addWidget(self.tabs)
        split.setSizes([380, 520])
        self.setCentralWidget(split)

        self.dock = QDockWidget("Properties", self)
        self.dock.setObjectName("properties_dock")
        self.dock.setWidget(self.panel)
        self.dock.setMinimumWidth(380)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, self.dock)

        self.file_label = QLabel()
        self.conv_label = QLabel()
        self.sim_label = QLabel("no simulation yet")
        sb = self.statusBar()
        sb.addWidget(self.file_label, 1)
        sb.addPermanentWidget(self.conv_label)
        sb.addPermanentWidget(self.sim_label)

        self.schematic.blockSelected.connect(self.panel.show_block)
        self.schematic.blockSelected.connect(self.schematic.select_block)
        self.panel.pathChanged.connect(self.schematic.select_block)
        self.panel.paramsChanged.connect(self.on_params_changed)
        self.panel.requirementClicked.connect(self._goto_requirement)
        self.rx_tab.conventionChanged.connect(self._set_convention)
        self.req_tab.waiveToggled.connect(self._toggle_waive)

    def _build_menu_and_toolbar(self) -> None:
        self.act_open = QAction("Open...", self, shortcut="Ctrl+O", triggered=self.open_dialog)
        self.act_save = QAction("Save", self, shortcut="Ctrl+S", triggered=self.save)
        self.act_save_as = QAction("Save As...", self, shortcut="Ctrl+Shift+S", triggered=self.save_as)
        self.act_reset = QAction("Reset to LaTeX", self, triggered=self.reset_to_defaults)
        self.act_quit = QAction("Quit", self, shortcut="Ctrl+Q", triggered=self.close)
        self.act_sim = QAction("▶ Simulate...", self, shortcut="F5", triggered=self.simulate_dialog)
        self.act_compare = QAction("Compare...", self, triggered=self.compare_dialog)
        self.act_sweep = QAction("Sweep...", self, triggered=lambda: self.tabs.setCurrentWidget(self.sweep_tab))
        self.act_mc = QAction("Monte Carlo...", self, triggered=self.monte_carlo_dialog)
        self.act_sens = QAction("Sensitivity (tornado)...", self, triggered=self.sensitivity_dialog)
        self.act_iface = QAction("Interface check...", self, triggered=self.interface_dialog)
        self.act_tones = QAction("Tone plan", self, triggered=lambda: self.tabs.setCurrentWidget(self.tone_tab))
        self.act_latex = QAction("LaTeX tables...", self, triggered=lambda: self.export_latex())
        self.act_html = QAction("HTML report...", self, triggered=lambda: self.export_html())
        self.act_copy_req = QAction("Copy \\req rows", self, triggered=self.copy_req_rows)
        self.act_import = QAction("Import measured CSV...", self, triggered=lambda: self.import_csv())
        self.export_menu = QMenu("Export", self)
        for a in (self.act_latex, self.act_html, self.act_copy_req):
            self.export_menu.addAction(a)

        fm = self.menuBar().addMenu("&File")
        for a in (self.act_open, self.act_save, self.act_save_as, self.act_reset):
            fm.addAction(a)
        self.recent_menu = fm.addMenu("Recent files")
        fm.addSeparator()
        fm.addAction(self.act_import)
        fm.addMenu(self.export_menu)
        fm.addSeparator()
        fm.addAction(self.act_quit)
        self._rebuild_recent()
        tm = self.menuBar().addMenu("&Tools")
        for a in (self.act_compare, self.act_sweep, self.act_tones, self.act_mc, self.act_sens, self.act_iface):
            tm.addAction(a)

        tb = QToolBar("Main")
        tb.setObjectName("main_toolbar")
        tb.setMovable(False)
        self.addToolBar(tb)
        for a in (self.act_open, self.act_save, self.act_save_as, self.act_reset, self.act_compare):
            tb.addAction(a)
        tb.addSeparator()
        tb.addWidget(QLabel(" Mode: "))
        grp = QActionGroup(self)
        self.act_rx = QAction("RX", self, checkable=True, checked=True)
        self.act_tx = QAction("TX", self, checkable=True)
        for a, m in ((self.act_rx, "rx"), (self.act_tx, "tx")):
            grp.addAction(a)
            a.triggered.connect(lambda _c=False, mm=m: self.set_mode(mm))
            tb.addAction(a)
        tb.addSeparator()
        tb.addWidget(QLabel(" Pin "))
        self.pin_spin = QDoubleSpinBox()
        self.pin_spin.setRange(-130.0, 10.0)
        self.pin_spin.setDecimals(1)
        self.pin_spin.setSingleStep(1.0)
        self.pin_spin.setSuffix(" dBm")
        self.pin_spin.setValue(self.pin_dbm)
        self.pin_spin.setKeyboardTracking(False)
        self.pin_spin.valueChanged.connect(self._pin_changed)
        tb.addWidget(self.pin_spin)
        tb.addWidget(QLabel("  VGA "))
        self.vga_mode = QComboBox()
        self.vga_mode.addItems(["AGC", "Manual"])
        self.vga_code = QSpinBox()
        self.vga_code.setRange(0, 31)
        self.vga_mode.currentIndexChanged.connect(self._vga_changed)
        self.vga_code.valueChanged.connect(self._vga_changed)
        tb.addWidget(self.vga_mode)
        tb.addWidget(self.vga_code)
        self.agc_label = QLabel()
        tb.addWidget(self.agc_label)
        self._sync_vga_controls()
        tb.addSeparator()
        tb.addAction(self.act_sim)
        tb.addAction(self.act_sweep)
        tb.addAction(self.act_mc)
        exp_btn = QToolButton()
        exp_btn.setText("Export...")
        exp_btn.setMenu(self.export_menu)
        exp_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        tb.addWidget(exp_btn)

    # ====================================================================================
    # Parameter edits and recompute
    # ====================================================================================
    def on_params_changed(self) -> None:
        """Called after any edit of the parameter set: update the dirty flag, debounce the recompute."""
        self._update_title()
        self._debounce.trigger()

    def recompute(self) -> None:
        """Analytic budget and requirements (cheap; runs in the GUI thread)."""
        self._debounce._timer.stop()
        try:
            res = compute_budget(self.ps, self.pin_dbm)
            reqs = evaluate(self.ps, res, self.reqs, waived=self.waived)
        except Exception as err:  # noqa: BLE001 - a bad value must not kill the window
            self.log(f"budget error: {type(err).__name__}: {err}")
            self.statusBar().showMessage(f"budget error: {err}", 8000)
            return
        self.budget, self.req_results = res, reqs
        self.req_tab.set_results(reqs)
        self.rx_tab.set_data(self.ps, res)
        self.tx_tab.set_data(res)
        self.level_tab.set_data(res)
        self.panel.set_requirements(self.reqs, reqs)
        self._update_schematic()
        self.tone_tab.update_plan()
        self.conv_label.setText(f"NF convention: {self.ps.system.noise_convention}")
        self.agc_label.setText(f"  code {res.rx.code}")
        for w in res.warnings:
            self.log(f"warning: {w}")
        self.budgetUpdated.emit()

    def _update_schematic(self) -> None:
        summaries = block_summary(self.ps, self.budget)
        status = block_status(self.req_results)
        badges = {p: badges_for(get_by_path(self.ps, p)) for p in BLOCK_PATHS}
        self.schematic.update_blocks(summaries, status, badges)
        tips: dict[str, str] = {}
        if self.budget:
            col = self.budget.rx.level_plan.columns[-1]
            for n in col.nodes:
                tips[n.node] = f"Pin {col.pin_dbm:g} dBm: {n.vpp * 1e3:.4g} mVpp diff (code {col.code})"
            for r in self.budget.tx.rows:
                dbm = f", {r.dbm:.2f} dBm" if r.dbm is not None else ""
                tips[r.node] = f"nominal: {r.vpk * 1e3:.4g} mV pk{dbm}"
        self.schematic.update_node_tips(tips)

    def _pin_changed(self, v: float) -> None:
        self.pin_dbm = float(v)
        self._debounce.trigger()

    def _sync_vga_controls(self) -> None:
        v = self.ps.rx.vga
        for w in (self.vga_mode, self.vga_code):
            w.blockSignals(True)
        self.vga_mode.setCurrentIndex(0 if v.code_mode == "agc" else 1)
        self.vga_code.setMaximum(max(31, v.code_max))
        self.vga_code.setValue(v.code)
        self.vga_code.setEnabled(v.code_mode == "manual")
        for w in (self.vga_mode, self.vga_code):
            w.blockSignals(False)

    def _vga_changed(self, _v: int = 0) -> None:
        v = self.ps.rx.vga
        v.code_mode = "agc" if self.vga_mode.currentIndex() == 0 else "manual"
        v.code = int(self.vga_code.value())
        self.vga_code.setEnabled(v.code_mode == "manual")
        if self.panel.path == "rx.vga":
            self.panel.refresh_values()
        self.on_params_changed()

    def _set_convention(self, key: str) -> None:
        if self.ps.system.noise_convention != key:
            self.ps.system.noise_convention = key  # type: ignore[assignment]
            if self.panel.path == "system":
                self.panel.refresh_values()
            self.settings.setValue("noise_convention", key)
            self.on_params_changed()

    def _goto_requirement(self, req_id: str) -> None:
        self.tabs.setCurrentWidget(self.req_tab)
        self.req_tab.filter.setCurrentIndex(0)
        self.req_tab.select_id(req_id)

    def _toggle_waive(self, req_id: str) -> None:
        self.waived ^= {req_id}
        self.recompute()

    def set_mode(self, mode: str) -> None:
        """Switch RX / TX (TDD): grey out the other row."""
        self.mode = mode
        self.act_rx.setChecked(mode == "rx")
        self.act_tx.setChecked(mode == "tx")
        self.schematic.sc.set_mode(mode)

    # ====================================================================================
    # Files, dirty flag
    # ====================================================================================
    @property
    def dirty(self) -> bool:
        """True when the parameter set differs from the last saved / loaded state."""
        return self.ps != self._saved

    def _update_title(self) -> None:
        name = self.path.name if self.path else "latex_v0_4 (default)"
        star = "*" if self.dirty else ""
        self.setWindowTitle(f"trxsim - {name}{star}")
        self.file_label.setText(f"{name}{star}")

    def _set_paramset(self, ps: ParamSet, path: Path | None, saved: ParamSet | None) -> None:
        self.ps = ps
        self.path = path
        self._saved = saved if saved is not None else ps.model_copy(deep=True)
        self.panel.set_paramset(ps)
        self._sync_vga_controls()
        self.recompute()
        self._update_title()

    def _prompt_unsaved(self) -> str:
        """Ask Save / Discard / Cancel. Returns ``"save"``, ``"discard"`` or ``"cancel"``."""
        box = QMessageBox(self)
        box.setWindowTitle("Unsaved changes")
        box.setText("The parameter set has unsaved changes.")
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("Discard", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        b = box.clickedButton()
        return "save" if b is save else "discard" if b is discard else "cancel"

    def _maybe_save(self) -> bool:
        """True when it is fine to drop the current set (saved, discarded)."""
        if not self.dirty:
            return True
        ans = self._prompt_unsaved()
        if ans == "cancel":
            return False
        if ans == "save":
            return self.save()
        return True

    def _error(self, title: str, text: str) -> None:
        self.log(f"{title}: {text}")
        QMessageBox.critical(self, title, text)

    def open_dialog(self) -> None:
        """File > Open."""
        start = self.settings.value("last_dir", "", type=str)
        path, _ = QFileDialog.getOpenFileName(self, "Open parameter set", start, "YAML (*.yaml *.yml)")
        if path:
            self.open_path(path)

    def open_path(self, path: str | Path) -> bool:
        """Load a YAML parameter set. Returns False when cancelled or invalid."""
        if not self._maybe_save():
            return False
        try:
            ps = io.load(path)
        except (io.ParamsError, OSError, ValueError) as err:
            self._error("Cannot open file", str(err))
            return False
        self._set_paramset(ps, Path(path), None)
        self._add_recent(str(path))
        self.log(f"opened {path}")
        return True

    def save(self) -> bool:
        """File > Save (Save As when the set has no file yet)."""
        if self.path is None:
            return self.save_as()
        return self.save_path(self.path)

    def save_as(self) -> bool:
        """File > Save As."""
        start = self.settings.value("last_dir", "", type=str)
        path, _ = QFileDialog.getSaveFileName(self, "Save parameter set", start, "YAML (*.yaml *.yml)")
        return bool(path) and self.save_path(path)

    def save_path(self, path: str | Path) -> bool:
        """Write the parameter set to ``path`` and clear the dirty flag."""
        try:
            io.save(self.ps, path)
        except OSError as err:
            self._error("Cannot save file", str(err))
            return False
        self.path = Path(path)
        self._saved = self.ps.model_copy(deep=True)
        self.settings.setValue("last_dir", str(self.path.parent))
        self._add_recent(str(path))
        self._update_title()
        self.log(f"saved {path}")
        return True

    def _apply_saved_convention(self, ps: ParamSet) -> None:
        """Apply the NF convention stored in QSettings (owner decision: the set then shows dirty)."""
        conv = self.settings.value("noise_convention", "", type=str)
        if conv in ("project", "ssb_folded", "dsb"):
            ps.system.noise_convention = conv  # type: ignore[assignment]

    def reset_to_defaults(self) -> None:
        """Replace the parameter set by the bundled LaTeX defaults (the file link is kept)."""
        fresh = io.load_default()
        self._apply_saved_convention(fresh)
        # the saved snapshot stays, so the flag shows whether the file differs from the defaults
        self._set_paramset(fresh, self.path, self._saved)
        self.log("reset to the LaTeX defaults (latex_v0_4)")

    def _add_recent(self, path: str) -> None:
        rec = [p for p in self.recent_files() if p != path]
        rec.insert(0, path)
        self.settings.setValue("recent", rec[:MAX_RECENT])
        self._rebuild_recent()

    def recent_files(self) -> list[str]:
        """Recent files, newest first."""
        v = self.settings.value("recent", [])
        if isinstance(v, str):
            v = [v]
        return [str(p) for p in (v or [])]

    def _rebuild_recent(self) -> None:
        self.recent_menu.clear()
        for p in self.recent_files():
            a = self.recent_menu.addAction(p)
            a.triggered.connect(lambda _c=False, pp=p: self.open_path(pp))
        self.recent_menu.setEnabled(bool(self.recent_files()))

    # ====================================================================================
    # Simulation
    # ====================================================================================
    def _load_stims(self) -> dict[str, RxStimulus | TxStimulus]:
        out: dict[str, RxStimulus | TxStimulus] = {"rx": RxStimulus(), "tx": TxStimulus()}
        for key, cls in (("rx", RxStimulus), ("tx", TxStimulus)):
            txt = self.settings.value(f"stim_{key}", "", type=str)
            if txt:
                try:
                    out[key] = cls.model_validate(json.loads(txt))
                except (ValueError, TypeError):
                    pass
        return out

    def _save_stims(self) -> None:
        for k, s in self.stims.items():
            self.settings.setValue(f"stim_{k}", s.model_dump_json())

    def simulate_dialog(self) -> None:
        """Toolbar > Simulate...: ask for the stimulus, then run in the worker thread."""
        if self.worker is not None and self.worker.isRunning():
            return
        dlg = SimDialog(self.ps, self.mode, self.stims, self.schematic.sc.probes(), self)
        if dlg.exec() != SimDialog.DialogCode.Accepted:
            return
        self.stims = dlg.all_stims()
        self._save_stims()
        mode = dlg.mode
        self.start_simulation(mode, dlg.current_stim(), dlg.probes(), dlg.sim_overrides())

    def start_simulation(self, mode: str, stim: RxStimulus | TxStimulus, probes: set[str] | None,
                         sim_overrides: dict | None = None, show_progress: bool = True) -> SimWorker:
        """Start a run on a private copy of the parameter set. Returns the worker."""
        ps = self.ps.model_copy(deep=True)
        for k, v in (sim_overrides or {}).items():
            setattr(ps.sim, k, v)
        worker = SimWorker(SimRequest(mode, ps, stim, probes), self)
        self.worker = worker
        self._sim_mode = mode
        self._run_alpha = float(stim.rrc_alpha)  # of the stimulus actually run
        self.act_sim.setEnabled(False)
        self.log(f"simulation started: {mode.upper()} {stim.kind}, probes: "
                 f"{'all' if probes is None else ', '.join(sorted(probes)) or 'none'}")
        self._progress: QProgressDialog | None = None
        if show_progress:
            pd = QProgressDialog("Simulating...", "Cancel", 0, 100, self)
            pd.setWindowModality(Qt.WindowModality.WindowModal)
            pd.setMinimumDuration(400)
            pd.canceled.connect(worker.cancel)
            worker.progress.connect(lambda blk, f: (pd.setLabelText(f"Simulating {blk}..."), pd.setValue(int(100 * f))))
            self._progress = pd
        worker.succeeded.connect(self._sim_done)
        worker.cancelled.connect(lambda: self._sim_end(None, "simulation cancelled"))
        worker.failed.connect(lambda msg: self._sim_end(None, f"simulation failed: {msg}", error=True))
        worker.finished.connect(self._worker_finished)
        worker.start()
        return worker

    def _worker_finished(self) -> None:
        self.act_sim.setEnabled(True)
        if self._progress is not None:
            self._progress.close()
            self._progress = None

    def _sim_done(self, res: SimResult) -> None:
        self.last_result = res
        rt = res.meta.get("run_time_s")
        self.sim_label.setText(f"last run: {rt:.2f} s" if rt is not None else "last run: done")
        if res.meta.get("fake"):
            self.sim_label.setText(self.sim_label.text() + " (FAKE simulator)")
        for w in res.meta.get("warnings", []):
            self.log(f"sim warning: {w}")
        snapped = res.meta.get("snapped")
        if snapped:
            self.log(f"snapped frequencies: {snapped}")
        self.log(f"simulation done: {', '.join(res.signals)}")
        probes = list(res.signals)
        preferred = [n for n in ("lna_out", "adc_in", "tx_out", "pa_in") if n in probes]
        self.wave_tab.set_result(res, self.ps.lo.f_hz, (preferred or probes)[:2],
                                 rrc_alpha=self._run_alpha)
        self.tabs.setCurrentWidget(self.wave_tab)
        self.simulationFinished.emit(res)

    def _sim_end(self, res: SimResult | None, msg: str, error: bool = False) -> None:
        self.log(msg)
        self.statusBar().showMessage(msg.splitlines()[0], 8000)
        if error:
            QMessageBox.critical(self, "Simulation failed", msg)
        self.simulationFinished.emit(None)

    # ====================================================================================
    # Phase 5: compare, Monte Carlo, sensitivity, interfaces, export, CSV import, tone plan
    # ====================================================================================
    def _show(self, dlg: QWidget) -> QWidget:
        self._dialogs = [d for d in self._dialogs if d.isVisible()] + [dlg]
        dlg.show()
        return dlg

    def compare_dialog(self) -> CompareDialog:
        """Tools > Compare: current set vs. the defaults or a file."""
        return self._show(CompareDialog(self.ps, self))  # type: ignore[return-value]

    def monte_carlo_dialog(self) -> MonteCarloDialog:
        """Tools > Monte Carlo (on a copy of the current set)."""
        return self._show(MonteCarloDialog(self.ps, self))  # type: ignore[return-value]

    def sensitivity_dialog(self) -> SensitivityDialog:
        """Tools > Sensitivity (tornado)."""
        return self._show(SensitivityDialog(self.ps, self))  # type: ignore[return-value]

    def interface_dialog(self) -> InterfaceDialog:
        """Tools > Interface check."""
        return self._show(InterfaceDialog(self.ps, self))  # type: ignore[return-value]

    def _save_name(self, title: str, default: str, filt: str) -> str:
        start = self.settings.value("last_dir", "", type=str)
        path, _ = QFileDialog.getSaveFileName(self, title, str(Path(start) / default) if start else default, filt)
        return path

    def export_latex(self, path: str | Path | None = None) -> Path | None:
        """Export > LaTeX tables (budget and results, \\req rows, cascades)."""
        from trxsim import __version__
        from trxsim.report.latex_export import full_export
        path = path or self._save_name("Export LaTeX tables", "trxsim_tables.tex", "LaTeX (*.tex)")
        if not path:
            return None
        p = Path(path)
        p.write_text(full_export(self.ps, None, __version__), encoding="utf-8")
        self.log(f"LaTeX tables written to {p}")
        return p

    def export_html(self, path: str | Path | None = None, block: bool = False) -> Path | TaskWorker | None:
        """Export > HTML report (with the spectra of the last simulation).

        The matplotlib rendering runs in a :class:`TaskWorker` (PLAN.md §0 rule 8); with
        ``block=True`` it runs here and the path is returned (tests, scripts).
        """
        from trxsim.report import html_report
        path = path or self._save_name("Export HTML report", "trxsim_report.html", "HTML (*.html)")
        if not path:
            return None
        last = self.last_result
        sims = [last] if last is not None and not last.meta.get("fake") else []
        ps = self.ps.model_copy(deep=True)
        if block:
            p = html_report.write(path, ps, sims=sims)
            self.log(f"HTML report written to {p}")
            return p
        if self._export_worker is not None and self._export_worker.isRunning():
            return None
        w = TaskWorker(lambda _progress, _cancel: html_report.write(path, ps, sims=sims), self)
        w.succeeded.connect(lambda p: (self.log(f"HTML report written to {p}"),
                                       self.statusBar().showMessage(f"HTML report written to {p}", 8000)))
        w.failed.connect(lambda msg: self._error("HTML export failed", msg.splitlines()[0]))
        self._export_worker = w
        self.statusBar().showMessage("writing the HTML report…")
        w.start()
        return w

    def copy_req_rows(self) -> str:
        """Export > Copy \\req rows to the clipboard."""
        from trxsim.report.latex_export import requirements_rows
        text = requirements_rows(self.req_results)
        QApplication.clipboard().setText(text)
        self.statusBar().showMessage(f"{len(self.req_results)} \\req rows copied", 5000)
        return text

    def import_csv(self, path: str | Path | None = None) -> list[str]:
        """File > Import measured CSV (``path,value[,unit]``) into the current set."""
        if path is None:
            start = self.settings.value("last_dir", "", type=str)
            path, _ = QFileDialog.getOpenFileName(self, "Import measured values", start, "CSV (*.csv *.txt)")
            if not path:
                return []
        try:
            new, msgs = io.import_measured_csv(self.ps, Path(path))
        except OSError as err:
            self._error("Cannot import CSV", str(err))
            return []
        self.ps = new
        self.panel.set_paramset(new)
        self.on_params_changed()
        self.recompute()
        for m in msgs:
            self.log(f"CSV import: {m}")
        self.statusBar().showMessage(msgs[0], 8000)
        return msgs

    def use_tone_pair(self, mode: str, f1: float, f2: float) -> None:
        """Tone plan > Use for simulation: store a two-tone stimulus with these frequencies."""
        if mode == "rx":
            self.stims["rx"] = self.stims["rx"].model_copy(update={"kind": "two_tone", "offset_hz": f1, "offset2_hz": f2})
        else:
            self.stims["tx"] = self.stims["tx"].model_copy(update={"kind": "two_tone", "f_bb_hz": f1, "f2_bb_hz": f2})
        self._save_stims()
        self.set_mode(mode)
        msg = f"{mode.upper()} two-tone stimulus set: {f1 / 1e6:g} / {f2 / 1e6:g} MHz (Simulate... to run)"
        self.log(msg)
        self.statusBar().showMessage(msg, 8000)

    # ====================================================================================
    # Misc
    # ====================================================================================
    def log(self, text: str) -> None:
        """Append a line to the Log tab."""
        self.log_view.appendPlainText(text)

    def stop_workers(self, timeout_ms: int = 30000) -> None:
        """Cancel and wait for every background thread (simulation, sweep, MC, tornado, export).

        A QThread that is still running when its owner is destroyed aborts the process.
        """
        workers = [self.worker, self.sweep_tab.worker, self._export_worker]
        workers += [getattr(d, "worker", None) for d in self._dialogs]
        for w in workers:
            if w is not None and w.isRunning():
                w.cancel()
        for w in workers:
            if w is not None and w.isRunning():
                w.wait(timeout_ms)

    def _restore_geometry(self) -> None:
        g = self.settings.value("geometry")
        s = self.settings.value("state")
        if g is not None:
            self.restoreGeometry(g)
        else:
            self.resize(1500, 950)
        if s is not None:
            self.restoreState(s)

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        self.stop_workers()
        if not self._maybe_save():
            event.ignore()
            return
        self.settings.setValue("geometry", self.saveGeometry())
        self.settings.setValue("state", self.saveState())
        self.settings.setValue("noise_convention", self.ps.system.noise_convention)
        self._save_stims()
        event.accept()


BLOCK_TITLES  # re-exported for tests
