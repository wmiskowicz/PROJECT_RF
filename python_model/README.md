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
trxsim budget                      # analytic budget with the default preset (Phase 2)
trxsim budget --pin -60 --code 20 --json out/budget.json   # (Phase 2)
trxsim-gui                         # GUI (Phase 4)
```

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
- `src/trxsim/params`: pydantic schema, YAML load/save/diff, dotted paths.
- `src/trxsim/analysis`: analytic budget (RX/TX cascades, AGC, DCO, filters, tone plan).
- `src/trxsim/sim`: behavioural simulator (Phase 3).
- `src/trxsim/gui`: GUI (Phase 4).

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
