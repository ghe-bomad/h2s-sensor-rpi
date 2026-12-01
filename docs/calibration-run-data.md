# H2S calibration run: what happens and how to log your data

## The test

Your cells sit on the same gas line as mine. Two mass flow controllers mix a certified 500 ppm H2S bottle (in synthetic air) with clean building air. The run takes about 1.5 to 2 hours:

| Step | Gas | Flow (ln/min) | About |
|---|---|---|---|
| warm-up | clean air | 0.5 | 60 min |
| zero_5 | clean air | 5 | 5 min |
| zero_0.5 | clean air | 0.5 | 5 min |
| span_200 | 200 ppm H2S | 5 | 5 to 15 min |
| span_500 | 500 ppm H2S | 0.5 | 5 to 15 min |
| zero_end | clean air | 5 | 10 min |

Span steps end once my cell is stable. You get my log, `run.csv`, after the run.

## Before the run

1. Power your board at least 1 hour before the run (overnight the first time), so the cell is settled.
2. Sync your logger's clock to internet time, and check it. My log uses the same.
   - macOS: Settings > General > Date & Time, "Set time automatically".
   - Linux or Raspberry Pi: `timedatectl` must show `System clock synchronized: yes`.
   - Windows: Settings > Time & language > "Set time automatically", then "Sync now".
3. Log in UTC, or write down your time zone.

## During the run

- Start logging before the warm-up starts and stop after `zero_end`. Never pause.
- Log at least every 2 s, each row with its own timestamp (to the second or better).
- Log the raw signal, not only ppm: the cell current (or the output voltage and your conversion to current) and the cell temperature.
- Don't touch the gas line or your boards during the run. If something happens, write down the time.

## My log (`run.csv`): the columns you need

| Column | Meaning |
|---|---|
| `time_utc` | time of the row, UTC |
| `step` | current step (table above) |
| `stable` | 1 once my cell is stable in that step |
| `conc_ppm` | H2S concentration from the measured flows |
| `conc_unc_ppm` | its uncertainty (flow controllers and bottle certificate) |

`summary.txt` lists the 60 s averaging window of each step (start and end, UTC).

## Your calibration

1. For each step, average your cell current over the same 60 s window as in `summary.txt`.
2. Zero: `i0_ua` = your average in `zero_0.5`.
3. Sensitivity: `sensitivity_ua_per_ppm` = (your average in `span_500` − `i0_ua`) / `conc_ppm` of `span_500`.
4. Check: (your average in `span_200` − your average in `zero_5`) / `conc_ppm` of `span_200` should be within 5 % of step 3.
5. `cal_temp_c` = your mean cell temperature over the two span windows.

If your cell is slower than mine and not flat yet at the end of a step, use the last 60 s anyway and say so in your report.
