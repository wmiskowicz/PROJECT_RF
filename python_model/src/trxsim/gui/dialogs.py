"""Simulation dialog (PLAN.md §12.6): stimulus, timing, switches, probes, run estimate."""

from __future__ import annotations

import typing
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QListWidget, QListWidgetItem, QRadioButton, QSpinBox, QVBoxLayout, QWidget,
)

from trxsim.gui.nodes import NODE_DOMAIN
from trxsim.gui.widgets import EngSpinBox
from trxsim.params.schema import ParamSet
from trxsim.sim.dsp import is_int
from trxsim.sim.signal import RX_NODES, TX_NODES, RxStimulus, TxStimulus

#: Stimulus fields shown per mode and kind.
_MOD = ["modulation", "symbol_rate_hz", "rrc_alpha", "n_symbols"]
STIM_FIELDS: dict[str, dict[str, list[str]]] = {
    "rx": {
        "tone": ["pin_dbm", "offset_hz"],
        "two_tone": ["pin_dbm", "offset_hz", "offset2_hz"],
        "tone_plus_blocker": ["pin_dbm", "offset_hz", "blocker_dbm", "blocker_offset_hz"],
        "modulated": ["pin_dbm", "offset_hz"] + _MOD,
        "noise_only": [],
    },
    "tx": {
        "tone": ["amp_vpk", "f_bb_hz"],
        "two_tone": ["amp_vpk", "f_bb_hz", "f2_bb_hz"],
        "modulated": ["level_vrms", "f_bb_hz"] + _MOD,
    },
}
#: Fields common to every kind of the mode.
STIM_COMMON: dict[str, list[str]] = {"rx": ["include_source_noise", "vga_code"], "tx": []}

_LABELS = {
    "pin_dbm": "Pin (per tone / average)", "offset_hz": "Offset from LO (tone 1)",
    "offset2_hz": "Offset from LO (tone 2)", "blocker_dbm": "Blocker level",
    "blocker_offset_hz": "Blocker offset", "modulation": "Modulation", "symbol_rate_hz": "Symbol rate",
    "rrc_alpha": "RRC roll-off", "n_symbols": "Symbols (0 = fill window)",
    "include_source_noise": "Include source noise", "vga_code": "VGA code",
    "amp_vpk": "Amplitude per tone", "level_vrms": "RMS level", "f_bb_hz": "BB frequency (tone 1)",
    "f2_bb_hz": "BB frequency (tone 2)", "seed": "Seed",
}


def unit_from_name(name: str) -> str:
    """Unit of a stimulus field from its name suffix (``_hz``, ``_dbm`` …)."""
    for suf, unit in (("_hz", "Hz"), ("_dbm", "dBm"), ("_vpk", "V pk"), ("_vrms", "V rms")):
        if name.endswith(suf):
            return unit
    return ""


def snapped_frequency(f_hz: float, t_meas_s: float) -> float:
    """Frequency snapped to the bin grid ``1/t_meas``."""
    return round(f_hz * t_meas_s) / t_meas_s


def estimate_run(ps: ParamSet, mode: str, probes: set[str] | None, stim: RxStimulus | TxStimulus) -> dict[str, Any]:
    """Snapped stimulus frequencies, samples per domain and the memory estimate."""
    # the engine snaps t_meas to the BB sample grid before it snaps the frequencies (engine.make_timing)
    t_meas = round(ps.sim.t_meas_s * ps.sim.fs_bb_hz) / ps.sim.fs_bb_hz
    t_tot = ps.sim.t_settle_s + t_meas
    nodes = RX_NODES if mode == "rx" else TX_NODES
    sel = [n for n in nodes if probes is None or n in probes]
    n_rf = round(ps.sim.fs_rf_hz * t_meas)
    n_bb = round(ps.sim.fs_bb_hz * t_meas)
    n_total = 0
    for n in sel:
        n_total += n_rf if NODE_DOMAIN[n] == "rf" else n_bb
    # the engine also holds the settle part and one working buffer at the RF rate
    work = round(ps.sim.fs_rf_hz * t_tot)
    mem = 8.0 * (n_total + 2 * work)
    if mode == "rx":
        freqs = {"f1": stim.offset_hz}  # type: ignore[union-attr]
        if stim.kind == "two_tone":
            freqs["f2"] = stim.offset2_hz  # type: ignore[union-attr]
        if stim.kind == "tone_plus_blocker":
            freqs["blocker"] = stim.blocker_offset_hz  # type: ignore[union-attr]
    else:
        freqs = {"f1": stim.f_bb_hz}  # type: ignore[union-attr]
        if stim.kind == "two_tone":
            freqs["f2"] = stim.f2_bb_hz  # type: ignore[union-attr]
    snapped = {k: snapped_frequency(v, t_meas) for k, v in freqs.items()}
    return dict(snapped=snapped, n_rf=n_rf, n_bb=n_bb, n_probes=len(sel), mem_mb=mem / 1e6, bin_hz=1.0 / t_meas)


