# trxsim

System model of the 6 GHz Wi-Fi TRX: analytic budget, behavioural time-domain simulator
and a desktop GUI. The specification is [PLAN.md](PLAN.md).

## Install and run

```
cd python_model
python -m venv .venv
.venv\Scripts\activate            # Linux: source .venv/bin/activate
pip install -e .[dev]
pytest -q                          # fast tests
pytest -q -m slow                  # simulator runtime tests
```

`python run.py` starts the GUI from the `python_model/` folder, also without activating
the venv or installing (it re-runs itself with `.venv` and puts `src/` on the path).
`python run.py <command> …` runs any CLI command below, `python run.py test` runs pytest.

| Command | What it does |
|---|---|
| `trxsim-gui [set.yaml]` | GUI |
| `trxsim budget [--pin -60] [--code 20] [--json out.json]` | analytic budget and requirement table |
| `trxsim sim --mode rx --stim two_tone --pin -40 --probe adc_in --out out/run1` | one behavioural run (npz, spectra, meta.json) |
| `trxsim sweep --x rx.dmix.iip3_vpk --start 0.4 --stop 1 --points 7 --y rx.iip3_dbm_mingain` | analytic sweep (`--sim rx_gain_db` for a simulated one, `--csv` to save) |
| `trxsim tones --f1 3e6 --f2 4e6` | two-tone product map and collision check (exit 1 when flagged) |
| `trxsim tornado --metric rx.iip3_dbm_mingain` | sensitivity of a metric to every parameter |
| `trxsim mc --n 2000` | tolerance Monte Carlo and yield per requirement |
| `trxsim iface` | interface contracts I1…I10 (warnings only) |
| `trxsim compare a.yaml [b.yaml] --changelog c.tex` | parameter diff, requirement changes, `\change{}` lines |
| `trxsim export [--measured m.yaml] --latex t.tex --html r.html` | LaTeX tables (budget and results, `\req`, cascades) and the HTML report |
| `trxsim import-csv measured.csv --out m.yaml` | measured block values (`path,value[,unit]`; `;` and decimal comma accepted) |

Python ≥ 3.11, Windows or Linux.

## Conventions (PLAN.md §2.1)

- On-chip signals are **differential peak voltages** [V pk diff].
- 50 Ω ports (I1, I10) in dBm: `P = Vpk² / (2·50)`. The RX input level is the **pin
  voltage** of the matched port: −82 dBm → 25.1 µV pk (50 µVpp).
- Source noise at the pin: `k·T·R_s` = 2.0e-19 V²/Hz (0.447 nV/√Hz).
- Block noise is an input-referred voltage density; for the LNA `v_n² = (F−1)·k·T·R_s`.
- IIP3/IIP2/IP1dB are per-tone peak amplitudes at the block input. VGA, DRV and UMIX are
  given output-referred (OIP3, OP1dB).
- Units are part of every name (`gain_db`, `f0_hz`, `vn_nv_rthz`, `iip3_vpk`, …). The
  engines use SI internally; conversions go through `trxsim.units`.

## Layout

- `presets/latex_v0_4.yaml`: the default parameter set (LaTeX requirements v0.4).
- `requirements/req_v0_4.yaml`: the requirement limits checked by the budget.
- `src/trxsim/params`: pydantic schema, YAML load/save/diff, dotted paths, CSV import.
- `src/trxsim/analysis`: analytic budget (RX/TX cascades, AGC, DCO, filters), tone plan,
  sweeps, sensitivity, Monte Carlo, interface contracts.
- `src/trxsim/sim`: behavioural simulator, measurements, simulated sweeps.
- `src/trxsim/report`: LaTeX export (macros of `RF_PROJECT.tex`) and the HTML report.
- `src/trxsim/gui`: GUI.

## Known modelling limits

- Memoryless nonlinearity (except the PA AM/PM); no memory effects, no bias-dependent
  gain.
- Gains are in-situ (loaded) gains. Impedances are used only by the interface checker,
  not in the signal path (no loading or reflection simulation). S11/S22 are reported,
  not simulated.
- The mixer is a multiplier with a normalised sine LO (option: tanh "square-ish" LO). It
  has no LO-port nonlinearity and no harmonic down-conversion of noise beyond what the LO
  waveform implies.
- The RX noise is white (+ optional 1/f). Noise folding from LO harmonics is not in the
  analytic engine.
- PAE uses a fixed DC current (class-A style). It does not track the output level.
- The analytic TX cascade assumes one CW tone per stage. The real (non-I/Q) up-mixer puts
  two equal sidebands through DRV and PA: the simulated Pout is ≈0.44 dB lower and the
  per-sideband OP1dB ≈2.3–3 dB lower than the analytic values. For the same reason a
  modulated TX run with the real mixer shows EVM ≈100 % (not a modulation-quality figure);
  ideal I/Q comes in Phase 6.
- RF bandpass sections are bilinear designs: exact in band, but ≈1.6 dB (12 GHz) and
  ≈5.6 dB (18 GHz) more attenuation per section than the analog RLC, so simulated TX
  harmonics are too low.
- The Rapp PA acts on the envelope: no odd harmonics; HD2 only from the explicit term.
- `lo.harmonic_dbc` (LO-15) is not used by the simulator.
- The ADC keeps codes only (volts = codes × `meta["adc_lsb_v"]`); its noise is added after
  decimation so that thermal + quantisation noise equals `vn_nv_rthz`.
- The DMIX LO leak through the mixer cubic adds an IM2 term that dominates the mismatch
  IIP2 with the preset (31.8 dBm at 0°, 24.2 dBm at 180°); the analytic IIP2 includes it.
- The interface checker uses the I1…I10 contracts of `integrator.tex` v0.4 (rounded
  numbers: 1 % on signal ranges and 5 mV on the 0.2 V rail headroom are tolerated). The
  UMIX LO input and the PA input R∥C are not in the parameter set (reported as `open`).
