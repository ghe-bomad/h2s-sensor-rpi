# Calibration

Cells differ a lot. The 4-H2S-1000 datasheet gives a sensitivity of 0.09 ± 0.04 µA/ppm and a zero current of up to ±0.4 µA, so an uncalibrated cell can be up to ±44 % off and show a few ppm in clean air. Every cell therefore needs a zero and a span calibration with certified test gas. The result goes into a calibration file (software/README.md).

| Effect | Size (datasheet) | Handled by |
|---|---|---|
| Sensitivity of one cell | 0.09 ± 0.04 µA/ppm | span, step 3 |
| Zero current of one cell | < ±0.4 µA at 20 °C (about ±4 ppm) | zero, step 2 |
| Temperature 15 to 35 °C | sensitivity −2 % to +1.5 %, baseline < 1 ppm | temperature compensation (datasheet curves) |
| Temperature 0 or 50 °C | sensitivity −6 % / +3 %, baseline +5.5 ppm at 50 °C | same; own curves (step 5) are better |
| Ageing | < 2 % of the signal per month | repeat steps 2 and 3 every 6 months |

## Not with rotten eggs

Rotten eggs or other home-made H2S give an unknown concentration that changes by the minute, mixed with other sulphur compounds and moisture. That can show at most that the cell responds, and only next to a reference meter. A calibration needs a known concentration.

## Automated run

The `h2s-calibrate` command runs the whole calibration on a Mac with two Bronkhorst FLEXI-FLOW FF-A20K mass flow controllers (MFCs): one on a certified H2S bottle, one on clean compressed air. It logs a row every 2 s for the whole run, works out the zero and the sensitivity, and writes a new calibration file. Other cells on the same gas line can be calibrated from its log: [calibration-run-data.md](calibration-run-data.md) is the handout for their owners.

### Equipment

- **Test gas:** certified H2S, about 500 ppm, in synthetic air or nitrogen. Enter its concentration and uncertainty from the certificate in the run config.
- **Zero air:** building compressed air, or synthetic air.
- **MFCs:** two FF-A20K (0 to 20 ln/min) on +24 V, each on its USB-C service port. Both run as fluid "Air"; at 500 ppm the bottle gas behaves like its balance gas.
- **H2S board:** on an Adafruit MCP2221A USB-I2C breakout: breakout 5V to CN1 5V, GND to GND, SDA to SDA, SCL to SCL. The board makes its own 3.3 V.
- **Gas line:** PTFE or FEP tubing; the two MFC outlets meet in a T, then the cell cap(s), then an open T vented to the fume hood, so nothing is pressurised.
- **Safety:** as for the manual procedure below.

### Install

```bash
cd software
python3 -m venv .venv && .venv/bin/pip install -e ".[calibration]"
```

The Bronkhorst library is the package `bronkhorst-propar`. The package called `propar` on PyPI is something else.

### Run

1. Copy `software/calibration/cal.example.toml`, enter the bottle values and the MFC ports (`ls /dev/tty.usbmodem*`, one MFC plugged in at a time), and the cell's current calibration file if it has one.
2. `h2s-calibrate check my-run.toml`: both MFCs answer and show fluid Air, and the board gives a reading. No gas flows.
3. Power the board at least 1 hour before the run (overnight the first time), or keep the `warmup` step.
4. `h2s-calibrate run my-run.toml`. It prints the plan, the time and the bottle gas it needs, and a checklist, then waits for Enter.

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

A span step is stable once the cell current changes by less than 1 % of its signal per minute (or 0.005 µA/min) over the last 2 minutes. The 500 ppm point comes straight from the bottle, so only the certificate limits its accuracy; the 200 ppm point (about ±2 % from the MFCs) checks that the response is linear.

Both MFCs are set to 0 as soon as the command connects. During the run the Mac is kept awake. Ctrl-C, closing the terminal window, an error, or an MFC that stops answering ends the run safely: the H2S MFC goes to 0 first, then air flushes the cap for 1 minute (further Ctrl-C presses are ignored until the files are written). If the H2S MFC was not purged, the command says so: close the bottle valve and purge it by hand. Keys typed before a prompt are discarded, so a stray Enter cannot start the purge.

### Results