def coherence_warnings(ps: ParamSet) -> list[str]:
    """Warnings for settings the simulator has to snap or reject (PLAN.md §8.1)."""
    s, out = ps.sim, []
    if not is_int(s.fs_rf_hz / s.fs_bb_hz):
        out.append(f"fs_rf / fs_bb = {s.fs_rf_hz / s.fs_bb_hz:g} is not an integer: the run will fail.")
    if not is_int(s.t_meas_s * s.fs_bb_hz):
        out.append(f"t_meas x fs_bb = {s.t_meas_s * s.fs_bb_hz:g} is not an integer: t_meas will be snapped.")
    if not is_int(ps.lo.f_hz * s.t_meas_s):
        out.append(f"f_LO x t_meas = {ps.lo.f_hz * s.t_meas_s:g} is not an integer: the LO will be "
                   f"snapped to {snapped_frequency(ps.lo.f_hz, s.t_meas_s) / 1e9:.9g} GHz.")
    return out


def _inner_type(annotation: Any) -> tuple[Any, bool]:
    """``(type, optional)`` of an annotation such as ``float | None``."""
    args = typing.get_args(annotation)
    if args and type(None) in args:
        rest = [a for a in args if a is not type(None)]
        return rest[0], True
    return annotation, False


class SimDialog(QDialog):
    """Stimulus and run settings. :meth:`request` returns the choices after ``accept``."""

    def __init__(self, ps: ParamSet, mode: str, stims: dict[str, RxStimulus | TxStimulus],
                 probes: set[str], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Simulate")
        self._ps = ps
        self._stims = {"rx": stims["rx"].model_copy(deep=True), "tx": stims["tx"].model_copy(deep=True)}
        self._probe_default = set(probes)
        self._widgets: dict[str, tuple[QWidget, QWidget | None, type]] = {}
        self._widgets_mode = mode
        self._form_rows: list[QWidget] = []

        lay = QVBoxLayout(self)
        mrow = QHBoxLayout()
        self.rx_radio, self.tx_radio = QRadioButton("RX"), QRadioButton("TX")
        mrow.addWidget(QLabel("Mode:"))
        mrow.addWidget(self.rx_radio)
        mrow.addWidget(self.tx_radio)
        mrow.addWidget(QLabel("Stimulus:"))
        self.kind_combo = QComboBox()
        mrow.addWidget(self.kind_combo, 1)
        lay.addLayout(mrow)

        self.stim_box = QGroupBox("Stimulus")
        self.stim_form = QFormLayout(self.stim_box)
        lay.addWidget(self.stim_box)

        run_box = QGroupBox("Run")
        rf = QFormLayout(run_box)
        s = ps.sim
        self.t_meas = EngSpinBox("s", minimum=1e-7, maximum=1e-3)
        self.t_meas.setValue(s.t_meas_s)
        self.t_settle = EngSpinBox("s", minimum=0.0, maximum=1e-3)
        self.t_settle.setValue(s.t_settle_s)
        self.fs_rf = EngSpinBox("Hz", minimum=1e9, maximum=2e11)
        self.fs_rf.setValue(s.fs_rf_hz)
        self.fs_bb = EngSpinBox("Hz", minimum=1e6, maximum=2e10)
        self.fs_bb.setValue(s.fs_bb_hz)
        self.noise_cb = QCheckBox("Noise")
        self.noise_cb.setChecked(s.noise_enabled)
        self.flicker_cb = QCheckBox("Flicker noise")
        self.flicker_cb.setChecked(s.flicker_enabled)
        self.pn_cb = QCheckBox("LO phase noise")
        self.pn_cb.setChecked(s.phase_noise_enabled)
        rf.addRow("Measurement window", self.t_meas)
        rf.addRow("Settle time", self.t_settle)
        rf.addRow("RF sample rate", self.fs_rf)
        rf.addRow("BB sample rate", self.fs_bb)
        sw = QHBoxLayout()
        for cb in (self.noise_cb, self.flicker_cb, self.pn_cb):
            sw.addWidget(cb)
        rf.addRow(sw)
        lay.addWidget(run_box)

        pbox = QGroupBox("Probes")
        pl = QVBoxLayout(pbox)
        self.all_cb = QCheckBox("Probe all nodes")
        self.probe_list = QListWidget()
        self.probe_list.setMaximumHeight(120)
        pl.addWidget(self.all_cb)
        pl.addWidget(self.probe_list)
        lay.addWidget(pbox)

        self.info = QLabel()
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Ok).setText("Run")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self.mode = mode
        self.rx_radio.setChecked(mode == "rx")
        self.tx_radio.setChecked(mode == "tx")
        self.rx_radio.toggled.connect(lambda on: on and self._set_mode("rx"))
        self.tx_radio.toggled.connect(lambda on: on and self._set_mode("tx"))
        self.kind_combo.currentIndexChanged.connect(lambda _i: self._rebuild_stim())
        self.all_cb.toggled.connect(lambda on: self.probe_list.setEnabled(not on) or self._update_info())
        self.probe_list.itemChanged.connect(lambda _i: self._update_info())
        for w in (self.t_meas, self.fs_rf, self.fs_bb):
            w.valueChanged.connect(lambda _v: self._update_info())
        self._fill_modes()

    # -- mode / kind -----------------------------------------------------------------------
    def _set_mode(self, mode: str) -> None:
        self._capture_stim()
        self.mode = mode
        self._fill_modes()

    def _fill_modes(self) -> None:
        self.kind_combo.blockSignals(True)
        self.kind_combo.clear()
        self.kind_combo.addItems(list(STIM_FIELDS[self.mode]))
        self.kind_combo.setCurrentText(self._stims[self.mode].kind)
        self.kind_combo.blockSignals(False)
        nodes = RX_NODES if self.mode == "rx" else TX_NODES
        self.probe_list.blockSignals(True)
        self.probe_list.clear()
        default = {n for n in self._probe_default if n in nodes}
        for n in nodes:
            it = QListWidgetItem(n)
            it.setFlags(it.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            it.setCheckState(Qt.CheckState.Checked if (n in default or not default) else Qt.CheckState.Unchecked)
            self.probe_list.addItem(it)
        self.probe_list.blockSignals(False)
        self._rebuild_stim()

    def _rebuild_stim(self) -> None:
        self._capture_stim()
        stim = self._stims[self.mode]
        stim.kind = self.kind_combo.currentText()  # type: ignore[assignment]
        while self.stim_form.rowCount():
            self.stim_form.removeRow(0)
        self._widgets.clear()
        self._widgets_mode = self.mode
        names = STIM_FIELDS[self.mode][stim.kind] + STIM_COMMON[self.mode] + ["seed_opt"]
        for name in names:
            self._add_field(stim, "seed" if name == "seed_opt" else name)
        self._update_info()

    def _add_field(self, stim: Any, name: str) -> None:
        ann, optional = _inner_type(type(stim).model_fields[name].annotation)
        value = getattr(stim, name)
        label = _LABELS.get(name, name)
        row = QHBoxLayout()
        opt_cb: QCheckBox | None = None
        if typing.get_origin(ann) is typing.Literal:
            w: QWidget = QComboBox()
            w.addItems([str(a) for a in typing.get_args(ann)])
            w.setCurrentText(str(value))
        elif ann is bool:
            w = QCheckBox()
            w.setChecked(bool(value))
        elif ann is int:
            w = QSpinBox()
            w.setRange(0, 2**31 - 1)
            w.setValue(0 if value is None else int(value))
        else:
            unit = unit_from_name(name)
            w = EngSpinBox(unit)
            w.setValue(0.0 if value is None else float(value))
            w.valueChanged.connect(lambda _v: self._update_info())
        row.addWidget(w, 1)
        if optional:
            opt_cb = QCheckBox("auto" if name in ("vga_code", "seed") else "nominal")
            opt_cb.setChecked(value is None)
            opt_cb.toggled.connect(lambda on, ww=w: ww.setEnabled(not on))
            w.setEnabled(value is not None)
            row.addWidget(opt_cb)
        wrap = QWidget()
        wrap.setLayout(row)
        row.setContentsMargins(0, 0, 0, 0)
        self.stim_form.addRow(label, wrap)
        self._widgets[name] = (w, opt_cb, ann)

    def _capture_stim(self) -> None:
        """Copy the widgets back into the stimulus of the mode they were built for."""
        if not self._widgets:
            return
        stim = self._stims[self._widgets_mode]
        for name, (w, opt, _ann) in self._widgets.items():
            if opt is not None and opt.isChecked():
                val: Any = None
            elif isinstance(w, QComboBox):
                val = w.currentText()
            elif isinstance(w, QCheckBox):
                val = w.isChecked()
            elif isinstance(w, QSpinBox):
                val = int(w.value())
            else:
                val = float(w.value())  # type: ignore[attr-defined]
            try:
                setattr(stim, name, val)
            except ValueError:
                pass
        self._widgets = {}

    # -- results ---------------------------------------------------------------------------
    def probes(self) -> set[str] | None:
        """Selected probes (``None`` = all nodes)."""
        if self.all_cb.isChecked():
            return None
        return {self.probe_list.item(i).text() for i in range(self.probe_list.count())
                if self.probe_list.item(i).checkState() == Qt.CheckState.Checked}

    def sim_overrides(self) -> dict[str, Any]:
        """Edited ``ps.sim`` fields (used on a private copy for the run)."""
        return dict(t_meas_s=self.t_meas.value(), t_settle_s=self.t_settle.value(),
                    fs_rf_hz=self.fs_rf.value(), fs_bb_hz=self.fs_bb.value(),
                    noise_enabled=self.noise_cb.isChecked(), flicker_enabled=self.flicker_cb.isChecked(),
                    phase_noise_enabled=self.pn_cb.isChecked())

    def current_stim(self) -> RxStimulus | TxStimulus:
        """The stimulus as edited."""
        self._capture_stim_keep()
        return self._stims[self.mode].model_copy(deep=True)

    def _capture_stim_keep(self) -> None:
        # capture without dropping the widgets (the dialog stays open)
        saved = dict(self._widgets)
        self._capture_stim()
        self._widgets = saved

    def all_stims(self) -> dict[str, RxStimulus | TxStimulus]:
        """Both stimuli (to store in the session)."""
        self._capture_stim_keep()
        return {k: v.model_copy(deep=True) for k, v in self._stims.items()}

    def _update_info(self) -> None:
        try:
            ps = self._ps.model_copy(deep=True)
            ov = self.sim_overrides()
            for k in ("t_meas_s", "t_settle_s", "fs_rf_hz", "fs_bb_hz"):
                setattr(ps.sim, k, ov[k])
            est = estimate_run(ps, self.mode, self.probes(), self.current_stim())
            warn = coherence_warnings(ps)
        except Exception as err:  # noqa: BLE001 - never break the dialog on an estimate
            self.info.setText(f"estimate unavailable: {err}")
            return
        snapped = ", ".join(f"{k} = {v / 1e6:.6g} MHz" for k, v in est["snapped"].items())
        self.info.setText(
            f"Snapped to the {est['bin_hz'] / 1e3:g} kHz bin grid: {snapped}.\n"
            f"{est['n_rf']:,} RF samples, {est['n_bb']:,} BB samples per probe, "
            f"{est['n_probes']} probes, about {est['mem_mb']:.0f} MB."
            + "".join(f"\nWARNING: {w}" for w in warn))
