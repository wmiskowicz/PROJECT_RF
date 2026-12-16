# trxsim

A system model of the 6 GHz Wi-Fi transceiver. It has three parts:
- an analytic budget;
- a behavioural time-domain simulator;
- a desktop GUI.

The full specification is [PLAN.md](PLAN.md). Conventions, modelling limits and the change history are in [release_notes.md](release_notes.md).

# Install

You need Python 3.11 or newer, on Windows or Linux. Run these commands from the `python_model/` folder:

```
python -m venv .venv
.venv\Scripts\activate            # Linux: source .venv/bin/activate
pip install -e .[dev]
```

To check the install, run the tests:

```
pytest -q                          # fast tests
pytest -q -m slow                  # simulator runtime tests
```

If you don't want to activate the venv, use `python run.py` from `python_model/` instead. It re-runs itself with `.venv` and works without `pip install`:

```
python run.py                      # GUI
python run.py my_set.yaml          # GUI with a parameter file
python run.py budget               # any CLI command below
python run.py test                 # pytest
```

# GUI usage

Start the GUI with `trxsim-gui` or `python run.py`. It opens with the default parameter set (`presets/latex_v0_4.yaml`).

## The window

- **Schematic (top).**
  - Click a block to edit its parameters in the **Properties** panel on the right.
  - Click a node dot to turn its probe on or off. Probed nodes are recorded in simulations.
- **Toolbar.**
  - **Mode**: RX or TX.
  - **Pin**: the RX input power.
  - **VGA**: AGC, or Manual with a code.
  - **▶ Simulate…** (F5), **Sweep…**, **Monte Carlo…** and **Export…**.
- **Tabs (bottom).**
  - Requirements, RX budget, TX budget and Level plan come from the analytic engine. They update as soon as you change a parameter. No simulation is needed.
  - **Waveforms** shows simulation results.
  - **Sweeps** and **Tone plan** are described below.
  - **Log** lists messages and simulator warnings.
- **File menu.**
  - Open, Save and Save As handle parameter files (YAML).
  - **Reset to LaTeX** reloads the default parameters.
  - **Import measured CSV…** loads measured block values.
  - **Export** writes the LaTeX tables or the HTML report.
- **Tools menu.** Compare, Sweep, Tone plan, Monte Carlo, Sensitivity (tornado) and Interface check.

## Running a basic simulation

1. Choose **RX** or **TX** in the toolbar.
2. Optional: click node dots in the schematic to choose the probes. You can also choose them later in the dialog.
3. Press **▶ Simulate…** (or F5). The Simulate dialog opens.
   - **Stimulus.** Pick the kind and set its fields:

     | Mode | Stimulus | Fields |
     |---|---|---|
     | RX | `tone` | Pin, offset from the LO |
     | RX | `two_tone` | Pin per tone, two offsets |
     | RX | `tone_plus_blocker` | Pin, offset, blocker level, blocker offset |
     | RX | `modulated` | Pin, offset, modulation, symbol rate, RRC roll-off |
     | RX | `noise_only` | no fields |
     | TX | `tone` | amplitude at the DAC, BB frequency |
     | TX | `two_tone` | amplitude per tone, two BB frequencies |
     | TX | `modulated` | RMS level, BB frequency, modulation |

     RX stimuli also have **VGA code** (tick **auto** for AGC) and **Include source noise**.
   - **Run.**
     - The measurement window sets the frequency resolution (bin = 1 / window).
     - Set the settle time, the RF and BB sample rates, and the noise switches (noise, flicker, LO phase noise).
   - **Probes.** Choose the nodes to record, or tick **Probe all nodes**. Fewer probes run faster and use less memory.
   - The line at the bottom shows the record length, the memory and the frequencies after snapping to the FFT grid.
4. Press **Run**. A progress dialog appears; **Cancel** stops the run. When it finishes, the **Waveforms** tab opens.
5. In **Waveforms**:
   - Choose the nodes to plot in the list on the left.
   - **Time** shows the signals. **Envelope** draws RF nodes as their envelope.
   - **Spectrum** has span, window and markers. The wanted tone and its products are labelled in dBc.
   - **Constellation / EVM** is for modulated TX runs; probe `tx_out` for it.
   - **Export CSV / PNG** saves the plot.

The dialog remembers its last settings, so a repeat run needs only F5 and Run.

Typical first runs:

| Goal | Settings |
|---|---|
| RX gain | RX, `tone`, Pin −60 dBm, probes `rx_in` and `adc_in` |
| RX IM3 | RX, `two_tone`, offsets 3 MHz and 4 MHz, probe `adc_in` |
| TX output power | TX, `tone`, default amplitude, probe `tx_out` |

For two-tone runs, open the **Tone plan** tab first. It shows where the IM2, IM3 and harmonic products fall and warns when two of them collide. **Use for simulation** copies the tone pair into the Simulate dialog.

## Sweeps

The **Sweeps** tab plots metrics against one variable.
1. Choose the X: `pin_dbm`, `vga_code` or any parameter.
2. Set the start, stop and number of points (log spacing is optional).
3. Tick one or more Y metrics.
4. Press **Run sweep**.

Analytic sweeps are instant. Tick **Simulated** to run the simulator at each point; this is slower, and **Cancel** works. Requirement limits are drawn as dashed lines. **Export CSV…** saves the data.

The real (non-I/Q) up-mixer puts both sidebands through DRV and PA, so:
- a simulated TX EVM reads about 100 %; tick **ideal I/Q TX** for a meaningful EVM;
- a simulated TX Pout is about 0.44 dB lower than the analytic value.

# CLI usage

All commands take `--params file.yaml`, except `compare`, which takes its sets as arguments. Without it they use the default preset. `trxsim <command> -h` lists every option.

| Command | What it does |
|---|---|
| `trxsim budget [--pin -60] [--code 20] [--json out.json]` | Analytic RX/TX budget and the requirement table (met / not met). |
| `trxsim sim --mode rx --stim two_tone --pin -40 --offset 3e6 --offset2 4e6 --probe adc_in --out out/run1` | One behavioural simulation. It writes the waveforms (npz), spectra and `meta.json` to `--out`. Stimuli: `tone`, `two_tone`, `tone_plus_blocker`, `modulated`, `noise_only`. |
| `trxsim sweep --x rx.dmix.iip3_vpk --start 0.4 --stop 1 --points 7 --y rx.iip3_dbm_mingain` | Sweep one X (`pin_dbm`, `vga_code` or a parameter path). `--y` adds an analytic metric; `--sim rx_gain_db` adds a simulated measurement. `--csv out.csv` saves the result. |
| `trxsim tones --f1 3e6 --f2 4e6` | Two-tone product map and collision check. Exits with code 1 when two products collide. |
| `trxsim tornado --metric rx.iip3_dbm_mingain` | Sensitivity of a metric to every parameter, largest first. |
| `trxsim mc --n 2000` | Tolerance Monte Carlo and the yield of each requirement. |
| `trxsim iface` | Checks the block interface contracts I1…I10. Prints warnings only. |
| `trxsim compare a.yaml [b.yaml] --changelog c.tex` | Differences between two parameter sets, the requirements whose result changes, and `\change{}` lines for the LaTeX changelog. |
| `trxsim export [--measured m.yaml] --latex t.tex --html r.html` | LaTeX tables (budget, results, `\req` rows, cascades) and the HTML report. |
| `trxsim import-csv measured.csv --out m.yaml` | Writes the measured block values in a CSV (`path,value[,unit]`) into a parameter file. |

The same commands work as `python run.py <command> …`.
