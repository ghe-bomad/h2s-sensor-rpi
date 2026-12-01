# Automated calibration run: design

Agreed 2026-12-01.

## Why

Every 4-H2S-1000 cell needs its own zero and span calibration (docs/calibration.md). So far this is done by hand with a fixed-flow regulator. We have two Bronkhorst FLEXI-FLOW Compact FF-A20K mass flow controllers (MFCs), a 500 ppm H2S bottle and building compressed air. We want one command that runs the whole calibration, logs everything with timestamps and writes the cell's calibration file.

Two students calibrate their own cells (same type, same gas line, their own loggers) during the same run. They only need the gas concentration over time from the run log, so the log must cover the whole run, ramps included, with UTC timestamps.

## Goals

- One command on a Mac runs the full sequence: warm-up, zeros, two span points, final zero, MFC purge.
- One CSV per run, a row every 2 s from start to end: time, step, both MFCs, the concentration computed from the measured flows with its uncertainty, and the reference board's readings.
- At the end: per-step averages, settling times, the new `i0_ua`, `sensitivity_ua_per_ppm` and `cal_temp_c`, a linearity check, and a new calibration file for the reference cell.
- As little H2S as possible in the H2S MFC: warm-up and zeros on air only, and the H2S MFC purged with air at the end.
- A handout for the students: an overview of the test and how to log their data (below).

## Non-goals

- Plumbing instructions for the students' sensors (sit on the same line, handled separately).
- Running on the deployment Raspberry Pi. This is standalone, on a Mac.
- More than two span points. The calibration is one coefficient plus a zero; the second point only checks linearity.
- Clean-air zero at every power-up on site. Not needed: zero drift with temperature is compensated, ageing is covered by the 6-monthly calibration. After power-up the cell needs time to settle, so the first minutes are discarded. If a zero check on site is wanted later, it is a gasmon change.

## Anti-goals

- The H2S MFC must never be left flowing H2S after the script ends, whatever the exit path.
- Never overwrite an existing calibration file.

## Constraints and facts

- **MFCs:** FF-A20K, 0 to 20 ln/min, accuracy ±0.8 % Rd plus ±0.2 % FS (±0.04 ln/min), turndown 1:500 (min 0.04 ln/min for air), +24 V supply, USB-C service interface (datasheet in `hardware/datasheets/`). Bottle gas is set to fluid "Air"; at 500 ppm the error of that is negligible.
- **Existing MFC code:** `software/calibration/flexi_flow.py` (untracked) drives one MFC with `propar`: setpoint DDE 206, measured flow DDE 205 (index 2 and 3 give inlet and outlet pressure), fluid DDE 24, temperature DDE 142.
- **Sensor:** the H2S board on an Adafruit MCP2221A USB-I2C breakout. The board needs 5 V (it regulates its own 3.3 V): breakout 5V to board 5V, GND, SDA, SCL. `h2s_reader` only uses `read_byte`, `read_byte_data`, `write_byte_data`, `read_i2c_block_data` and `write_i2c_block_data`, so a small bus class over the MCP2221A lets the reader run unchanged.
- **Accuracy of the dilution** (MFC spec only, certificate on top), concentration C = C_bottle × Q_h2s / (Q_h2s + Q_air):

  | Point | Flows (H2S + air) | Uncertainty (RSS / worst case) |
  |---|---|---|
  | 500 ppm | 0.5 + 0, bottle only | certificate only |
  | 200 ppm | 2 + 3 = 5 ln/min | ±2.1 % / ±3.0 % |

  Formula, with e(Q) = 0.008 × Q + 0.04 ln/min per MFC (Rd and FS terms added, as a worst case per instrument; the two MFCs independent):

  ```
  u_rel(C) = sqrt( (Q_air / Q_tot × e(Q_h2s) / Q_h2s)^2 + (e(Q_air) / Q_tot)^2 + u_bottle_rel^2 )
  ```

  The table leaves out `u_bottle_rel`; "worst case" adds the two MFC terms linearly.

## Approaches considered

1. **USB-I2C adapter on the Mac (chosen).** One Python program, one clock, `h2s_reader` reused unchanged, no firmware. Costs an MCP2221A breakout.
2. **ESP32 bridge with its own firmware.** Works, but a second codebase that duplicates the reader or needs its own protocol.
3. **A second Raspberry Pi** with board and MFCs. Code runs as is, but needs another Pi, SD card and network.

## The sequence (default plan in the config)