Each run gets a folder `runs/<UTC start time>/`:

- `run.csv`: every row of the run (time, step, both MFCs, `conc_ppm` and `conc_unc_ppm` from the measured flows, the board's readings);
- `summary.txt` and `summary.json`: per step the 60 s averaging window, the averages, whether it was stable and how long it took; then `i0_ua` (from `zero_0.5`), `sensitivity_ua_per_ppm` (from `span_500`), `cal_temp_c`, the 200 ppm check, the flow effect (`zero_5` − `zero_0.5`) and the drift (`zero_end` − `zero_0.5`);
- `cell-<date>.toml`: the new calibration file. Other keys are copied from the cell's previous file. If a span step was not stable or the 200 ppm check is off by more than 5 %, the file starts with a `# WARNING` line and the command exits with 1. After a stopped run there is no calibration file.

Check the summary, then use the file with `h2s-reader --calibration` or copy its values into your config.

## Manual procedure (fallback)

Without the MFCs, with a fixed-flow regulator.

### Equipment

- **Test gas:** certified H2S in synthetic air or nitrogen, with a fixed-flow regulator (about 0.5 L/min). One concentration in the middle of your range is enough for a span; a second one, for example 50 and 500 ppm, also shows linearity.
- **Zero air:** synthetic air from a cylinder, or clean outdoor air.
- **Tubing:** PTFE or FEP only. H2S sticks to silicone and rubber, and even a short piece makes the reading creep up slowly.
- **Gas feed:** a cap or flow cell over the cell's face, fed through an open T-piece so the excess vents and nothing is pressurised.
- **For step 5:** a fridge, the lab, and an incubator or drying oven.
- **Safety:** H2S is toxic (immediately dangerous to life at 100 ppm) and dulls the sense of smell. Work in a fume hood, vent the exhaust outside, wear a personal H2S monitor, and follow your lab's rules for gas cylinders.

### Procedure

Log while you calibrate; the CSV has the current and the temperature you need:

```bash
h2s-reader --stream --interval 2 --average 4 --csv cal-run.csv
```

1. **Warm-up:** power the board for at least 1 hour before calibrating, and overnight the first time.
2. **Zero:** feed zero air for 10 minutes. Average `i_we_ua` over the last 2 minutes, which gives `i0_ua`. The average `temp_c` gives `cal_temp_c`.
3. **Span:** feed test gas at concentration C until the reading is flat (T90 < 45 s, so wait 3 to 5 minutes), then average the last minute as `I_gas`.

   ```
   sensitivity_ua_per_ppm = (I_gas − i0_ua) / C
   ```

   With two concentrations the two sensitivities should agree within about 5 %.
4. **Write the file and check:**
   - copy `software/calibration.example.toml`, enter `i0_ua`, `sensitivity_ua_per_ppm` and `cal_temp_c`;
   - run `h2s-reader --calibration my-cell.toml --stream` on the test gas; it should show C;
   - in zero air, the current should return to `i0_ua` within a few minutes.
5. **Own temperature curves (optional):** repeat steps 2 and 3 at several temperatures, for example 5, 20, 30 and 40 °C. Keep the board at each temperature for at least 1 hour, and let it warm up slowly after the fridge so no water condenses. With `i0(T)` and `S(T)` from each run and 20 °C as reference:

   ```toml
   temp_sensitivity_pct = [[5, 100 × S(5)/S(20)], [20, 100], [30, ...], [40, ...]]
   temp_baseline_ppm    = [[5, (i0(5) − i0(20)) / S(20)], [20, 0], [30, ...], [40, ...]]
   ```

   Use the 20 °C values for `i0_ua` and `sensitivity_ua_per_ppm` with `cal_temp_c = 20`.
6. **Repeat:** redo steps 2 and 3 every 6 months, or when readings disagree with a reference instrument.

## Calibrating at another temperature

Write down the cell temperature during the calibration as `cal_temp_c`. The software then converts the sensitivity to 20 °C using the temperature curve, so a calibration at 26 °C works as well as one at 20 °C.

## Recalculating old data

If you logged `i_we_ua` and `temp_c` (CSV), a later calibration can be applied to old data with `compensated_ppm()` from `h2s_reader.h2s_sensor` (docs/how-it-works.md).
