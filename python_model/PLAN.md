# `trxsim`: Python system model of the 6 GHz Wi-Fi TRX: implementation plan

Status: proposal, 2026-12-01. Audience: a Python coding agent (Sonnet) that builds the tool
phase by phase. The project owner is the team integrator and will use the tool to tune the
system budget before the Cadence Virtuoso implementation.

Sources the numbers come from: [rf_project.md](../rf_project.md) (given specification),
[integrator/integrator.tex](../integrator/integrator.tex) (derived budget BUD-01…09, interfaces
I1…I10, converter models, cascades), `<block>/<block>.tex` (block requirement tables),
[integrator/veriloga/wifi_controller.va](../integrator/veriloga/wifi_controller.va) (AGC and
DCO control law). **The agent does not need to parse LaTeX.** Every default value is
already copied into section 6 of this plan.

---

## 0. Rules for the coding agent

1. Work **phase by phase** (section 11). Do not start a phase before the previous phase's
   acceptance tests pass. Commit at the end of each phase (if asked to commit).
2. All code goes in `python_model/` at the repository root. Do not touch the LaTeX files,
   the block directories or `integrator/veriloga/`.
3. Python ≥ 3.11 (the owner's machine has 3.12, Windows 11). The code must run on Windows
   and on Linux.
4. Dependencies (and no others without a reason written in the PR):
   `numpy`, `scipy`, `pydantic>=2`, `PyYAML`, `PySide6`, `pyqtgraph`, `matplotlib` (report
   export only), `pytest` (dev).
5. **No Python loops over samples.** All signal processing is vectorised numpy/scipy
   (`scipy.signal.sosfilt`, `resample_poly`, FFT). The only allowed loops are over blocks,
   tones, sweep points and Monte Carlo runs.
6. **Units are in the names**: `gain_db`, `f0_hz`, `vn_nv_rthz`, `iip3_dbm`, `op1db_vpk`,
   `current_ma`, `c_f`, `r_ohm`. Inside the engines use SI units (V, Hz, W, F, Ω). Convert
   only at the YAML/GUI boundary, with the helpers in `units.py`.
7. Type hints everywhere. Docstrings on every public function, with the formula used.
8. The GUI must never block: simulations, sweeps and Monte Carlo run in a `QThread` worker.
9. The analytic engine (section 7) and the simulator (section 8) are **separate**. The GUI
   and the CLI only call public functions of `analysis/` and `sim/`. The engines never
   import Qt.
10. Do not build a general netlist/schematic editor and do not do transistor-level
    simulation. The chain topology is fixed (section 2). Flexibility comes from
    parameters, per-block switches and probes.

---

## 1. Goal and scope

A desktop app that lets the integrator:

1. see the TRX as a block diagram (RX chain, shared LO, TX chain);
2. edit every block parameter that appears in the requirement tables (gain, NF/noise
   density, IIP3/OP1dB, IIP2, bandwidth, currents, LO amplitude, phase noise, …);
3. get the **system budget instantly** (analytic cascade: gain, NF, IIP3, P1dB, IIP2,
   sensitivity, level plan, TX output power and back-off, power) with pass/fail against
   the requirement IDs used in the LaTeX documentation;
4. run a **behavioural time-domain simulation** and look at waveforms and spectra at any
   interface node (I1…I10 and internal nodes);
5. save and load parameter sets (YAML). The default set reproduces the LaTeX
   requirements v0.4.

Out of scope: transistor-level models, layout, matching-network synthesis, an editable
topology.

---

## 2. System model (topology and nodes)

```
RX:  [ANT 50Ω src] ─rx_in(I1)─▶ LNA ─lna_out(I2)─▶ DMIX ─dmix_out─▶ [AC cpl] ─vga_in(I4)─▶ VGA ─vga_out─▶ LPF ─adc_in(I5)─▶ ADC ─▶ adc_out (codes)
                                                    ▲
                                                    │ lo_rx (I3)
                                               ┌────┴────┐
                                               │   LO    │  (shared, TDD)
                                               └────┬────┘
                                                    │ lo_tx (I7)
                                                    ▼
TX:  DAC ─dac_out(I6)─▶ UMIX ─umix_out─▶ BPF ─drv_in(I8)─▶ DRV ─pa_in(I9)─▶ PA ─tx_out(I10)─▶ [ANT 50Ω load]
```

- **Mode** is `RX` or `TX` (TDD). The LO is shared and has one parameter set.
- LPF belongs to the VGA owner (VGA-22) and BPF is the UMIX tank (UMIX-12). Each is still
  a separate block in the model, so it can be switched off or replaced.
- The "AC cpl" element at I4 belongs to the VGA input (VGA-03). It is drawn as a small
  element, not a full block.
- **Node naming is fixed** (used by probes, YAML, CLI): `rx_in, lna_out, dmix_out,
  vga_in, vga_out, adc_in, adc_out, lo_rx, lo_tx, dac_out, umix_out, drv_in, pa_in,
  tx_out`. Interface aliases: I1=`rx_in`, I2=`lna_out`, I3=`lo_rx`, I4=`vga_in`,
  I5=`adc_in`, I6=`dac_out`, I7=`lo_tx`, I8=`drv_in`, I9=`pa_in`, I10=`tx_out`.

### 2.1 Signal conventions (copy these into `units.py` docstring)

These are the conventions of the LaTeX budget. The golden tests in section 10 depend on
them.

| Quantity | Convention |
|---|---|
| On-chip signal | **differential peak voltage** `V` [V pk diff]. A waveform at a diff. node is the differential voltage. |
| 50 Ω ports (I1, I10) | power in dBm into 50 Ω: `P = Vpk² / (2·50)` |
| RX input level | **pin voltage** of a matched 50 Ω port. `Pin` dBm → `Vpin_pk = sqrt(2·50·Pin_W)`. Example: −82 dBm → 25.1 µV pk = 50 µVpp. |
| RX block gain | voltage gain, in situ (already loaded by the next block's specified input). LNA: `V_out,diff / V_pin`. Mixer: `V_BB,diff / V_RF,diff` (amplitude of the wanted tone). |
| Source noise (RX) | at the pin: `S_src = k·T·R_s` [V²/Hz] = 2.0e-19 V²/Hz (0.447 nV/√Hz), `T = 290 K`, `R_s = 50 Ω` |
| Block noise | input-referred **voltage density** `v_n` [V/√Hz, diff]. For the LNA it comes from NF: `v_n² = (F−1)·k·T·R_s`. |
| Nonlinearity | IIP3/IIP2/IP1dB as the **per-tone peak input amplitude** at the block input [V pk diff]. For the LNA, given in dBm at 50 Ω and converted with the pin rule. VGA/DRV/UMIX: given as output quantities (OIP3/OP1dB), converted with `A_in = A_out / G`. |
| TX levels | V pk diff up to the PA input. PA output in dBm into 50 Ω (SE). PA gain = `V_out,pk(50 Ω) / V_in,pk,diff`. |
| Mixer conversion | RX: `y = 2·G_c·x·cos(ω_LO t)` (then low-pass) gives amplitude `G_c·A` for a tone of amplitude `A`. TX: `y = 2·G_c·x_bb·cos(ω_LO t)` gives **each** sideband amplitude `G_c·A` (UMIX gain is per wanted sideband). |

---

## 3. Package layout

```
python_model/
  pyproject.toml            # package "trxsim", entry points: trxsim (CLI), trxsim-gui
  README.md                 # install, run, conventions (short)
  presets/
    latex_v0_4.yaml         # default parameter set (section 6)
  requirements/
    req_v0_4.yaml           # requirement limits (section 9)
  src/trxsim/
    __init__.py
    units.py                # dB/lin, dBm<->Vpk@50Ω, kT, nV/√Hz, Vpp<->Vpk, Vrms
    params/
      schema.py             # pydantic models: SystemParams, LnaParams, ... (section 5)
      io.py                 # load/save YAML, schema_version migration, diff of two sets
      paths.py              # get/set by dotted path "rx.dmix.iip3_vpk" (for sweeps)
    analysis/
      rx_cascade.py         # gain, NF (3 conventions), IIP3, IP1dB, IIP2, level plan
      tx_cascade.py         # level plan, OP1dB cascade, back-off, PAE, spurs
      lo.py                 # DCO code/vtune (wifi_controller.va), phase noise → rms jitter/EVM
      agc.py                # AGC code law
      filters.py            # LPF/BPF/AC-coupling analog prototypes, |H|, group delay
      requirements.py       # evaluation of req_v0_4.yaml against results
      tone_plan.py          # two-tone product map and collision check
      sensitivity.py        # tornado: d(metric)/d(param)
      montecarlo.py         # tolerance-based yield
      results.py            # dataclasses: RxBudget, TxBudget, ReqResult, ...
    sim/
      signal.py             # Signal dataclass (data, fs, t0, domain, unit, node)
      stimulus.py           # tones, two-tone, QPSK/16/64-QAM (RRC), OFDM-like, noise
      blocks.py             # behavioural blocks (section 8.3)
      nonlinear.py          # clamped cubic, Rapp AM/AM, AM/PM
      noise.py              # white, flicker, LO phase noise generators
      dsp.py                # sos design (bilinear with prewarp), multirate helpers
      engine.py             # run_rx(), run_tx(): chain runner, probes, settle handling
      measure.py            # spectrum, tone amplitude, gain, IIP3 fit, NF, EVM, ACLR
    report/
      latex_export.py       # \req / \change / budget tables in the macros of RF_PROJECT.tex
      html_report.py        # single-file HTML with embedded PNG plots
    gui/
      app.py                # main(); QApplication, pyqtgraph config
      main_window.py
      schematic.py          # QGraphicsView block diagram
      property_panel.py     # auto-generated forms from pydantic metadata
      budget_view.py        # requirement table + cascade tables + bar charts
      waveform_view.py      # time / spectrum / constellation
      sweep_view.py
      dialogs.py            # stimulus dialog, compare dialog, Monte Carlo dialog
      workers.py            # QThread workers
      fake_sim.py           # stand-in SimResult until the simulator is merged (§16)
    cli.py
  tests/
    test_units.py
    test_params_io.py
    test_rx_cascade_golden.py
    test_tx_cascade_golden.py
    test_filters.py
    test_tone_plan.py
    test_agc_lo.py
    test_sim_blocks.py
    test_sim_vs_analytic.py
    test_requirements.py
```

`python_model/.gitignore` (already created) ignores `.venv/`, `__pycache__/`,
`*.egg-info/` and `out/`.

Agent setup (already created): `python_model/CLAUDE.md` and `python_model/.claude/agents/`.
The workflow is in section 16.

---

## 4. User-facing features (summary)

| # | Feature | Phase |
|---|---|---|
| F1 | Block diagram with clickable blocks and probe nodes, coloured by requirement status | 4 |
| F2 | Property editor generated from the parameter schema (units, limits, requirement ID shown next to each field) | 4 |
| F3 | Instant analytic budget: RX/TX cascades, requirement table with margins | 2, 4 |
| F4 | Time-domain behavioural simulation with probes; time, spectrum and constellation views | 3, 4 |
| F5 | Save / Load / Save As / Reset to LaTeX defaults; dirty flag; recent files | 1, 4 |
| F6 | Per-block switches **ideal ↔ behavioural** and **budget ↔ measured** (mirrors the stub/design views of the Cadence testbench) | 1, 4 |
| F7 | Sweeps: any numeric parameter, Pin, VGA code, LO amplitude → any metric | 5 |
| F8 | Two-tone **tone-plan checker** (rf_project.md §2 note + decision 6) | 2, 5 |
| F9 | Compare two parameter sets (diff table + overlaid results) and generate `\change{}` lines | 5 |
| F10 | Sensitivity (tornado) and tolerance Monte Carlo (yield) | 5 |
| F11 | LaTeX export of the "Budget and results" table (the placeholder in integrator.tex) and of the cascade tables | 5 |
| F12 | Interface contract checker (I1…I10: load R∥C, CM level, swing vs. supply) | 5 |
| F13 | CLI for headless runs and regression | 2, 3 |
| F14 | Stretch: I/Q mixers with imbalance (IRR), OFDM EVM with PA AM/AM–AM/PM and LO phase noise | 6 |

---

## 5. Parameter schema (`params/schema.py`)

### 5.1 Field metadata

Every numeric field is declared once with metadata. The GUI form, YAML I/O, sweeps and
the LaTeX export all read this metadata. Use a helper:

```python
def P(default, *, unit: str, label: str, group: str, req: str | None = None,
      min: float | None = None, max: float | None = None, step: float | None = None,
      decimals: int = 3, tol_of: str | None = None, assumption: bool = False):
    return Field(default, json_schema_extra=dict(unit=unit, label=label, group=group,
                 req=req, min=min, max=max, step=step, decimals=decimals,
                 tol_of=tol_of, assumption=assumption))
```

- `group` is one of `Gain`, `Noise`, `Linearity`, `Frequency`, `Interface`, `Power`,
  `Control`, `Model`. The property panel shows one collapsible section per group.
- `req` is the requirement ID (e.g. `"LNA-13"`), shown as a tooltip and a link to the
  requirement table row.
- `assumption=True` marks values that are **not** in the LaTeX documentation (an
  invented model value). The GUI shows them with an amber "A" badge.
- `tol_of="gain_db"` marks a tolerance field (used by Monte Carlo).

### 5.2 Common block base

```python
class BlockBase(BaseModel):
    enabled: bool = True          # False: block replaced by a wire (gain 0 dB, no noise)
    ideal: bool = False           # True: linear and noiseless (like a Cadence stub)
    source: Literal["budget", "measured"] = "budget"
    measured: dict[str, float] = {}   # field name -> value from Cadence; used when source == "measured"
    notes: str = ""
```

`effective(block)` returns a copy where the `measured` entries override the fields if
`source == "measured"`. Engines **only** call `effective()`.

### 5.3 Models

One pydantic model per block, with the fields of section 6, plus `SystemParams`,
`SimParams`, `RxParams(lna, dmix, ac, vga, lpf, adc)`, `TxParams(dac, umix, bpf, drv, pa)`,
`LoParams`, and the top-level `ParamSet(schema_version, meta, system, sim, lo, rx, tx)`.

Validation: `model_config = ConfigDict(extra="forbid")`. Unknown YAML keys are an error,
with a readable message that shows the path.

---

## 6. Default parameter set: `presets/latex_v0_4.yaml`

Values marked `# A` are model assumptions that are not in the LaTeX documentation. They
need `assumption=True` in the schema. Everything else is copied from the requirement
tables (IDs in the comments).

```yaml
schema_version: 1
meta:
  name: "LaTeX requirements v0.4"
  source: "integrator/integrator.tex + block chapters, 2026-11-27"
  author: ""
  created: "2026-12-01"
  notes: "Default set. Values = block budgets."

system:
  f_lo_hz: 6.0e9                 # SYS-02
  channel_bw_hz: 20.0e6          # SYS-02
  noise_bw_lo_hz: 1.0e6          # in-band noise integration (DMIX-14/VGA-14: 1-10 MHz)
  noise_bw_hi_hz: 10.0e6
  temperature_k: 290.0
  z0_ohm: 50.0                   # SYS-05
  vdd_v: 1.1                     # SYS-04
  vdd_pa_v: 2.0                  # SYS-04
  rx_pin_min_dbm: -82.0          # SYS-07
  rx_pin_max_dbm: -30.0          # SYS-07
  rx_p1db_target_dbm: -22.0      # BUD-02
  tx_pout_dbm: 16.0              # SYS-08
  tx_backoff_db: 8.0             # SYS-08
  papr_db: 10.0                  # integrator ADC table (OFDM PAPR)
  required_snr_db: 9.0           # A: SNR needed at sensitivity (spec: −82 dBm with NF 10 dB -> 9 dB)
  noise_convention: "project"    # project | ssb_folded | dsb  (section 7.2)

sim:
  fs_rf_hz: 48.0e9               # A: covers LO harmonics up to 18 GHz
  fs_bb_hz: 240.0e6              # A: = fs_rf / 200
  t_settle_s: 2.0e-6
  t_meas_s: 10.0e-6              # FFT window -> 100 kHz bin grid
  seed: 1
  noise_enabled: true
  flicker_enabled: false
  phase_noise_enabled: false

lo:
  f_hz: 6.0e9                    # LO-12
  amp_vpp_diff: 1.0              # LO-10, BUD-07
  amp_min_vpp_diff: 0.8
  amp_max_vpp_diff: 1.2
  waveform: "sine"               # sine | square_ish (tanh with lo_sharpness)  A
  sharpness: 3.0                 # A: tanh(sharpness*cos) for square_ish
  pn_dbc_hz_at_1mhz: -110.0      # LO-22
  pn_floor_dbc_hz: -150.0        # A
  harmonic_dbc: -20.0            # LO-15
  iq_phase_err_deg: 1.0          # LO-22 (used only with I/Q, stretch)
  iq_amp_mismatch_db: 0.2        # LO-22
  current_ma: 13.0               # LO-16
  # DCO model, identical to wifi_controller.va
  dco_f_max_hz: 12.7e9
  dco_f_step_hz: 5.5e6
  dco_kvco_hz_per_v: 100.0e6
  dco_vtune0_v: 0.55
  dco_div: 2.0
  tune_min_hz: 5.7e9             # LO-12
  tune_max_hz: 6.45e9

rx:
  lna:
    gain_db: 15.0                # LNA-13
    gain_tol_db: 1.0
    nf_db: 2.0                   # LNA-14
    iip3_dbm: -4.0               # LNA-15
    ip1db_dbm: -14.0             # LNA-15
    f0_hz: 6.0e9
    q_loaded: 8.0                # A: tank Q (LNA-12 flatness <= 0.5 dB in +-10 MHz)
    s11_db: -10.0                # LNA-06
    s12_db: -30.0                # LNA-13
    current_ma: 8.0              # LNA-16
  dmix:
    conv_gain_db: 8.0            # DMIX-13
    conv_gain_tol_db: 1.0
    vn_nv_rthz: 4.0              # DMIX-14, input-referred, diff., SSB
    flicker_corner_hz: 500.0e3   # DMIX-14
    iip3_vpk: 0.7                # DMIX-15, per tone, diff., at RF input
    iip2_dbm_at_rx_input: 35.0   # DMIX-15 / BUD-04 (referred to RX input)
    bb_pole_hz: 50.0e6           # A: DMIX-12 says 30-100 MHz
    lo_leak_vpk: 3.0e-3          # DMIX-21, LO leakage to RF input
    lo_leak_phase_deg: 0.0       # A: sets DC offset from self-mixing
    dc_offset_v: 0.0             # DMIX-09 allows +-20 mV
    rin_ohm: 2000.0              # DMIX-06
    cin_f: 80.0e-15
    rout_ohm: 2000.0             # DMIX-11
    lo_rin_ohm: 5000.0           # DMIX-21
    lo_cin_f: 80.0e-15
    lo_amp_sensitivity: false    # A: if true, G_c scales with tanh(A_LO/v_sw)
    lo_v_sw_v: 0.2               # A
    current_ma: 6.0              # DMIX-16
  ac:
    c_f: 20.0e-12                # VGA-03
    r_ohm: 80.0e3                # VGA-03 -> fc = 99.5 kHz
  vga:
    code_mode: "agc"             # agc | manual  (wifi_controller.va vga_mode 1 / 0)
    code: 27                     # manual code
    gain_min_db: -2.0            # VGA-13
    gain_step_db: 2.0
    code_max: 28
    gain_tol_db: 1.0
    step_err_db: 0.3
    agc_target_vrms: 0.1         # BUD-03, AGC target at the ADC
    vn_max_gain_nv_rthz: 7.0     # VGA-14
    vn_min_gain_nv_rthz: 100.0   # VGA-14; log-interpolated over gain in between
    flicker_corner_hz: 200.0e3   # VGA-14
    oip3_vpk: 1.6                # VGA-15, at every code
    op1db_vpk: 0.5               # VGA-15
    vout_clip_vpk: 1.0           # A: hard output swing limit (1.1 V supply)
    bw_hz: 50.0e6                # VGA-12
    rin_ohm: 50.0e3              # VGA-06
    cin_f: 1.0e-12
    rout_ohm: 200.0              # VGA-11
    out_cm_v: 0.55               # VGA-09
    offset_v: 0.0                # VGA-09 allows +-10 mV
    current_ma: 10.0             # VGA-16 (incl. LPF)
  lpf:
    type: "butter"               # butter | cheby1 | bessel
    order: 3                     # VGA-22
    fc_hz: 12.0e6
    ripple_db: 0.5               # cheby1 only
  adc:
    fs_hz: 80.0e6                # integrator converter table
    bits: 10
    fs_vpp_diff: 1.0
    enob: 9.0
    vn_nv_rthz: 89.0             # input-referred, diff.
    r_per_side_ohm: 5000.0
    c_per_side_f: 1.0e-12
    cm_v: 0.55

tx:
  dac:
    fs_hz: 160.0e6
    bits: 10
    fs_vpp_diff: 1.0
    level_vrms_diff: 0.0707107   # BUD-06 (= 0.1 V pk CW)
    cm_v: 0.55
    cm_tol_v: 0.05
    rs_diff_ohm: 200.0
    offset_v: 0.0                # UMIX-22 test uses 5 mV
  umix:
    conv_gain_db: 0.0            # UMIX-13, per wanted sideband
    conv_gain_tol_db: 1.5
    op1db_vpk: 0.4               # UMIX-15
    lo_ft_dbc: -30.0             # UMIX-22, relative to the nominal wanted sideband
    rin_ohm: 10.0e3              # UMIX-06
    cin_f: 1.0e-12
    current_ma: 6.0              # UMIX-16
  bpf:
    f0_hz: 6.0e9                 # UMIX-12
    q_loaded: 7.0                # UMIX-12 (5-10)
    order: 2
    loss_db: 0.0                 # A: included in UMIX gain per UMIX-13
  drv:
    gain_db: 14.0                # DRV-13
    gain_tol_db: 1.5
    op1db_vpk: 1.6               # DRV-15
    f0_hz: 6.0e9
    q_loaded: 6.0                # A
    rin_ohm: 1000.0              # DRV-06
    cin_f: 150.0e-15
    current_ma: 25.0             # DRV-16
  pa:
    gain_db: 12.0                # PA-13, Vout pk (50 ohm SE) / Vin pk diff.
    gain_tol_db: 1.5
    op1db_dbm: 24.0              # PA-15 (target 25)
    model: "rapp"                # rapp | cubic
    rapp_p: 2.0                  # A
    am_pm_deg_at_p1db: 0.0       # A: 0 = off
    hd2_dbc_at_nominal: -40.0    # A: even-order term
    out_f0_hz: 6.0e9
    out_q_loaded: 5.0            # A: output network selectivity
    s22_db: -10.0                # PA-11
    current_ma: 175.0            # PA-16 (from VDD_PA)
```

`io.py`:
- `load(path) -> ParamSet`, `save(ps, path)` (keeps key order, writes floats as
  `6.0e9`, writes a header comment with the date and the app version).
- `diff(a, b) -> list[(path, old, new)]`.
- `schema_version` migration hook (an empty function for now).
- "Reset to LaTeX defaults" loads the bundled `presets/latex_v0_4.yaml` (installed as
  package data; use `importlib.resources`).

---

## 7. Analytic budget engine (`analysis/`)

Pure functions, no state, < 5 ms per call so the GUI can recompute on every edit.

### 7.1 RX gain and level plan (`rx_cascade.py`)

```
G_vga(code) = gain_min_db + gain_step_db * min(code, code_max)         [dB]   (VGA-13; codes 29-31 = 54 dB)
AGC code (agc.py, same law as wifi_controller.va, generalised to agc_target):
   G_vga_needed = 20log10(target_vpk / Vpin_pk) - G_lna - G_dmix
   code = clamp(floor((G_vga_needed - gain_min_db)/gain_step_db + 0.5), 0, code_max)
   With the defaults this must give exactly code = (-28 - Pin)/2 rounded: -82 dBm -> 27, -30 dBm -> 1.
   (target_vpk = agc_target_vrms*sqrt(2) = 0.1414 V pk)
```

The LPF passband gain is 0 dB (the VGA gain includes the LPF loss, VGA-13). The LPF
attenuation at the tone frequency is applied in the level plan only when
`include_lpf_at_tone=True` (default False, matching the LaTeX tables).

`rx_level_plan(ps, pin_dbm_list, code=None) -> table`: for each Pin, the node
amplitudes at `rx_in, lna_out, vga_in, adc_in` in V pk and Vpp diff. Also the
**headroom** of each node to the IP1dB of the following block and to the ADC full scale
(dB). Golden values: section 10.

### 7.2 RX noise (three conventions)

Let `S_src = k·T·R_s` (pin). The noise of each block, referred to the pin:

| Block | own density `v²` [V²/Hz] | gain before it (V/V) |
|---|---|---|
| LNA | `(F_lna−1)·S_src` | 1 |
| DMIX | `vn_dmix²` | `G_lna` |
| VGA (+LPF) | `vn_vga(code)²`, with log-linear interpolation of `vn` in dB between (gain_min, vn_min_gain) and (gain_max, vn_max_gain) | `G_lna·G_dmix` |
| ADC | `vn_adc²` | `G_lna·G_dmix·G_vga` |

Contribution at the pin: `c_i = v_i² / G_before_i²`.

- **`project`** (the LaTeX method; must reproduce the LaTeX number 7.3 dB):
  `F = (S_src + Σ c_i) / S_src`. The LaTeX text calls this NF_SSB.
- **`ssb_folded`** (physically correct for **one real mixer with no image filter**):
  the source and LNA noise from **both** sidebands (LO±Δ) fold to the same BB frequency,
  but the signal comes from one sideband only:
  `F = (2·S_src + 2·c_lna + c_dmix + c_vga + c_adc) / S_src`.
  This is what Spectre `pnoise` reports as the SSB noise figure of the full chain.
- **`dsb`**: `F_dsb = F_ssb_folded / 2`.

`rx_noise(ps, code)` returns all three, the contribution shares (in %, normalised to the
numerator of the selected convention) and the per-block pin-referred densities in
nV/√Hz. Requirement checks (BUD-01, SYS-06) use `system.noise_convention`. **The GUI
always shows all three values**, so the convention choice stays visible.

> Note for the owner: with the default numbers `project` gives 7.3 dB and `ssb_folded`
> gives ≈ 8.4 dB (still below 10 dB, but the margin is 1.6 dB, not 2.7 dB). The integrator
> chapter subtracts 3 dB from the project value to get its "DSB ≈ 4.3 dB". Under the
> folded definition DSB is ≈ 5.4 dB. Please check which definition the `pnoise` setup in
> `trx_top` uses before you fix BUD-01.

Derived: input noise floor `N_in = −174 + 10log10(BW) + NF` (dBm). SNR at Pin
`= Pin − N_in`. Sensitivity `= N_in + required_snr_db`. Integrated NF over 1–10 MHz is
optional in Phase 5 (it uses the flicker corners).

### 7.3 RX linearity

Convert every block spec to a pin-referred amplitude, then to dBm at 50 Ω:
- LNA: `A = Vpk(iip3_dbm)` (already at the pin).
- DMIX: `A_pin = iip3_vpk / G_lna`.
- VGA: `A_in = oip3_vpk / G_vga(code)`, `A_pin = A_in / (G_lna·G_dmix)`.

Cascade (coherent worst case): `1/IIP3_mW = Σ 1/IIP3_i,mW`. Do the same for IP1dB using
the LNA `ip1db_dbm`, the DMIX `iip3_vpk·10^(−9.64/20)` (when no P1dB is given, derive
`IP1dB = IIP3 − 9.64 dB`), the VGA `op1db_vpk·10^(1/20)/G_vga` and the **ADC clipping
level** `fs_vpp_diff/2 / G_total` (shown separately as "ADC clip at Pin = … dBm"). IIP2:
the DMIX value given at the RX input, combined with the IM2 that the LO leak `L` makes
through the DMIX cubic (owner decision 2026-12-01; the simulator showed it):
`k_mm = 1/(Vpk(iip2)·G_lna)`, `k_leak = 4·L/iip3_vpk²`,
`IIP2_eff = IIP2 + 20·log10(k_mm / |k_mm − k_leak·cos φ_leak|)`. The preset (3 mV, 0°)
gives 31.8 dBm, so BUD-04 is not met by default; DMIX-15b still checks the block value.
Return the shares in %.

Evaluate at the **minimum gain (code 0)** for BUD-02 and at the AGC code for any
user-chosen Pin.

### 7.4 TX cascade (`tx_cascade.py`)

```
V_dac  = level_vrms_diff * sqrt(2)                     # 0.1 V pk
V_umix = V_dac * G_umix                                # per wanted sideband
V_drv  = V_umix * G_drv
V_out  = V_drv * G_pa  (V pk at 50 Ω)  -> Pout dBm = 10log10(V_out²/(2*50)/1e-3)
```
- Output-referred P1dB cascade at the antenna: convert each stage OP1dB to the antenna
  through the downstream gains: UMIX `0.4·G_drv·G_pa`, DRV `1.6·G_pa`, PA
  `Vpk(op1db_dbm)`. Then `1/A² = Σ 1/A_i²`, result in dBm.
- Back-off `= OP1dB_chain − Pout` (SYS-08: ≥ 8 dB). BUD-05: each pre-PA stage referred
  to the PA output must be ≥ PA OP1dB + 2 dB.
- Unwanted sideband at the antenna: same level as the wanted one (no I/Q), unless I/Q
  is on (Phase 6): `IRR = (1 + 2g cosφ + g²)/(1 − 2g cosφ + g²)`, with `g` the linear
  amplitude ratio and `φ` the phase error.
- LO feedthrough at the antenna: `Pout + lo_ft_dbc` (the BPF does not help, because the
  LO is in band).
- BPF attenuation at 12 and 18 GHz (from `filters.py`), checked against UMIX-12.
- Power: `P_DC = Σ I·VDD` (PA from `vdd_pa_v`). `PAE = (Pout_W − P_in,PA_W)/P_DC,PA`,
  where `P_in,PA` is taken as 0 (voltage drive into a capacitive input; say so in the
  tooltip). DAC peak check: `V_dac·10^(papr/20) ≤ fs_vpp_diff/2`.

### 7.5 Other analytic helpers

- `filters.py`: analog prototypes for the LPF (`scipy.signal.butter/cheby1/bessel(...,
  analog=True)`), the RLC bandpass `H(s) = (ω0/Q)s / (s² + (ω0/Q)s + ω0²)` (order 2;
  order 4 = two in cascade), and the AC-coupling HPF `fc = 1/(2πRC)`. Functions `mag_db(f)`
  and `group_delay(f)`.
- `lo.py`: `dco_settings(f_lo)` → (code, vtune, f_res), the **same equations as
  wifi_controller.va** (round to nearest, clamp 0…255; warn when vtune is outside 0…1.1 V).
  `rms_phase_error(pn_mask, f1=10e3, f2=10e6)` integrates L(f)
  (1/f² from the 1 MHz point down to the floor), giving the EVM limit
  `EVM ≈ φ_rms` [rad].
- `tone_plan.py`: given RX offsets Δ1, Δ2 (or TX BB tones), list the products
  (fundamentals, IM2 = |Δ2−Δ1| and Δ1+Δ2, IM3 = 2Δ1−Δ2 and 2Δ2−Δ1, HD2, HD3, DC, image
  folding for a single mixer, AC-coupling corner, LPF corner). Flag a **collision** when
  two products are closer than `2·bin` (bin = 1/t_meas), when a product falls below the
  AC-coupling corner, or when a tone falls outside the LPF passband. Suggest the default
  pair **Δ1 = 3 MHz, Δ2 = 4 MHz** (IM3 at 2 and 5 MHz, IM2 at 1 and 7 MHz, HD2 at 6 and 8 MHz:
  no collisions). Show `Δ1 = 1, Δ2 = 2 MHz` in the docs as a bad example (IM2 at 1 MHz
  lands on the Δ1 tone).
- `sensitivity.py`: for a list of metrics, central finite difference on each numeric
  parameter (step = 1 % or 0.1 dB for dB fields). Returns a sorted tornado table.
- `montecarlo.py`: N runs (default 2000). Each parameter that has a `*_tol_*` field is
  drawn uniformly in ±tol (option: Gaussian with σ = tol/3). Returns the metric
  distributions and the yield per requirement. Seeded.

### 7.6 Results objects (`results.py`)

Frozen dataclasses with `to_dict()` (used by the GUI tables, the CLI JSON output and the
report): `RxBudget`, `TxBudget`, `NoiseBreakdown`, `LinearityBreakdown`, `LevelPlan`,
`PowerBudget`, `ReqResult(id, text, value, limit, op, unit, margin, status)`.

---

## 8. Behavioural time-domain simulator (`sim/`)

### 8.1 Approach

- **Real-valued passband** simulation at `fs_rf` (default 48 GHz) for the RF part, and
  at `fs_bb` (default 240 MHz) for baseband. The mixers change the rate (multirate).
  Real passband was chosen over complex envelope so that LO leakage, the image sideband,
  harmonics and the BPF/PA harmonic filtering appear in the waveforms the way they
  appear in Spectre `tran`.
- Duration `t_settle + t_meas`. All measurements use only the last `t_meas` (the
  rectangular window is valid because the frequencies are on the grid). With the
  defaults, `N_rf = 576 000` samples. Target runtime for a tone run: < 1 s.
- **Coherent frequencies**: `stimulus.snap(f)` rounds every stimulus frequency to a
  multiple of `1/t_meas`. Also check that `fs_rf/fs_bb` is an integer and
  `f_lo·t_meas` is an integer. The GUI shows the snapped value.

### 8.2 `Signal` and probes

```python
@dataclass
class Signal:
    data: np.ndarray        # float64, differential voltage [V] (or ADC codes)
    fs: float
    t0: float
    domain: Literal["rf", "bb", "digital"]
    node: str
    unit: str = "V"
```
`engine.run_rx(ps, stim, probes: set[str] | None) -> SimResult` with
`SimResult.signals: dict[node, Signal]` (all nodes when `probes is None`) and
`SimResult.meta` (snapped frequencies, AGC code, run time, seed). Same for `run_tx`.

### 8.3 Block behaviour (`blocks.py`)

Each block is a function `process(x: Signal, p, ctx) -> Signal`. `ctx` holds `rng`,
`fs_rf`, `fs_bb`, the LO waveform and the switches. When `p.ideal` is True: linear gain
and filter only, no noise, no nonlinearity, no leakage. When `p.enabled` is False:
identity (the mixers still convert frequency, with G_c = 1).

**Memoryless nonlinearity** (`nonlinear.py`), applied to the block input `x`:
- `clamped_cubic(x, a1, a2, a3)`: `y = a1·x + a2·x² + a3·x³`, with `a3 = −(4/3)·a1/A_iip3²`
  and `a2 = a1/A_iip2` (0 if not given). For `|x| > x_m = sqrt(a1/(3|a3|))`, hold `y` at
  its value at `±x_m` (no fold-back).
- `rapp(x, G, A_sat, p)`: `y = G·x / (1 + |G·x/A_sat|^(2p))^(1/(2p))`. Get `A_sat` from
  OP1dB numerically: solve `|y|/(G|x|) = 10^(−1/20)` at `|y| = OP1dB` (closed form exists;
  a short `brentq` is fine). AM/PM: phase shift `k·(|x|/x_1dB)²`, done on the analytic
  signal (Hilbert transform) for passband signals.

**Noise** (`noise.py`): white Gaussian with density `v_n` [V/√Hz] at rate `fs` has
`σ = v_n·sqrt(fs/2)`. Flicker (optional): white noise shaped by a 1/f filter, scaled so
that the 1/f density equals the white density at `flicker_corner_hz`. Use the Kasdin
method or a sum of 1st-order sections (one per decade, 10 kHz…100 MHz).

**LO phase noise**: Wiener phase with increments of variance `c/fs`, where
`c = 4π²·Δf²·10^(L(Δf)/10)` (Δf = 1 MHz), plus a white phase floor. The LO waveform is
`a·cos(ω_LO t + φ(t))`.

| Block | Domain | Behaviour |
|---|---|---|
| Antenna source | rf | Stimulus (pin voltage) + source noise with density `sqrt(k·T·R_s)` when noise is on. |
| LNA | rf | noise at the input (`v_n` from NF) → `clamped_cubic` (from `iip3_dbm`; check that its IP1dB is within ±1 dB of `ip1db_dbm`, else warn) → 2nd-order RLC bandpass (f0, Q, gain normalised to `G_lna` at f0). |
| DMIX | rf→bb | RF input + LO leakage `lo_leak_vpk·cos(ω_LO t + φ)` → `clamped_cubic` (a3 only, from `iip3_vpk`) → multiply by `2·G_c·lo(t)/A_lo` (LO normalised, so G_c does not depend on the LO amplitude unless `lo_amp_sensitivity`) → **IM2 term added at the output**: `G_c·x²/A_iip2,dmix_in`, where `A_iip2,dmix_in = Vpk(iip2_dbm_at_rx_input)·G_lna` (models the mismatch feedthrough; a real mixer up-converts a2 of its RF input, so do not use a2 in the polynomial) → 1-pole LPF at `bb_pole_hz` → **decimate** to `fs_bb` (`resample_poly`, in 2 stages, e.g. 10 × 20) → add `dc_offset_v` → **BB noise at the output** with density `vn_dmix·G_c` (and flicker). |
| AC coupling | bb | 1st-order HPF, fc = 1/(2πRC). Initialise the filter state to the steady state of the DC input (`sosfilt_zi` scaled by the first-sample mean), so the 100 kHz corner does not need a 10 µs warm-up. |
| VGA | bb | noise at the input (`vn_vga(code)`) → gain `G_vga(code)` with `clamped_cubic` derived from `oip3_vpk/G` → 1-pole BW (`bw_hz`) → add offset → hard clip at `±vout_clip_vpk`. |
| LPF | bb | `sosfilt` of the digital equivalent (bilinear at `fs_bb`, prewarped at fc). |
| ADC | bb→digital | add noise `vn_adc` → resample to `fs_hz` (240/80 = 3, use `x[::3]` after the LPF is in place; no extra filter is needed, because the LPF already removes the alias) → clip at ±FS/2 → quantise to `bits` (codes and volts both kept). Report clipping events. |
| DAC | digital→bb | stimulus samples at `fs_hz` → zero-order hold + reconstruction (`resample_poly` to `fs_bb`) → add `offset_v`. |
| UMIX | bb→rf | `clamped_cubic` from the OP1dB (`A_ip1dB = op1db/G_c·10^(1/20)`, `A_iip3 = A_ip1dB·10^(9.64/20)`) → interpolate to `fs_rf` (`resample_poly`, 2 stages) → multiply by `2·G_c·lo(t)/A_lo` → add LO feedthrough `V_nom·10^(lo_ft_dbc/20)·cos(ω_LO t)`, with `V_nom = dac level pk·G_c`. |
| BPF | rf | RLC bandpass (order 2 or 4), unity gain at f0 minus `loss_db`. |
| DRV | rf | `clamped_cubic` from OP1dB → bandpass (f0, Q) with gain `G_drv`. |
| PA | rf | `rapp` (or `cubic`) with AM/PM → `hd2` term `a2` set to give `hd2_dbc_at_nominal` at the nominal input → output bandpass (out_f0, out_q). The output is the 50 Ω SE voltage. |

Implementation notes:
- Design the RF bandpass in digital form with `scipy.signal.bilinear_zpk`, prewarped at
  f0. Check `|H(f0)|` numerically and normalise.
- `sosfilt` on 576 k samples is fast; do not use `lfilter` with `ba` coefficients
  (it is numerically unstable at fs/fc ≈ 4000).
- Group delay: the measurement window starts after `t_settle`. Time alignment between
  nodes is not needed for tone measurements. For EVM, align by cross-correlation.

### 8.4 Stimuli (`stimulus.py`)

`RxStimulus` and `TxStimulus` (pydantic, saved with the session, not with the parameter
set):
- `tone`: power dBm (RX) or amplitude V pk diff (TX BB), offset Δ (Hz) from the LO (RX)
  or BB frequency (TX).
- `two_tone`: per-tone power/amplitude, Δ1, Δ2.
- `tone_plus_blocker`: wanted tone + a blocker at Δb with level Pb (image test:
  Δb = −Δ).
- `modulated`: QPSK / 16-QAM / 64-QAM single carrier with RRC (α = 0.25, symbol rate
  ≤ 16 MS/s), or OFDM-like (64-FFT at 20 MS/s, 52 used subcarriers, CP 16, random QAM).
  Returns the reference symbols for EVM.
- `noise_only`: no signal (used for the NF measurement).
- Common: `include_source_noise`, `seed`, `vga_code` override.

### 8.5 Measurements (`measure.py`)

- `spectrum(sig, t_meas_s, window_kind="rect"|"bh4", unit="dBV"|"dBm50"|"lin") -> Spectrum(f_hz, value, rbw_hz, unit)` (last `t_meas_s` of the record only): single-sided amplitude
  spectrum scaled so that a tone of amplitude A reads A (dBV pk) or the power into 50 Ω
  (dBm). Also return the RBW.
- `tone_amp(sig, f)`: the complex FFT bin at a snapped frequency.
- `gain_db(sim, node_a, node_b, f_a, f_b)`.
- `compression_sweep(ps, pins) -> (pin, pout, gain)`, then the P1dB by interpolation.
- `iip3_two_tone(ps, pins, Δ1, Δ2)`: the slope-1 and slope-3 lines fitted at low power
  (pins where IM3 is > 20 dB above the noise floor, run with noise off), extrapolated.
- `nf_sim(ps)`: run `noise_only` twice with the same seed: (a) only source noise, (b) all
  noise. `F_dsb = N_b/N_a` (mean PSD in `noise_bw_lo…hi`). Then `F_ssb_folded = 2·F_dsb`.
  This validates section 7.2.
- `evm(sim, ref)`: least-squares complex gain/phase/delay alignment, EVM rms in % and
  dB. For RX use `adc_out`; for TX downconvert `tx_out` with an ideal LO.
- `aclr(tx_out)` (optional): channel power vs. the adjacent 20 MHz channel.
- `image_rejection(sim)` (Phase 6).

---

## 9. Requirements file and checker

`requirements/req_v0_4.yaml`: one entry per checked requirement. The IDs and texts are
copied from the LaTeX tables. The `metric` is a key into the dict of analytic results
(or `param:<dotted.path>` for a parameter check).

```yaml
- {id: SYS-06, text: "RX noise figure < 10 dB", metric: rx.nf_selected_db_maxgain, op: "<", limit: 10.0, unit: dB}
- {id: BUD-01, text: "NF <= 7.5 dB at max gain", metric: rx.nf_selected_db_maxgain, op: "<=", limit: 7.5, unit: dB}
- {id: BUD-02a, text: "IP1dB >= -22 dBm at min gain", metric: rx.ip1db_dbm_mingain, op: ">=", limit: -22, unit: dBm}
- {id: BUD-02b, text: "IIP3 >= -12 dBm at min gain", metric: rx.iip3_dbm_mingain, op: ">=", limit: -12, unit: dBm}
- {id: BUD-03a, text: "RX gain min <= 21 dB", metric: rx.gain_db_mincode, op: "<=", limit: 21, unit: dB}
- {id: BUD-03b, text: "RX gain max >= 77 dB", metric: rx.gain_db_maxcode, op: ">=", limit: 77, unit: dB}
- {id: BUD-03c, text: "AGC reaches 100 mVrms at -82 and -30 dBm (+-1 dB)", metric: rx.agc_error_db_worst, op: "<=", limit: 1.0, unit: dB}
- {id: BUD-04, text: "IIP2 >= +35 dBm", metric: rx.iip2_dbm, op: ">=", limit: 35, unit: dBm}
- {id: BUD-05a, text: "TX chain OP1dB >= +24 dBm", metric: tx.op1db_dbm, op: ">=", limit: 24, unit: dBm}
- {id: BUD-05b, text: "pre-PA stages compress >= 2 dB after the PA", metric: tx.prepa_margin_db_min, op: ">=", limit: 2, unit: dB}
- {id: SYS-08, text: "Pout = +16 dBm with >= 8 dB back-off", metric: tx.backoff_db, op: ">=", limit: 8, unit: dB}
- {id: BUD-06, text: "Pout = +16 dBm +-0.5 dB at the nominal DAC level", metric: tx.pout_error_db, op: "<=", limit: 0.5, unit: dB}
- {id: BUD-07, text: "LO amplitude 0.8-1.2 Vpp diff", metric: param:lo.amp_vpp_diff, op: "in", limit: [0.8, 1.2], unit: Vpp}
- {id: BUD-08, text: "RX power <= 45 mW", metric: power.rx_mw, op: "<=", limit: 45, unit: mW}
- {id: BUD-09, text: "TX power <= 400 mW", metric: power.tx_mw, op: "<=", limit: 400, unit: mW}
- {id: VGA-22a, text: "LPF >= 13 dB at 20 MHz", metric: rx.lpf_att_db_20mhz, op: ">=", limit: 13, unit: dB}
- {id: VGA-22b, text: "LPF >= 40 dB at 70 MHz", metric: rx.lpf_att_db_70mhz, op: ">=", limit: 40, unit: dB}
- {id: VGA-22c, text: "in-band group-delay variation <= 50 ns", metric: rx.lpf_gd_var_ns, op: "<=", limit: 50, unit: ns}
- {id: UMIX-12a, text: "BPF >= 20 dB at 12 GHz", metric: tx.bpf_att_db_12g, op: ">=", limit: 20, unit: dB}
- {id: UMIX-12b, text: "BPF >= 25 dB at 18 GHz", metric: tx.bpf_att_db_18g, op: ">=", limit: 25, unit: dB}
- {id: PA-18, text: "PAE >= 10 %", metric: tx.pae_pct, op: ">=", limit: 10, unit: "%"}
- {id: LO-12, text: "DCO vtune within 0-1.1 V at f_LO", metric: lo.vtune_v, op: "in", limit: [0.0, 1.1], unit: V}
# plus one "param" row per block requirement for gain/noise/linearity/current
# (LNA-13..16, DMIX-13..16, VGA-13..16, LO-16, UMIX-13/15/16, DRV-13/15/16, PA-13/15/16):
# value = the effective parameter (budget or measured), limit = the LaTeX number +- tolerance
```

`requirements.py`: `evaluate(ps, results, reqs) -> list[ReqResult]`. Status values:
`met`, `not met`, `open` (metric unavailable), `waived` (set in the GUI, stored in the
session). These are the same status words as the `\req[status]` macro. The margin is
signed (positive = met).

---

## 10. Golden tests (must pass; tolerances in brackets)

All from the LaTeX documentation, with the default preset:

| Test | Expected |
|---|---|
| `units`: −82 dBm at the pin | 25.1 µV pk (50 µVpp) [±0.2 µV] |
| `units`: −30 / −22 dBm | 10.0 mV pk / 25.1 mV pk [±1 %] |
| Source density | 0.447 nV/√Hz [±0.002] |
| Pin-referred: LNA / DMIX / VGA(max) / ADC | 0.342 / 0.711 / 0.496 / 0.013 nV/√Hz [±0.003] |
| NF `project`, code 28 (max gain, 54 dB) | 7.3 dB [±0.05] |
| Noise shares `project` | src 19 %, LNA 11 %, DMIX 47 %, VGA 23 % [±1 %] |
| NF `ssb_folded`, max gain | 8.4 dB [±0.1] |
| NF `project`, code 0 | ≈ 27.5–28 dB [±0.7] |
| Noise floor in 20 MHz / SNR at −82 dBm | −93.7 dBm / 11.7 dB [±0.1] |
| IIP3 at code 0 | −11.4 dBm [±0.1]; shares LNA 18 %, DMIX 46 %, VGA 35 % [±1 %] |
| Pin-referred IIP3: DMIX / VGA(code 0) | −8.1 / −6.9 dBm [±0.1] |
| RX gain range | 21…77 dB (code 0…28) [exact] |
| AGC code at −82 / −30 dBm | 27 / 1 [exact] |
| Level plan −82 dBm: lna_out / vga_in / adc_in | 0.28 / 0.71 / 283 mVpp diff. [±2 %] |
| Level plan −30 dBm: lna_out / vga_in | 112 / 283 mVpp [±2 %] |
| LPF Butterworth 3rd, 12 MHz | −0.9 dB @ 9.4 MHz, −13.5 dB @ 20 MHz, −46 dB @ 70 MHz [±0.1] |
| AC coupling fc | 99.5 kHz [±0.5] |
| TX Pout at the nominal DAC level | +16.0 dBm (V_out = 1.995 V pk) [±0.05] |
| PA input at the PA P1dB | 1.41 V pk diff. [±0.02] |
| BPF Q = 7 at 12 / 18 GHz | ≥ 20 dB (20.5) / ≥ 25 dB (25.4) [±0.2] |
| Power RX / TX | 40.7 mW / 398.4 mW [±0.1] |
| DCO at 6 GHz | code = round((12.7e9 − 12e9)/5.5e6) = 127, vtune ≈ 0.55 + (12e9 − 12.7e9 + 5.5e6·127)/100e6 = 0.535 V; f_res = 6.0 GHz [±1 kHz] |
| PAE | 40 mW / 350 mW = 11.4 % [±0.1] |

Simulation vs. analytic (`test_sim_vs_analytic.py`, noise off unless stated):
- RX tone gain `rx_in → adc_in` at −70 dBm, Δ = 1 MHz, code 20: equal to the analytic
  gain [±0.2 dB] (the LPF loss at 1 MHz ≈ 0). At −60 dBm: analytic gain + the VGA cubic
  describing function (−0.44 dB, VGA output 0.355 V pk vs. OIP3 1.6 V) [±0.1 dB].
  *(Owner decision 2026-12-01: the −60 dBm point is in VGA compression.)*
- RX two-tone IIP3 at code 0, Δ = 3/4 MHz: analytic [±1 dB].
- RX two-tone IIP2 (DMIX, LO leak at 0° and 180°): analytic §7.3 effective IIP2 [±0.2 dB].
- RX `nf_sim` `ssb_folded`, max gain: analytic [±0.5 dB] (white noise only, 3 seeds averaged).
- TX Pout at the nominal level, ideal I/Q (one sideband, `simulate_tx(quadrature=True)`):
  +16 dBm [±0.2]. With the real mixer of §2 (`run_tx`): the stage-model prediction for two
  sidebands (UMIX CW cubic, DRV two-tone cubic, PA Rapp on the two-tone envelope; 15.56 dBm
  with the preset) [±0.1]. The unwanted sideband is within 0.5 dB of the wanted one. LO
  feedthrough at −30 dBc [±1]. *(Owner decision 2026-12-01: the analytic engine assumes one
  CW tone per stage; the real mixer loads DRV/PA with two sidebands.)*
- TX compression sweep, ideal I/Q, `pa.model = "cubic"`: chain OP1dB within ±1 dB of the
  analytic value. With the default Rapp PA: the sweep equals the product of the stage
  curves [±0.1 dB] and the analytic `1/A² = Σ1/A_i²` value is conservative (sim ≈ +1.2 dB).
  *(Owner decision 2026-12-01: the cascade formula is exact only for cubic stages.)*
- Runtime: a single-tone RX run with the defaults takes < 2 s on a laptop (mark the test
  `@pytest.mark.slow`).

---

## 11. Phases and acceptance criteria

### Phase 0: skeleton (small)
`python_model/pyproject.toml` (setuptools, `src` layout, package data for presets/requirements),
an empty package, `pytest` running, README with install commands:
```
cd python_model
python -m venv .venv && .venv\Scripts\activate     (Linux: source .venv/bin/activate)
pip install -e .[dev]
pytest -q
trxsim-gui
```
**Done when:** `pip install -e .[dev]` and `pytest` work on Windows.

### Phase 1: units, schema, parameter I/O
`units.py`, `params/schema.py` with all fields of section 6 and their metadata,
`presets/latex_v0_4.yaml`, `io.py` (load/save/diff), `paths.py`, `effective()`.
**Done when:** the round trip load → save → load is equal; an unknown key gives a clear
error; `diff` works; `test_units.py` and `test_params_io.py` pass.

### Phase 2: analytic engine + requirements + CLI budget
Everything in section 7 and section 9, plus `cli.py budget`:
```
trxsim budget [--params file.yaml] [--pin -82] [--code N] [--json out.json]
```
It prints the requirement table (ID, value, limit, margin, status), the noise and IIP3
breakdowns and the level plan as plain-text tables.
**Done when:** all analytic golden tests in section 10 pass.

### Phase 3: simulator + CLI sim
Section 8. `cli.py sim`:
```
trxsim sim --mode rx --stim tone --pin -60 --offset 1e6 --probe adc_in --probe lna_out --out out/run1
```
It writes `.npz` waveforms, a PNG spectrum per probe (matplotlib) and `meta.json`.
**Done when:** the sim-vs-analytic tests pass and the runtime target is met.

### Phase 4: GUI core
Section 12, without sweeps/compare/MC/export.
**Done when:** the owner can load the default set, edit the DMIX IIP3 and see BUD-02
change immediately; can run an RX tone simulation and see the waveform and spectrum at
`lna_out` and `adc_in`; can save a set, reset to defaults and reload it.

### Phase 5: productivity features
F7–F12: sweeps, tone-plan checker panel, compare + `\change{}` generator, sensitivity
tornado, Monte Carlo, LaTeX/HTML export, interface checker, CSV import of measured values.
**Done when:** each feature has at least one test (the engine part) and a GUI entry.

### Phase 6: stretch
I/Q mixers (Q branch with `iq_phase_err_deg`/`iq_amp_mismatch_db`, image rejection
measurement), OFDM EVM through the TX with PA AM/AM–AM/PM and LO phase noise, RX EVM at
the ADC, flicker noise in the NF integration, `lo_amp_sensitivity` sweeps.

---

## 12. GUI specification (PySide6 + pyqtgraph)

### 12.1 Main window layout

```
┌ Toolbar: [Open][Save][Save As][Reset to LaTeX][Compare…] | Mode: (●RX ○TX) | Pin [-60 dBm] VGA [AGC▾ 27] | [▶ Simulate…] [Sweep…] [Monte Carlo…] [Export…] ┐
├──────────────────────────────────────────────────────────────┬───────────────────────────┤
│  Schematic (QGraphicsView)                                   │ Property panel (dock)      │
│   RX row:  ANT ─● LNA ─● DMIX ─● ║ ─● VGA ─● LPF ─● ADC       │  [LNA]  source: budget ▾   │
│                         ▲                                    │  ☐ ideal  ☑ enabled        │
│                        LO   (f, code, vtune shown)           │  ▸ Gain    15.0 dB  LNA-13 │
│                         ▼                                    │  ▸ Noise    2.0 dB  LNA-14 │
│   TX row:  DAC ─● UMIX ─● BPF ─● DRV ─● PA ─● ANT             │  ▸ Linearity …             │
│  (● = probe node, click to toggle; colour = status)          │  measured: [edit table]    │
├──────────────────────────────────────────────────────────────┴───────────────────────────┤
│ Tabs: [Requirements] [RX budget] [TX budget] [Level plan] [Waveforms] [Sweeps] [Tone plan] [Log] │
└──────────────────────────────────────────────────────────────────────────────────────────┘
```

Status bar: file name + `*` when dirty, active noise convention, last sim run time.

### 12.2 Schematic (`schematic.py`)
- A fixed layout from a table of (block id, x, y, label). `BlockItem(QGraphicsRectItem)`
  with the name, the key numbers (e.g. "15 dB / 2.0 dB / −4 dBm") and a badge row:
  `S` (stub/ideal), `M` (measured), `A` (has assumptions), `✕` (disabled).
- Border colour: green = all requirements of the block met, red = any not met, grey =
  open. The block→requirement mapping comes from the ID prefix (`LNA-*` → LNA, `BUD-01`
  → LNA/DMIX/VGA/ADC, etc.; keep the map in a dict).
- `NodeItem` (small circle) on every connection, labelled with the node name and the I#
  alias. Click toggles a probe (filled = probed). Hover shows the analytic level at the
  current Pin (from the level plan).
- In TX mode the RX row is greyed out, and vice versa. The LO is always active.
- Signals: `blockSelected(str)`, `probesChanged(set[str])`.

### 12.3 Property panel (`property_panel.py`)
- Built **automatically** from the pydantic model of the selected block: one
  `QDoubleSpinBox`/`QSpinBox`/`QComboBox`/`QCheckBox` per field. Range, step, decimals
  and the unit suffix come from the metadata. Engineering notation for very small or
  large values (`80 fF`, `6 GHz`): write a small `EngSpinBox` that parses and shows SI
  prefixes.
- Each row: label | editor | unit | req-ID chip (tooltip = requirement text and limit) |
  "A" badge for assumptions | a reset-to-default button (shown when the value differs
  from the preset).
- `source: budget/measured` switch. In `measured` mode, a second column of editors
  appears for the `measured` dict. Empty = use the budget value.
- Every edit emits `paramsChanged`. The main window debounces it (150 ms) and recomputes
  the analytic budget.

### 12.4 Budget tabs (`budget_view.py`)
- **Requirements**: a `QTableView` with ID | parameter | value | limit | margin | status |
  ref. Colour-coded, filterable (all / not met / RX / TX), with a right-click "waive".
- **RX budget**: the noise table (block, gain before, own noise, pin-referred, share) for
  the three NF conventions (a radio button selects which one drives the checks), a stacked
  bar chart of the shares, the same for IIP3, and a small "NF and IIP3 vs. VGA code"
  pyqtgraph plot (analytic, all 29 codes).
- **TX budget**: the level table (node, gain, nominal, OP1dB, back-off), OP1dB shares,
  spur summary (unwanted sideband, LO feedthrough, BPF attenuation at 2·LO/3·LO), power and
  PAE.
- **Level plan**: rows = nodes, columns = −82 / −30 / −22 dBm / user Pin. Each cell shows
  Vpp diff and is coloured by its headroom to the next block's IP1dB/ADC FS (red < 3 dB,
  amber < 8 dB).

### 12.5 Waveforms (`waveform_view.py`)
- Left: the list of probed nodes from the last run (checkboxes for overlay).
- Right: three sub-tabs. **Time**: pyqtgraph with downsampling and `clipToView`; the
  x-axis in ns for RF and µs for BB; an "envelope" checkbox for RF nodes (|Hilbert|).
  **Spectrum**: dBV pk or dBm (50 Ω nodes); auto markers on the tones, IM products, LO
  leakage, DC and the image (from `tone_plan`), each labelled with its level and its dBc
  relative to the main tone; a frequency-span preset (BB 0–30 MHz / RF 0–24 GHz / around
  the LO ±50 MHz). **Constellation** (modulated stimuli only): the symbols after
  alignment, with the EVM in the title.
- Export of the visible traces to CSV / PNG.

### 12.6 Simulation dialog (`dialogs.py`)
- Mode (RX/TX), stimulus type (section 8.4) with its fields, duration and fs (prefilled
  from `sim`), noise/flicker/phase-noise switches, seed, and "probe all nodes".
- Shows the snapped frequencies and the sample count / memory estimate before running.
- Runs in `SimWorker(QThread)` with progress via a callback per block. Cancel is checked
  between blocks.

### 12.7 Sweeps (`sweep_view.py`)
- X: any numeric parameter (a tree picker over the schema paths), `Pin`, `vga.code`, or
  `lo.amp_vpp_diff`; start/stop/points/lin-log.
- Y: one or more analytic metrics (checkbox list of the `results` keys), or a simulated
  measurement (Pout, gain, IM3 dBc, EVM, NF_sim). Simulated sweeps run in the worker.
- Overlay of the requirement limit as a dashed line. Export CSV.

### 12.8 Other dialogs (Phase 5)
- **Compare**: pick two YAML files (or current vs. file) → a diff table (path, A, B) + a
  side-by-side requirement table + "Copy as `\change{}`". One line per changed parameter:
  `\change{<date>}{integrator}{<label>: A $\to$ B}{<reason: empty>}{<block>}{proposed}`.
- **Monte Carlo**: N, distribution, seed → histograms of NF/IIP3/Pout/back-off and a
  yield table.
- **Sensitivity**: metric picker → tornado bar chart.
- **Tone plan**: Δ1/Δ2 inputs (RX) or BB tones (TX) → a product list and a frequency
  "ruler" plot with collision flags; a "Use for simulation" button.
- **Interface check**: one row per I1…I10: driver spec'd load vs. receiver R∥C, CM
  level vs. allowed range, peak swing vs. VDD headroom (`CM ± Vpk/2` inside 0…VDD minus
  0.2 V). Warnings only.

### 12.9 Session
`QSettings` stores the recent files, the window geometry, the last stimulus and the
noise convention. Closing with unsaved changes asks Save / Discard / Cancel.

---

## 13. Export (`report/`)

- `latex_export.budget_results_table(ps_budget, ps_measured)` → a `tabularx` in the
  style of `integrator.tex` with the columns **parameter | budget | stub | design |
  status**. This fills the placeholder "Budget and results" in the integrator chapter.
  "stub" = the chain with `source=budget` for all blocks, "design" = the chain with the
  measured values where they exist.
- `latex_export.requirements_rows(results)` → `\req[met]{BUD-01}{…}{…}{…}` lines.
- `latex_export.noise_table`, `iip3_table`, `level_plan_table`: the same layout as the
  tables in `integrator.tex`, so they can be pasted in.
- `latex_export.changelog(diff)` → `\change{}` lines.
- `html_report.write(path, ps, results, figures)`: one self-contained HTML (base64 PNGs).
  It contains the parameter set, the requirement table, the cascades, the level plan,
  and the last simulation spectra.
- Escape `%`, `_`, `&` and use `\,` before units, matching the existing documents.

---

## 14. Suggested extra features (why they help this project)

1. **budget ↔ measured per block** (F6): the Cadence testbench swaps stub → design one
   block at a time (rf_project.md §6). Entering each designer's measured gain/NF/IIP3
   shows the system effect at once, and it feeds the "stub / design" columns of the
   final table.
2. **Three NF conventions shown side by side**: a single real mixer folds the image-band
   noise. The difference between the LaTeX number and the `pnoise` SSB number (≈ 1.1 dB
   with the defaults) should be noticed before the mid-term review, not after it.
3. **Tone-plan checker**: the specification asks the team to choose and justify the
   two-tone spacing (rf_project.md §2 note, decision 6). The checker gives that
   justification as a table.
4. **AGC and DCO calculators that copy `wifi_controller.va`**: the same code/vtune
   numbers in Python and in Spectre. A mismatch here would hide a testbench error.
5. **Tornado + Monte Carlo on the requirement tolerances** (±1 dB LNA, ±1.5 dB PA, …):
   shows which block's tolerance threatens the 0.6 dB IIP3 margin (integrator chapter:
   "linearity, not noise, is the critical RX budget").