| Step | Gas | Flow (ln/min) | Duration |
|---|---|---|---|
| `warmup` | air through the cap | 0.5 air | 60 min (overnight before the first run) |
| `zero_5` | air | 5 air | 5 min |
| `zero_0.5` | air | 0.5 air | 5 min |
| `span_200` | 200 ppm | 2 H2S + 3 air | min 5, until stable, max 15 min |
| `span_500` | 500 ppm | 0.5 H2S, air 0 | min 5, until stable, max 15 min |
| `zero_end` | air | 5 air | 10 min |
| `purge` | air through the H2S MFC | 2 on the H2S MFC | 5 min, after the operator swaps its inlet to air and presses Enter |

Low before high, so H2S taken up by the tubing at 500 ppm cannot leak into the 200 ppm step. Zero at both span flows so each span is compared with a zero at its own flow. Expected bottle gas use: about 10 to 30 L per run.

**Stable:** a span step ends once it has run its minimum time and the slope of `i_we_ua` (linear fit over the last 120 s) is below 1 % per minute of the step's signal above the zero (|I − i0|), or 0.005 µA/min, whichever is larger. At the maximum time it ends anyway and is marked not stable. Zero steps run their fixed time. The result of every step is the average of its last 60 s.

## Results

- `i0_ua` = `zero_0.5` (the deployment flow is about 0.35 L/min).
- `sensitivity_ua_per_ppm` = (I(`span_500`) − I(`zero_0.5`)) / C(`span_500`): the bottle point has no dilution error.
- Check: (I(`span_200`) − I(`zero_5`)) / C(`span_200`) must agree within 5 %; the summary says pass or fail.
- `cal_temp_c` = mean `temp_c` over the two span averaging windows.
- Also reported: `zero_5` vs `zero_0.5` (flow effect), `zero_end` vs `zero_0.5` (recovery and drift), settling time per step.

## The program

