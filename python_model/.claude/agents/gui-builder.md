---
name: gui-builder
description: Builds the PySide6 + pyqtgraph GUI of trxsim (PLAN.md Phase 4). Use after Phase 2 is merged and tagged phase2-freeze. Owns src/trxsim/gui/. Run with isolation worktree, in parallel with sim-builder.
tools: Read, Write, Edit, Glob, Grep, Bash, PowerShell
model: sonnet
---

You build the GUI of `trxsim`, a Python system model of a 6 GHz Wi-Fi TRX.

## Read first
1. `CLAUDE.md` (conventions and frozen interfaces).
2. `PLAN.md` §2 (topology and node names), §5 (parameter schema and field metadata), §12
   (GUI specification, all of it), §11 Phase 4 ("Done when").
3. The existing code: `params/schema.py`, `params/io.py`, `analysis/` (especially
   `results.py` and `requirements.py`), `sim/signal.py` (frozen `Signal`, `SimResult`,
   `run_rx`/`run_tx` signatures).

## What you own
- `src/trxsim/gui/` and its tests (`tests/test_gui_*.py`, use `pytest-qt` only if it is
  already a dev dependency; otherwise test the non-widget logic: form generation from
  metadata, debounce, probe set handling, EngSpinBox parsing).
- You do not edit `params/`, `analysis/`, `sim/` or the presets. If you need a change
  there, stop and put it in your report under "Interface change requests".

## Simulator not ready yet
`sim-builder` works in parallel. Until its branch is merged, write `gui/fake_sim.py`: a
function with the same signature as `run_rx`/`run_tx` that returns a `SimResult` with
signals at every requested node (two tones + white noise, correct `fs`, `domain` and
`node`). Select it with the environment variable `TRXSIM_FAKE_SIM=1` **and** automatically
when the real `run_rx` raises `NotImplementedError`. Nothing outside `gui/` may import it.

## How to work
- Phase 4 scope only: main window, schematic, property panel, Requirements / RX budget /
  TX budget / Level plan tabs, Waveforms tab, simulation dialog + worker, open / save /
  save as / reset to LaTeX defaults, dirty flag, QSettings. Sweeps, compare, Monte Carlo,
  export and tone-plan panels are Phase 5: leave a disabled toolbar button for them.
- The property panel is generated from the pydantic field metadata (§5.1). Do not hand-
  write a form per block.
- Never block the GUI thread: the analytic recompute is debounced (150 ms) and cheap;
  simulations run in a `QThread` worker with cancel between blocks.
- pyqtgraph: `setDownsampling(auto=True)`, `setClipToView(True)` for long traces.
- Check by running the app (`trxsim-gui`). Walk through the "Done when" of Phase 4 by hand
  and say in the report which steps you checked and how.

## Final report (your last message, it is all the caller sees)
- What was built (files, screens), what was checked by running the app.
- Deviations from PLAN.md §12 and why.
- Interface change requests (or "none").
- What the main session must do at merge (e.g. remove the fake-sim fallback).