6. **Interface contract checker**: rf_project.md stresses that interface changes break
   other people's work. The checker reads the R∥C/CM/swing contracts I1…I10.
7. **`\change{}` generator from a parameter diff**: keeps the decision register (graded
   leader deliverable) in sync with what was actually tuned.
8. **Ideal switch per block**: isolates which block causes a problem. This is the same
   debugging method as in the Cadence testbench.
9. **Image/blocker stimulus**: shows directly why I/Q is needed (a signal at LO−Δ lands
   on top of the wanted signal), which supports the stretch-goal decision.
10. **CLI + golden tests**: the budget numbers in the report can be regenerated after
    any change, and a regression catches unintended edits to the preset.

---

## 15. Known modelling limits (put in the README)

- Memoryless nonlinearity (except the PA AM/PM); no memory effects, no bias-dependent
  gain.
- Gains are in-situ (loaded) gains. Impedances are used only by the interface checker,
  not in the signal path (no loading or reflection simulation). S11/S22 are reported,
  not simulated.
- The mixer is a multiplier with a normalised sine LO (option: tanh "square-ish" LO). It
  has no LO-port nonlinearity and no harmonic down-conversion of noise beyond what the
  LO waveform implies.
- The RX noise is white (+ optional 1/f). Noise folding from LO harmonics is not in the
  analytic engine.