- **Where:** a package `h2s_calibration` in `software/calibration/`, installed from the same `software/pyproject.toml` as an extra (`pip install -e ".[calibration]"`, adds `propar` and `EasyMCP2221`), command `h2s-calibrate`. `flexi_flow.py` becomes its MFC module.
- **Command:** `h2s-calibrate run cal.toml` runs the plan. `h2s-calibrate check cal.toml` only connects to both MFCs and the board and prints one reading of each (bench check, no gas).
- **Config `cal.toml`** (example file shipped): bottle concentration and its relative uncertainty from the certificate, balance gas (for the record), each MFC's serial port and address, the reference cell's current calibration file (for the ppm column), output directory, sample interval (2 s), and the plan (steps with flows, minimum, maximum, stable or fixed). Bottle concentration has no default: the run refuses to start without it.
- **Before gas flows:** print the plan, the expected duration and bottle gas use, and ask the operator to confirm: bottle on the H2S MFC, building air on the air MFC, outlet vented to the fume hood, students logging. Enter to start.
- **Output:** a new directory per run, `runs/<UTC start time>/`, with `run.csv`, `summary.txt`, `summary.json`, a copy of `cal.toml`, and `cell-<UTC date>.toml` (the new calibration file, never overwriting).
- **CSV columns:** `time_utc` (ISO 8601 with milliseconds, Z), `t_s` (seconds since start), `step`, `t_step_s`, `stable` (0/1, set once the step is stable), for each MFC (`h2s_`, `air_`): `setpoint_lnpm`, `flow_lnpm`, `p_in_bara`, `p_out_bara`, `temp_c`; then `conc_ppm` and `conc_unc_ppm` (from measured flows, RSS of both MFC specs and the certificate; empty while the total flow is below 0.04 ln/min), then the reference board: `ppm`, `i_we_ua`, `vout_v`, `temp_c`, `r_ntc_ohm`, `saturated`. A failed read leaves its cells empty; the row is still written. Each row is flushed.
- **Steps change** by setting both MFC setpoints together. The step name changes in the same row as the setpoint change, so ramps belong to the new step.
- **Concentration rules:** when the air setpoint is 0, `conc_ppm` is the bottle value and `conc_unc_ppm` the certificate uncertainty only (the measured air flow is ignored: a closed MFC leaks far below its accuracy). When the H2S setpoint is 0, `conc_ppm` is 0 and `conc_unc_ppm` empty. Otherwise the formula above with the measured flows.
- **Purge:** after `zero_end` the H2S setpoint stays 0 and the air MFC runs at 0.5 ln/min while the script waits for Enter (step `purge_wait`, logged like any other step). Then the air MFC goes to 0 and the H2S MFC runs 2 ln/min of air for 5 min into the same line and vent (step `purge`).
- **Degraded runs (builder's call, see below):** `summary.txt` and `summary.json` are written for every run, also aborted ones, with what was completed. The calibration file is written only if `zero_0.5` and `span_500` completed. If a span step was not stable or the 5 % check failed, it is still written, with a `# WARNING: ...` comment on top, and the exit code is 1. An aborted run exits with 1 and writes no calibration file.
- **New calibration file:** `i0_ua`, `sensitivity_ua_per_ppm` and `cal_temp_c` from this run; every other key (`polarity`, `int_z`, temperature tables, `ntc_vsupply_v`) copied from the cell calibration file named in the config. That file is optional; without it the datasheet defaults are used for the board setup and the `ppm` column, and a note is printed. The results are computed from the raw current, so they do not depend on it.
- **Warm-up:** an ordinary step in the plan; shorten or remove it in the config if the board was powered long enough.
- **Clock:** the start prompt reminds the operator that the Mac must use automatic (network) time; no automatic check.
- **Safety:** on Ctrl-C, any error, or the end: H2S setpoint 0 first, then the air MFC runs 1 min at 5 ln/min to flush the cap, then 0. If an MFC stops answering: retry 3 times, then go to the safe exit; if the H2S MFC cannot be set to 0, print in large letters to close the bottle valve. A second Ctrl-C during the safe exit still sets the H2S MFC to 0.
- **Tests:** fake MFCs, fake I2C bus (the reader's `tests/fakes.py`) and a fake clock, so everything runs without hardware: sequence and setpoints, stability rule, concentration and uncertainty, results maths, safe exit on every path, CSV columns.

## Docs

- `docs/calibration.md`: the automated procedure becomes the main way; the manual one stays as a fallback.
- `docs/calibration-run-data.md`: the student handout (text below).
- `software/README.md`: install and use of `h2s-calibrate`.

## Left to the builder

- How the MCP2221A bus class maps the five calls onto EasyMCP2221.
- Checking on a real MFC which fluid index is "Air" (read the fluid name back), and whether pressures and temperature read as in `flexi_flow.py`.
- Internal structure, names, and the text layout of the summary.
- The H2S leak check after setting it to 0: read the measured H2S flow back after 5 s and warn (close the bottle valve) if it is above 0.04 ln/min.
- If an abort happens before the purge, the safe exit prints: close the bottle valve, then purge the H2S MFC by hand.

## Student handout (`docs/calibration-run-data.md`)

> ### H2S calibration run: what happens and how to log your data
>
> **The test.** Your cells sit on the same gas line as mine. Two mass flow controllers mix a certified 500 ppm H2S bottle (in synthetic air) with clean building air. The run takes about 1.5 to 2 hours:
>
> | Step | Gas | Flow (ln/min) | About |
> |---|---|---|---|
> | warm-up | clean air | 0.5 | 60 min |
> | zero_5 | clean air | 5 | 5 min |
> | zero_0.5 | clean air | 0.5 | 5 min |
> | span_200 | 200 ppm H2S | 5 | 5 to 15 min |
> | span_500 | 500 ppm H2S | 0.5 | 5 to 15 min |
> | zero_end | clean air | 5 | 10 min |
>
> Span steps end once my cell is stable. You get my log, `run.csv`, after the run.
>
> **Before the run**
> 1. Power your board at least 1 hour before the run (overnight the first time), so the cell is settled.
> 2. Sync your logger's clock to internet time, and check it: macOS, Settings > General > Date & Time, "Set time automatically"; Linux or Raspberry Pi, `timedatectl` must show `System clock synchronized: yes`; Windows, Settings > Time & language > "Set time automatically", then "Sync now". My log uses the same.
> 3. Log in UTC, or write down your time zone.
>
> **During the run**
> - Start logging before the warm-up starts and stop after `zero_end`. Never pause.
> - Log at least every 2 s, each row with its own timestamp (to the second or better).
> - Log the raw signal, not only ppm: the cell current (or the output voltage and your conversion to current) and the cell temperature.
> - Don't touch the gas line or your boards during the run. If something happens, write down the time.
>
> **My log (`run.csv`), the columns you need**
>
> | Column | Meaning |
> |---|---|
> | `time_utc` | time of the row, UTC |
> | `step` | current step (table above) |
> | `stable` | 1 once my cell is stable in that step |
> | `conc_ppm` | H2S concentration from the measured flows |
> | `conc_unc_ppm` | its uncertainty (flow controllers and bottle certificate) |
>
> `summary.txt` lists the 60 s averaging window of each step (start and end, UTC).
>
> **Your calibration**
> 1. For each step, average your cell current over the same 60 s window as in `summary.txt`.
> 2. Zero: `i0_ua` = your average in `zero_0.5`.
> 3. Sensitivity: `sensitivity_ua_per_ppm` = (your average in `span_500` − `i0_ua`) / `conc_ppm` of `span_500`.
> 4. Check: (your average in `span_200` − your average in `zero_5`) / `conc_ppm` of `span_200` should be within 5 % of step 3.
> 5. `cal_temp_c` = your mean cell temperature over the two span windows.
>
> If your cell is slower than mine and not flat yet at the end of a step, use the last 60 s anyway and say so in your report.
