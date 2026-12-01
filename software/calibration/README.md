# h2s-calibrate: automated calibration run

`h2s-calibrate` calibrates the 4-H2S-1000 cell on the H2S board with certified test gas, from a Mac. It drives two Bronkhorst mass flow controllers (MFCs), one on an H2S bottle and one on clean air, steps through zero and span points, logs everything every 2 s and writes the cell's new calibration file.

Other cells on the same gas line can be calibrated from the same run: they only need the time and concentration columns of its log. [docs/calibration-run-data.md](../../docs/calibration-run-data.md) is a handout for their owners.

## Hardware

| Part | Notes |
|---|---|
| 2 × Bronkhorst FLEXI-FLOW Compact FF-A20K | 0 to 20 ln/min, ±0.8 % of reading ±0.04 ln/min; +24 V on the D-sub, USB-C service port to the Mac. Both run as fluid "Air". |
| Certified H2S bottle | about 500 ppm in synthetic air or nitrogen; concentration and uncertainty from its certificate |
| Clean air | building compressed air or synthetic air |
| Adafruit MCP2221A USB-I2C breakout | to the board's CN1: 5V to 5V, GND to GND, SDA to SDA, SCL to SCL (the board makes its own 3.3 V) |
| Gas line | PTFE or FEP tubing; the two MFC outlets meet in a T, then the cell cap(s), then an open T vented to the fume hood, so nothing is pressurised |

Work in a fume hood: H2S is toxic and dulls the sense of smell (see the safety notes in [docs/calibration.md](../../docs/calibration.md)).

## Install

```bash
cd software
python3 -m venv .venv
.venv/bin/pip install -e ".[calibration]"
```

This adds `bronkhorst-propar` (Bronkhorst's library, imported as `propar`) and `EasyMCP2221`. The PyPI package called plain `propar` is an unrelated tool; don't install it.

## Configure

Copy [cal.example.toml](cal.example.toml) and fill in:

- `[bottle]`: `ppm` and `rel_uncertainty` from the certificate (the run refuses to start without `ppm`), and the balance gas;
- `[mfc.h2s]` and `[mfc.air]`: serial port and address of each MFC (`ls /dev/tty.usbmodem*` with one MFC plugged in at a time). Label the USB cables: the program cannot tell swapped MFCs apart;
- `cell_calibration` (optional): the cell's current calibration file. Its `polarity`, `int_z` and temperature tables are used for the board and copied into the new file;
- `output_dir` and `interval_s` (default `runs` and 2 s);
- the `[[step]]` plan. The example holds the default plan below.

## Run

```bash
h2s-calibrate check my-run.toml   # both MFCs to 0, fluid Air, one reading of each device; no gas flows
h2s-calibrate run my-run.toml     # the whole calibration
```

`run` prints the plan, the time and the bottle gas it needs, and a checklist, then waits for Enter. The default plan:

| Step | H2S MFC (ln/min) | Air MFC (ln/min) | Duration |
|---|---|---|---|
| `warmup` | 0 | 0.5 | 60 min |
| `zero_5` | 0 | 5 | 5 min |
| `zero_0.5` | 0 | 0.5 | 5 min |
| `span_200` | 2 | 3 | 5 to 15 min, until stable |
| `span_500` | 0.5 | 0 | 5 to 15 min, until stable |
| `zero_end` | 0 | 5 | 10 min |
| `purge_wait` | 0 | 0.5 | until you have closed the bottle valve, moved the H2S MFC inlet to air and typed `purge` |
| `purge` | 2 (air) | 0 | 5 min |

About 1.5 to 2 hours and 10 to 30 L of bottle gas.

- **Why these points:** the 500 ppm point is the bottle gas alone, so only the certificate limits its accuracy, and it gives the sensitivity. The 200 ppm point is a dilution (about ±2 % from the MFC specs) and checks that the response is linear. Each span is compared with a zero at its own flow, and low comes before high so H2S taken up by the tubing at 500 ppm cannot reach the 200 ppm step.
- **Stable:** from its minimum time on, a span step ends at the first row where the cell current changes by less than 1 % of its signal per minute (or 0.005 µA/min) over the last 2 minutes. At its maximum time it ends anyway and is marked not stable.
- **Concentration:** worked out from the measured flows, `C = C_bottle × Q_h2s / (Q_h2s + Q_air)`, with the uncertainty from both MFC specs and the certificate. With the air MFC at 0 it is the bottle value; after `purge_wait` it is 0.

## Safety

- Both MFCs are set to 0 as soon as the program connects, and the Mac is kept awake during the run.
- Ctrl-C, closing the terminal window, an error, or an MFC that stops answering (3 tries) ends the run safely: the H2S MFC goes to 0 first, then air flushes the cap for 1 minute. Further Ctrl-C presses are ignored until the files are written.
- After setting it to 0, the program reads the H2S MFC back and tells you to close the bottle valve if gas still flows, or if it could not set it to 0.
- If the H2S MFC was not purged with air, it tells you to close the bottle valve and purge it by hand.
- Keys typed before a prompt are discarded, so a stray Enter cannot start the purge.

## Results

Each run gets a folder `runs/<UTC start time>/`:

| File | Content |
|---|---|
| `run.csv` | a row every 2 s for the whole run: `time_utc`, `t_s`, `step`, `t_step_s`, `stable`, setpoint, flow, pressures and temperature of both MFCs, `conc_ppm`, `conc_unc_ppm`, and the board's `ppm`, `i_we_ua`, `vout_v`, `temp_c`, `r_ntc_ohm`, `saturated` |
| `summary.txt`, `summary.json` | per step the 60 s averaging window (UTC), averages, stable or not, settling time; then the results below |
| `cal.toml` | a copy of the run config |
| `cell-<date>.toml` | the new calibration file, never overwriting an existing one |

The results:

- `i0_ua` = current in `zero_0.5`;
- `sensitivity_ua_per_ppm` = (current in `span_500` − `i0_ua`) / concentration;
- `cal_temp_c` = mean cell temperature over the two span windows;
- check: (`span_200` − `zero_5`) / concentration must agree within 5 %;
- flow effect (`zero_5` − `zero_0.5`) and drift (`zero_end` − `zero_0.5`).

The command exits with 0 when everything is fine. If a span step was not stable or the check failed, the calibration file starts with a `# WARNING` line and the exit code is 1. A stopped run, or a sensitivity that is not positive (wrong polarity or a dead cell), gives no calibration file. Check the summary, then use the file with `h2s-reader --calibration`.

## Before the first run with gas

Run `check` and confirm: both MFCs show fluid Air, their inlet and outlet pressures look right (read as in Bronkhorst's multi-channel layout, not yet verified on the FF-A20K), and the board gives a plausible current and temperature.

## Code

| Module | Content |
|---|---|
| `i2c_bus.py` | `Mcp2221Bus`: the five smbus2 calls `h2s_reader` needs, over the MCP2221A |
| `mfc.py` | `FlexiFlow`: setpoint, readings and fluid selection over propar |
| `config.py` | the run config and its checks |
| `analysis.py` | concentration and uncertainty, stability rule, step averages, calibration maths |
| `runlog.py` | the CSV log |
| `runner.py` | the step sequence, sampling and the safe exit |
| `output.py` | summaries and the calibration file |
| `__main__.py` | the `h2s-calibrate` command |

The tests (`software/tests/test_cal_*.py`) use fake MFCs, a fake I2C bus and a fake clock, so they run without hardware: `cd software && .venv/bin/pytest -q`.