- PAE uses a fixed DC current (class-A style). It does not track the output level.
- The analytic TX cascade assumes one CW tone per stage. The real (non-I/Q) up-mixer puts
  two equal sidebands through DRV and PA, so the simulated Pout is ≈0.44 dB lower and the
  per-sideband OP1dB ≈2.3–3 dB lower than the analytic values (BUD-06 margin ≈0.06 dB;
  SYS-08/BUD-05 ignore this loading).
- RF bandpass sections are bilinear designs at fs_rf/f0 = 8 with band-edge prewarp: exact
  in band, but ≈1.6 dB (12 GHz) and ≈5.6 dB (18 GHz) more attenuation per section than the
  analog RLC, so simulated TX harmonics are too low.
- The Rapp PA acts on the envelope: it makes no odd harmonics (HD3 …); HD2 only from the
  explicit `a2·x²` term.
- `lo.harmonic_dbc` (LO-15) is not used by the simulator; the square-ish LO harmonics come
  from the tanh shape, truncated below fs_rf/2 (node waveform normalised to peak 1).
- The ADC keeps codes only (`adc_out`, unit "code"); volts are `codes × meta["adc_lsb_v"]`
  (`measure.volts`). Its noise is added after the fs_bb → fs_adc decimation with density
  `sqrt(vn² − q²)`, so thermal + quantisation noise equals `vn_nv_rthz`.
