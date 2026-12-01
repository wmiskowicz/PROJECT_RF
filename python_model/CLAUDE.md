# python_model: `trxsim`, a system model of the 6 GHz Wi-Fi TRX

The specification is [PLAN.md](PLAN.md). Read the sections you need before you write code. The plan is
the source of truth. If code and plan disagree, follow the plan or ask.

## Scope
- Work only inside `python_model/`. Never edit the LaTeX files, the block directories
  (`../lna`, `../dmix`, …) or `../integrator/veriloga/`. You may read them.
- Python ≥ 3.11, Windows and Linux. Dependencies: PLAN.md §0 rule 4 only.

## Commands
```
python -m venv .venv
.venv\Scripts\activate            # Linux: source .venv/bin/activate
pip install -e .[dev]
pytest -q                          # fast tests
pytest -q -m slow                  # simulator runtime tests
trxsim budget                      # analytic budget, default preset
trxsim-gui                         # GUI
```

## Conventions (PLAN.md §0 and §2.1; must not be broken)
- Units in names: `gain_db`, `f0_hz`, `vn_nv_rthz`, `iip3_vpk`, `iip3_dbm`, `current_ma`.
  SI units inside the engines; convert only through `trxsim.units`.
- On-chip signals are **differential peak voltage**. 50 Ω ports in dBm with
  `P = Vpk²/(2·50)`. The RX input is the **pin voltage** of a matched port. The source noise is
  `k·T·R_s` at the pin.
- No Python loops over samples. Use `sosfilt`, never `lfilter` with `ba` coefficients, for
  the RF filters.
- The engines (`analysis/`, `sim/`) never import Qt. The GUI and the CLI call only the public
  functions of the engines.
- Default numbers come from `presets/latex_v0_4.yaml` (PLAN.md §6). Do not change a preset
  value without being asked. The golden tests (PLAN.md §10) depend on them.
- A golden test fails → fix the code, never the expected value. If you believe the
  expected value is wrong, stop and report it with your calculation.

## Frozen interfaces (after the tag `phase2-freeze`)
`src/trxsim/params/schema.py`, `src/trxsim/analysis/results.py`, `src/trxsim/sim/signal.py`.
Only the main session changes them. A subagent that needs a change stops and reports it.

## Agents (PLAN.md §16)
| Agent | Model | Use |
|---|---|---|
| `sim-builder` | Opus | Phase 3 and 6, owns `src/trxsim/sim/`; run with `isolation: "worktree"` |
| `gui-builder` | Sonnet | Phase 4, owns `src/trxsim/gui/`; run with `isolation: "worktree"` |
| `plan-reviewer` | Opus | read-only review against PLAN.md after each phase and before each merge |
| `test-runner` | Haiku | runs pytest and returns only the failures |

The main session does Phases 0–2 and 5 itself, merges the builder branches (sim first,
then GUI) and runs the full test suite after each merge.

## Progress log
Update this list at the end of each phase (one line: phase, date, commit, notes).
- Phase 0, 2026-12-01, 1476fa4: skeleton, pyproject (data folders mapped to trxsim.presets/.requirements), README. Reviewed.
- Phase 1, 2026-12-01, 0ad2c4e: units, schema, preset, YAML I/O (YAML 1.2 floats), paths, effective(). Reviewed, findings fixed.
- Phase 2, 2026-12-01, branch `trxsim` (commit after d3897bc): analytic engine, req_v0_4.yaml, `trxsim budget`, frozen sim interface in sim/signal.py. Reviewed, findings fixed. DAC level set to 0.0707107 V rms (= 0.1 V pk, owner decision); 101 tests green; tagged `phase2-freeze`.
- Phase 3, 2026-12-01, merge of trxsim-sim (c35df66): behavioural simulator, `trxsim sim` CLI. Reviewed; owner accepted §10 deviations (RX gain -70 dBm point, SSB/DSB Pout, cubic-PA OP1dB); analytic IIP2 now includes the LO-leak IM2 (BUD-04 not met by preset). Worktrees are manual (PROJECT_RF_wt/), harness isolation is broken here.
- Phase 4, 2026-12-01, merge of trxsim-gui (1b4cb5b): PySide6 GUI on the real sim (fake opt-in via TRXSIM_FAKE_SIM=1), measure.spectrum, wanted-tone dBc, TX EVM with real-mixer caveat; noise convention from QSettings shows dirty (owner). Reviewed twice, findings fixed. 256 + 3 slow tests green. GUI I/Q option deferred to Phase 6.
- Phase 5, 2026-12-02, commits 22991fe, 20e8249 + review fixes: F7-F12 engines, CLI (sweep, tones, tornado, mc, iface, compare, export, import-csv), GUI (Sweeps/Tone plan tabs, Compare, Monte Carlo, Sensitivity, Interface check, Export, CSV import), run.py launcher. Reviewed, must-fix and most minor findings fixed. 306 + 3 slow tests green. Open: I3+I7 shared LO load sum not checked; UMIX LO input and PA input R||C not in the schema (interface check reports open).