- The DMIX LO leak passes through the mixer cubic and adds an IM2 term that dominates the
  mismatch IIP2 with the preset (31.8 dBm at 0°, 24.2 dBm at 180°); included in the
  analytic IIP2 (§7.3).

---

## 16. Agent workflow

Start Claude Code **inside `python_model/`**, so that `CLAUDE.md` and `.claude/agents/`
are loaded.

```
Main session (Sonnet)                → Phases 0-2, merges, Phase 5
 ├─ sim-builder   (Opus, worktree)   → Phase 3, later Phase 6     (owns src/trxsim/sim/)
 ├─ gui-builder   (Sonnet, worktree) → Phase 4                    (owns src/trxsim/gui/)
 ├─ plan-reviewer (Opus, read-only)  → after every phase / before every merge
 └─ test-runner   (Haiku)            → runs pytest, reports failures only
```

Order:
1. The main session does Phases 0, 1, 2 itself, in order. After each phase it calls
   `plan-reviewer`, fixes the findings and commits.
2. **Interface freeze.** At the end of Phase 2 the main session tags the commit
   `phase2-freeze`. From then on these are frozen: `params/schema.py` (field names and
   units), `analysis/results.py`, `sim/signal.py` (the `Signal` and `SimResult` dataclasses
   and the `run_rx`/`run_tx` signatures, which the main session writes as stubs that raise
   `NotImplementedError` before the tag). A builder agent that needs a change stops and
   reports it. Only the main session changes a frozen file, and then it tells both
   builders.
3. The main session starts `sim-builder` and `gui-builder` **in parallel**, each with
   `isolation: "worktree"`. Until the simulator is merged, the GUI uses
   `gui/fake_sim.py` (a fake `SimResult` with two tones and noise).
4. Each builder finishes with all its tests green and a short report (what was done,
   deviations from the plan, open issues). The main session runs `plan-reviewer` on the
   branch, then merges sim first and GUI second, deletes `fake_sim.py` usage and runs the
   whole test suite.
5. Phase 5 runs in the main session (small separate features; parallel agents would cost
   more in merges than they save). Phase 6 goes to `sim-builder` again.
