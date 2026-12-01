# Automated Calibration Run Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One command on a Mac (`h2s-calibrate run cal.toml`) runs the H2S calibration with two Bronkhorst MFCs, logs everything every 2 s, and writes the cell's new calibration file.

**Architecture:** A new package `h2s_calibration` next to `h2s_reader` in `software/`, installed as an extra. Small modules with one job each: an MCP2221A bus class so `h2s_reader` runs unchanged on the Mac, an MFC driver over `propar`, the run config, the maths (concentration, uncertainty, stability, results), the CSV log, the runner (sequence and safe exit), the output files and the CLI. Hardware sits behind small interfaces, so all tests run with fakes and a fake clock.

**Tech Stack:** Python 3.11+, `propar` (Bronkhorst), `EasyMCP2221`, `tomllib`, `csv`, `json`, pytest.

**Spec:** `docs/superpowers/specs/2026-12-01-calibration-run-design.md`

## Global Constraints

- Python 3.11 or newer; new runtime dependencies only `propar` and `EasyMCP2221`, as the optional extra `calibration`. `h2s_reader` keeps `smbus2` as its only dependency and its behaviour does not change.
- All tests run without hardware (fakes, fake clock); `cd software && .venv/bin/pytest -q` stays green.
- MFC accuracy model: e(Q) = 0.008 × Q + 0.04 ln/min per MFC. Minimum meaningful total flow: 0.04 ln/min.
- Sample interval 2 s by default; every row is written and flushed, also when a read fails (empty cells).
- On every exit path the H2S MFC setpoint goes to 0 first. Never overwrite an existing calibration file.
- Do not modify or delete the untracked `software/calibration/flexi_flow.py` or `hardware/datasheets/*`; they belong to the user. Stage files by explicit path.
- Writing style for docs and messages: plain, professional, no em-dashes. In the student handout the user's cell and log are "my/mine", never "our".
- Commit message trailer:
  ```
  Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
  Claude-Session: https://claude.ai/code/session_01PL5KunhipMHDcpEbU88asK
  ```

## Review Focus

1. An MFC stops answering in the middle of a span step: after 3 retries the run goes to the safe exit, the H2S MFC is set to 0, no calibration file is written, exit code 1. (Task 6)
2. The H2S board fails a read (I2C error): the row is still written with empty sensor cells, the run goes on, and the stability fit ignores the missing values. (Task 6)
3. Ctrl-C while waiting for Enter in `purge_wait`, and a second Ctrl-C during the safe exit: the H2S MFC still ends at 0. (Task 6)
4. A span step reaches its maximum time without being stable: the run completes, the summary says so, the calibration file gets a `# WARNING` line and the exit code is 1. (Task 7)
5. Total measured flow below 0.04 ln/min, or the air MFC reading a small flow at setpoint 0: `conc_ppm` follows the setpoint rules, not the noisy reading. (Task 4)

## File Structure

```
software/
  pyproject.toml                       modify: package h2s_calibration, extra, script
  calibration/
    cal.example.toml                   create: example config with the default plan
    h2s_calibration/
      __init__.py                      create
      i2c_bus.py                       create: Mcp2221Bus (smbus2-like, 5 methods)
      mfc.py                           create: FlexiFlow driver over propar
      config.py                        create: RunConfig, Step, load_config, ConfigError
      analysis.py                      create: concentration, uncertainty, slope, stability, results
      runlog.py                        create: CSV columns and RunLog writer
      runner.py                        create: Runner (sequence, sampling, safe exit)
      output.py                        create: summary.txt / summary.json / cell file
      __main__.py                      create: h2s-calibrate run | check
  tests/
    cal_fakes.py                       create: FakeMcp, FakeInstrument, FakeMfc, FakeSensor, FakeClock
    test_cal_i2c_bus.py, test_cal_mfc.py, test_cal_config.py, test_cal_analysis.py,
    test_cal_runlog.py, test_cal_runner.py, test_cal_output.py, test_cal_cli.py
docs/
  calibration.md                       modify: automated procedure first, manual as fallback
  calibration-run-data.md              create: student handout (text from the spec)
software/README.md                     modify: install and use of h2s-calibrate
```

---

### Task 1: Packaging and the MCP2221A bus

**Files:**
- Modify: `software/pyproject.toml`
- Create: `software/calibration/h2s_calibration/__init__.py`, `software/calibration/h2s_calibration/i2c_bus.py`, `software/tests/cal_fakes.py`
- Test: `software/tests/test_cal_i2c_bus.py`

**Interfaces:**
- Produces: `Mcp2221Bus(device)` with `read_byte(addr) -> int`, `read_byte_data(addr, reg) -> int`, `write_byte_data(addr, reg, value) -> None`, `read_i2c_block_data(addr, reg, length) -> list[int]`, `write_i2c_block_data(addr, reg, data) -> None`; `Mcp2221Bus.open()` builds it from `EasyMCP2221.Device()` (lazy import). Errors from the device are raised as `OSError`.
- Produces: `tests/cal_fakes.py` with `FakeMcp` (records `I2C_write(addr, data, kind)` and answers `I2C_read(addr, size, kind)` from a dict keyed by `(addr, reg)`).

- [ ] **Step 1: pyproject.** Add `"h2s_calibration"` to packages with `[tool.setuptools.package-dir] h2s_calibration = "calibration/h2s_calibration"`; extra `calibration = ["propar>=1.1", "EasyMCP2221>=1.7"]`; script `h2s-calibrate = "h2s_calibration.__main__:main"`; pytest `pythonpath = [".", "tests", "calibration"]`.
- [ ] **Step 2: Write the failing tests**

```python
def test_write_byte_data_sends_register_and_value():
    mcp = FakeMcp(); Mcp2221Bus(mcp).write_byte_data(0x48, 0x10, 0x03)
    assert mcp.writes == [(0x48, [0x10, 0x03], "regular")]

def test_read_byte_data_uses_repeated_start():
    mcp = FakeMcp(regs={(0x48, 0x00): [0x01]})
    assert Mcp2221Bus(mcp).read_byte_data(0x48, 0x00) == 0x01
    assert mcp.writes == [(0x48, [0x00], "nonstop")] and mcp.reads == [(0x48, 1, "restart")]

def test_block_read_and_write():
    mcp = FakeMcp(regs={(0x49, 0x00): [0x10, 0xB9]})
    bus = Mcp2221Bus(mcp)
    bus.write_i2c_block_data(0x49, 0x01, [0xC3, 0x83])
    assert bus.read_i2c_block_data(0x49, 0x00, 2) == [0x10, 0xB9]
    assert (0x49, [0x01, 0xC3, 0x83], "regular") in mcp.writes

def test_reader_runs_unchanged_on_the_bus():
    # H2SSensor.configure() and read() over Mcp2221Bus with FakeMcp answering
    # status 0x01 and the AIN0/AIN2 conversions of tests/test_h2s_sensor.py
    # (VOUT_50PPM, NODE_25C): read().temp_c == pytest.approx(25.0, abs=0.1)

def test_device_errors_become_oserror():
    # FakeMcp(fail=True): every call raises a non-OSError; bus methods raise OSError
```

- [ ] **Step 3:** Run `.venv/bin/pytest -q tests/test_cal_i2c_bus.py`. Expected: FAIL (module missing).
- [ ] **Step 4: Implement** `i2c_bus.py`. Register reads: `I2C_write(addr, [reg], kind="nonstop")` then `I2C_read(addr, n, kind="restart")`; `read_byte`: `I2C_read(addr, 1)`. Check the EasyMCP2221 method names against its documentation; if they differ, adapt `FakeMcp` and the tests to the real API.
- [ ] **Step 5:** Run the tests, then the full suite. Expected: PASS.
- [ ] **Step 6: Commit** `pyproject.toml`, the package files, `cal_fakes.py`, the test file: "Calibration package and MCP2221A I2C bus".

### Task 2: MFC driver

**Files:**
- Create: `software/calibration/h2s_calibration/mfc.py`
- Modify: `software/tests/cal_fakes.py` (add `FakeInstrument`)
- Test: `software/tests/test_cal_mfc.py`

**Interfaces:**
- Produces: `MfcReading(setpoint_lnpm, flow_lnpm, p_in_bara, p_out_bara, temp_c)` (floats, frozen dataclass); `FlexiFlow(port, address, instrument=None)` with `set_flow(lnpm)`, `read() -> MfcReading`, `fluid_name() -> str`, `select_air()`, `close()`. `instrument` defaults to `propar.instrument(port, address)` (lazy import). Constants from `flexi_flow.py`: `SETPOINT = 206`, `MEASURE = 205`, `FLUID_SET = 24`, `TEMPERATURE = 142`, plus `FLUID_NAME = 25`. Any `None` or exception from propar raises `MfcError(OSError)`.

- [ ] **Step 1: Write the failing tests**

```python
def test_set_flow_writes_setpoint():
    inst = FakeInstrument(); FlexiFlow("p", 3, inst).set_flow(2.0)
    assert inst.written[-1] == (206, 2.0)

def test_read_collects_all_values():
    inst = FakeInstrument(values={(206, None): 2.0, (205, None): 1.98, (205, 2): 3.1,
                                  (205, 3): 1.02, (142, None): 22.5})
    assert FlexiFlow("p", 3, inst).read() == MfcReading(2.0, 1.98, 3.1, 1.02, 22.5)

def test_select_air_checks_the_fluid_name():
    # FakeInstrument where fluid index 0 is named "Air": select_air() writes (24, 0)
    # and fluid_name() returns "Air". If no index 0..7 is named "Air" (case-insensitive,
    # stripped), select_air() raises MfcError naming the fluids it found.

def test_none_or_exception_raises_mfc_error():
    # readParameter returning None, and writeParameter raising, both give MfcError
```

- [ ] **Step 2:** Run, expect FAIL.
- [ ] **Step 3: Implement** `mfc.py` from `flexi_flow.py` (do not edit that file). `select_air()` walks fluid indexes 0..7: write `FLUID_SET`, read `FLUID_NAME`, stop at "Air".
- [ ] **Step 4:** Run, expect PASS.
- [ ] **Step 5: Commit** "FLEXI-FLOW driver for the calibration run".

### Task 3: Run config

**Files:**
- Create: `software/calibration/h2s_calibration/config.py`, `software/calibration/cal.example.toml`
- Test: `software/tests/test_cal_config.py`

**Interfaces:**
- Produces: `Step(name: str, h2s_lnpm: float, air_lnpm: float, mode: Literal["fixed", "stable", "wait_enter"], min_s: float, max_s: float, prompt: str = "")`; `RunConfig(bottle_ppm: float, bottle_rel_unc: float, balance_gas: str, h2s_port: str, h2s_address: int, air_port: str, air_address: int, cell_calibration: Path | None, output_dir: Path, interval_s: float, steps: tuple[Step, ...])`; `load_config(path) -> RunConfig`; `ConfigError(ValueError)` listing every problem.
- TOML layout: `[bottle] ppm, rel_uncertainty, balance`; `[mfc.h2s] port, address`; `[mfc.air] port, address`; top-level `cell_calibration`, `output_dir = "runs"`, `interval_s = 2.0`; `[[step]]` tables with `name, h2s_lnpm, air_lnpm, mode, min_s, max_s, prompt`. Relative paths resolve against the config file's directory.

- [ ] **Step 1: Write the failing tests**

```python
def test_example_loads_with_the_agreed_plan():
    cfg = load_config(EXAMPLE_WITH_BOTTLE)   # example plus bottle.ppm = 498.0
    assert [s.name for s in cfg.steps] == ["warmup", "zero_5", "zero_0.5", "span_200",
                                           "span_500", "zero_end", "purge_wait", "purge"]
    span200 = cfg.steps[3]
    assert (span200.h2s_lnpm, span200.air_lnpm, span200.mode, span200.min_s, span200.max_s) == (2.0, 3.0, "stable", 300, 900)
    assert (cfg.steps[4].h2s_lnpm, cfg.steps[4].air_lnpm) == (0.5, 0.0)
    assert (cfg.steps[6].h2s_lnpm, cfg.steps[6].air_lnpm, cfg.steps[6].mode) == (0.0, 0.5, "wait_enter")
    assert (cfg.steps[7].h2s_lnpm, cfg.steps[7].air_lnpm, cfg.steps[7].min_s) == (2.0, 0.0, 300)
    assert cfg.interval_s == 2.0

def test_shipped_example_refuses_without_bottle_value():
    with pytest.raises(ConfigError, match="bottle.ppm"): load_config(EXAMPLE)

@pytest.mark.parametrize("change, msg", [
    ({"bottle": {"ppm": -5}}, "bottle.ppm"),
    ({"bottle": {"rel_uncertainty": 0.5}}, "rel_uncertainty"),      # must be 0..0.2
    ({"step_0": {"h2s_lnpm": 25}}, "h2s_lnpm"),                     # 0..20
    ({"step_0": {"mode": "maybe"}}, "mode"),
    ({"step_3": {"max_s": 100}}, "max_s"),                          # max_s >= min_s
    ({"interval_s": 0}, "interval_s"),
])
def test_rejects(tmp_path, change, msg): ...
```

Default plan values in `cal.example.toml` (from the spec): warmup 0/0.5 fixed 3600 s; zero_5 0/5 fixed 300; zero_0.5 0/0.5 fixed 300; span_200 2/3 stable 300..900; span_500 0.5/0 stable 300..900; zero_end 0/5 fixed 600; purge_wait 0/0.5 wait_enter with prompt "Close the bottle valve, move the H2S MFC inlet to building air, then press Enter."; purge 2/0 fixed 300. `bottle.ppm` is present but commented out. `rel_uncertainty = 0.02` with a comment to take it from the certificate.

- [ ] **Step 2:** Run, expect FAIL. **Step 3:** Implement. **Step 4:** Run, expect PASS.
- [ ] **Step 5: Commit** "Run config and example plan for the calibration run".

### Task 4: Maths

**Files:**
- Create: `software/calibration/h2s_calibration/analysis.py`
- Test: `software/tests/test_cal_analysis.py`

**Interfaces:**
- Produces:
  - `mfc_error(q: float) -> float` (0.008 q + 0.04).
  - `concentration(bottle_ppm, bottle_rel_unc, sp_h2s, sp_air, q_h2s, q_air) -> tuple[float | None, float | None]` (ppm, absolute uncertainty in ppm). Rules: `sp_h2s == 0` → `(0.0, None)`; `sp_air == 0` → `(bottle_ppm, bottle_ppm × bottle_rel_unc)`; measured total below 0.04 or a measured flow missing → `(None, None)`; else formula from the spec with measured flows (negative readings clamped to 0).
  - `slope_per_min(ts: list[float], ys: list[float]) -> float | None` (least squares, None with fewer than 3 points).
  - `is_stable(ts, ys, i_zero: float | None, window_s=120) -> bool`: slope over the last `window_s` below max(0.01 × |mean − i_zero|, 0.005) µA/min; `i_zero` None uses 0.005 only; False if the window holds less than 90 % of `window_s` of data.
  - `StepResult(name, start_utc, end_utc, mean_i_ua, mean_temp_c, mean_conc_ppm, conc_unc_ppm, n, stable, settle_s)` and `step_result(rows, name, window_s=60) -> StepResult` from the last 60 s of that step's rows (rows with empty current skipped).
  - `CalResult(i0_ua, sensitivity_ua_per_ppm, cal_temp_c, check_sensitivity, check_deviation_pct, check_passed, flow_effect_ua, drift_ua, all_stable)` and `calibrate(results: dict[str, StepResult]) -> CalResult` per the spec's Results section; raises `ValueError` if `zero_0.5` or `span_500` is missing. Check skipped (None, passed False) if `span_200` or `zero_5` is missing.

- [ ] **Step 1: Write the failing tests**

```python
def test_dilution_200_ppm():
    c, u = concentration(500.0, 0.01, 2.0, 3.0, 2.0, 3.0)
    assert c == pytest.approx(200.0) and u == pytest.approx(4.6737, rel=1e-3)

def test_bottle_only_ignores_air_reading():
    assert concentration(498.0, 0.02, 0.5, 0.0, 0.5, 0.012) == (498.0, pytest.approx(9.96))

def test_no_h2s_and_too_little_flow():
    assert concentration(500, 0.01, 0.0, 5.0, 0.0, 5.0) == (0.0, None)
    assert concentration(500, 0.01, 2.0, 3.0, 0.01, 0.02) == (None, None)
    assert concentration(500, 0.01, 2.0, 3.0, None, 3.0) == (None, None)

def test_measured_flows_drive_the_value():
    c, _ = concentration(500, 0.01, 2.0, 3.0, 2.1, 2.9)
    assert c == pytest.approx(210.0)

def test_slope_and_stability():
    ts = [i * 2.0 for i in range(61)]                         # 120 s
    assert slope_per_min(ts, [1.0 + 0.001 * t for t in ts]) == pytest.approx(0.06)
    assert not is_stable(ts, [10.0 + 0.002 * t for t in ts], i_zero=0.0)   # 0.12 > 0.1
    assert is_stable(ts, [10.0 + 0.001 * t for t in ts], i_zero=0.0)       # 0.06 < 0.1
    assert not is_stable(ts[:30], [10.0] * 30, i_zero=0.0)                  # window too short

def test_calibrate():
    r = {n: res(n, i) for n, i in [("zero_5", 0.10), ("zero_0.5", 0.06), ("span_200", 19.9),
                                   ("span_500", 49.6), ("zero_end", 0.08)]}
    # res() builds StepResults; span conc 200 and 500 ppm, temps 22 and 24 C
    cal = calibrate(r)
    assert cal.i0_ua == 0.06
    assert cal.sensitivity_ua_per_ppm == pytest.approx((49.6 - 0.06) / 500)
    assert cal.check_sensitivity == pytest.approx((19.9 - 0.10) / 200)
    assert cal.check_passed and cal.cal_temp_c == pytest.approx(23.0)
    assert cal.flow_effect_ua == pytest.approx(0.04) and cal.drift_ua == pytest.approx(0.02)
```

- [ ] **Step 2:** Run, expect FAIL. **Step 3:** Implement. **Step 4:** Run, expect PASS.
- [ ] **Step 5: Commit** "Concentration, uncertainty, stability and calibration maths".

### Task 5: CSV log

**Files:**
- Create: `software/calibration/h2s_calibration/runlog.py`
- Test: `software/tests/test_cal_runlog.py`

**Interfaces:**
- Produces: `COLUMNS` (exact order below); `Row` dataclass with one field per column (all optional except `time_utc`, `t_s`, `step`, `t_step_s`, `stable`); `RunLog(path)` with `write(row: Row)` (header once, flush after each row) and `close()`; `format_time(dt) -> str` ISO 8601 UTC with milliseconds and `Z`.
- `COLUMNS = ["time_utc", "t_s", "step", "t_step_s", "stable", "h2s_setpoint_lnpm", "h2s_flow_lnpm", "h2s_p_in_bara", "h2s_p_out_bara", "h2s_temp_c", "air_setpoint_lnpm", "air_flow_lnpm", "air_p_in_bara", "air_p_out_bara", "air_temp_c", "conc_ppm", "conc_unc_ppm", "ppm", "i_we_ua", "vout_v", "temp_c", "r_ntc_ohm", "saturated"]`

- [ ] **Step 1: Write the failing tests**

```python
def test_header_and_row(tmp_path):
    log = RunLog(tmp_path / "run.csv")
    log.write(Row(time_utc="2026-12-01T10:00:00.000Z", t_s=0.0, step="warmup", t_step_s=0.0, stable=0))
    log.close()
    lines = (tmp_path / "run.csv").read_text().splitlines()
    assert lines[0] == ",".join(COLUMNS)
    assert lines[1].startswith("2026-12-01T10:00:00.000Z,0.0,warmup,0.0,0,")
    assert lines[1].count(",") == len(COLUMNS) - 1        # missing values are empty cells

def test_format_time():
    assert format_time(datetime(2026, 12, 1, 10, 0, 0, 123456, tzinfo=timezone.utc)) == "2026-12-01T10:00:00.123Z"

def test_rows_are_flushed(tmp_path):
    # after write() and before close(), the file already holds the row
```

- [ ] **Step 2:** Run, expect FAIL. **Step 3:** Implement (floats written with sensible precision: flows 4 decimals, current 4, ppm 2, temperatures 2). **Step 4:** PASS.
- [ ] **Step 5: Commit** "CSV log for the calibration run".

### Task 6: Runner: sequence, sampling, safe exit

**Files:**
- Create: `software/calibration/h2s_calibration/runner.py`
- Modify: `software/tests/cal_fakes.py` (add `FakeMfc`, `FakeSensor`, `FakeClock`)
- Test: `software/tests/test_cal_runner.py`

**Interfaces:**
- Consumes: `RunConfig`, `Step` (Task 3); `MfcReading`, `MfcError` (Task 2); `concentration`, `is_stable` (Task 4); `RunLog`, `Row`, `format_time` (Task 5); a sensor object with `read(average) -> h2s_reader.Reading`.
- Produces: `Clock` protocol (`now() -> datetime`, `monotonic() -> float`, `sleep(s)`); `Runner(cfg, h2s_mfc, air_mfc, sensor, clock, log: RunLog, wait_enter: Callable[[str], None], say: Callable[[str], None])`; `Runner.run() -> RunOutcome`; `RunOutcome(completed: bool, aborted_reason: str | None, rows: list[Row], step_windows: dict[str, tuple[float, float]], stable: dict[str, bool], settle_s: dict[str, float | None], h2s_zero_failed: bool)`.
- Behaviour (from the spec):
  - Each step: set H2S then air setpoint in the same tick, the first row of the step carries the new step name; sample every `interval_s` on a fixed grid (`start + k × interval`), `sensor.read(average=4)`.
  - `fixed`: runs `min_s`. `stable`: at least `min_s`, ends at the first sample where `is_stable` holds (i_zero = mean current of the last completed zero step, the `zero_*` step run most recently), or at `max_s` with `stable=False`. `wait_enter`: logs rows while a background wait runs `wait_enter(prompt)`; the step ends when it returns.
  - `stable` column: 1 from the sample where the step became stable (fixed steps: 1 in their last 60 s).
  - A failed sensor read gives empty sensor cells; a failed MFC read retries 3 times within the tick, then aborts with reason "MFC h2s not answering" (or air).
  - Safe exit on completion, `KeyboardInterrupt`, or any exception: H2S setpoint 0 (retried 3 times, a second `KeyboardInterrupt` does not stop this), read the H2S flow after 5 s and `say` a warning to close the bottle valve if above 0.04 ln/min or if setting 0 failed (`h2s_zero_failed=True`); unless the run completed after `purge`, air 5 ln/min for 60 s (still logging rows, step `safe_exit`), then air 0. If the abort came before `purge`, `say` "Close the bottle valve, then purge the H2S MFC by hand."
  - The runner never writes summary or calibration files (Task 7).

- [ ] **Step 1: Write the failing tests** (FakeMfc records setpoints with clock time and returns a programmable `MfcReading`; FakeSensor returns `Reading`s from a function of time, or raises; FakeClock advances on `sleep`).

```python
def test_full_run_sequence_and_setpoints(tmp_path):
    # short plan: zero 10 s fixed, span 10..30 stable, purge_wait, purge 10 s, interval 2 s
    out = run_short(tmp_path, sensor=flat(5.0))
    assert out.completed
    assert h2s.setpoints[:3] == [0.0, 2.0, 0.0] and h2s.setpoints[-1] == 0.0
    steps = [r.step for r in out.rows]
    assert steps[0] == "zero" and "span" in steps and steps[-1] == "purge"

def test_rows_every_interval_and_step_change_row():
    # t_s values are 0, 2, 4, ... with no gaps across step changes;
    # the first row of "span" has h2s_setpoint_lnpm == 2.0

def test_stable_step_ends_early_and_marks_stable(): ...      # flat signal: ends at min_s
def test_unstable_step_runs_to_max_and_reports_not_stable(): # rising signal: ends at max_s, stable["span"] is False

def test_sensor_failure_leaves_empty_cells_and_continues():
    # FakeSensor raises OSError for 3 reads: those rows have i_we_ua None, run completes

def test_mfc_failure_aborts_and_zeroes_h2s():
    # air MFC read raises MfcError from t=12 s on: aborted_reason mentions "air",
    # H2S setpoint ends at 0, a safe_exit flush is not possible on air (it fails),
    # say() was called with the manual purge message

def test_ctrl_c_in_wait_enter_and_second_ctrl_c_in_safe_exit():
    # wait_enter raises KeyboardInterrupt; H2S set_flow(0) raises KeyboardInterrupt once
    # then succeeds: final H2S setpoint is 0, outcome.completed is False

def test_h2s_leak_warning():
    # after set_flow(0) the H2S MFC still reads 0.1 ln/min: say() warns to close the bottle valve

def test_concentration_column_follows_setpoint_rules():
    # span_500-like step (air setpoint 0, air reads 0.012): conc_ppm == bottle_ppm
```

- [ ] **Step 2:** Run, expect FAIL. **Step 3:** Implement. Keep the safe exit in one method used by every path (`try/except BaseException/finally`). **Step 4:** Run the runner tests and the full suite: PASS.
- [ ] **Step 5: Commit** "Calibration runner with safe exit".

### Task 7: Summary and calibration file

**Files:**
- Create: `software/calibration/h2s_calibration/output.py`
- Test: `software/tests/test_cal_output.py`

**Interfaces:**
- Consumes: `RunOutcome` (Task 6), `step_result`, `calibrate`, `CalResult` (Task 4), `h2s_reader.Calibration`.
- Produces: `write_outputs(run_dir: Path, cfg: RunConfig, outcome: RunOutcome, base_cal: Calibration) -> int` (exit code) writing `summary.txt`, `summary.json` always, and `cell-<UTC date>.toml` when allowed; `cal_toml(base: Calibration, cal: CalResult, warnings: list[str]) -> str`.
- Rules (spec): aborted → summaries only, exit 1. Completed but `zero_0.5` or `span_500` missing → summaries only, exit 1. Otherwise write the cell file; any span not stable or check failed → `# WARNING: <reason>` lines on top, exit 1; else exit 0. File name `cell-YYYY-MM-DD.toml`, and `-2`, `-3` … if it exists. All base keys copied: `polarity`, `int_z`, `temp_compensation`, `temp_sensitivity_pct`, `temp_baseline_ppm`, `ntc_vsupply_v`; new `i0_ua`, `sensitivity_ua_per_ppm`, `cal_temp_c`.
- `summary.txt` lists per step: averaging window start and end (UTC), mean current, mean temperature, mean `conc_ppm` ± uncertainty, stable yes/no, settling time; then the results, the check, flow effect, drift, warnings. `summary.json` holds the same as numbers.

- [ ] **Step 1: Write the failing tests**

```python
def test_good_run_writes_cell_file_that_loads(tmp_path):
    code = write_outputs(tmp_path, cfg, good_outcome(), Calibration(polarity=-1, int_z=0.67))
    assert code == 0
    cal = Calibration.from_toml(tmp_path / "cell-2026-12-01.toml")
    assert cal.polarity == -1 and cal.int_z == 0.67
    assert cal.i0_ua == pytest.approx(0.06)

def test_unstable_span_writes_warning_and_exit_1(tmp_path):
    code = write_outputs(tmp_path, cfg, outcome_with_unstable("span_200"), Calibration())
    text = (tmp_path / "cell-2026-12-01.toml").read_text()
    assert code == 1 and text.startswith("# WARNING:")
    Calibration.from_toml(tmp_path / "cell-2026-12-01.toml")    # still valid TOML

def test_aborted_run_writes_only_summaries(tmp_path):
    assert write_outputs(tmp_path, cfg, aborted_outcome(), Calibration()) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["summary.json", "summary.txt"]

def test_never_overwrites(tmp_path):
    (tmp_path / "cell-2026-12-01.toml").write_text("old")
    write_outputs(tmp_path, cfg, good_outcome(), Calibration())
    assert (tmp_path / "cell-2026-12-01.toml").read_text() == "old"
    assert (tmp_path / "cell-2026-12-01-2.toml").exists()

def test_summary_lists_windows_in_utc(tmp_path):
    # summary.txt contains "zero_0.5" with a window like "2026-12-01T10:..Z to ...Z"
```

- [ ] **Step 2:** Run, expect FAIL. **Step 3:** Implement. **Step 4:** PASS.
- [ ] **Step 5: Commit** "Summary and calibration file for the calibration run".

### Task 8: CLI and docs

**Files:**
- Create: `software/calibration/h2s_calibration/__main__.py`, `docs/calibration-run-data.md`
- Modify: `docs/calibration.md`, `software/README.md`, `CHANGELOG.md`
- Test: `software/tests/test_cal_cli.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `main(argv=None, hardware=None, clock=None, input_fn=input) -> int`; `hardware` is a factory returning `(h2s_mfc, air_mfc, sensor)` so tests pass fakes.
- `h2s-calibrate check cal.toml`: open both MFCs (`select_air()` on both), the bus and the sensor; print one reading of each and the fluid names; exit 0, or 1 with the error.
- `h2s-calibrate run cal.toml`: load config (exit 2 on `ConfigError`), load the cell calibration or defaults with a note, open hardware, `select_air()` on both MFCs, print the plan, expected duration and bottle gas use (sum of `h2s_lnpm × duration` over steps using `max_s` for stable steps), then the checklist (bottle on the H2S MFC, building air on the air MFC, outlet to the fume hood, students logging, Mac on automatic network time) and wait for Enter; create `output_dir/<UTC start, YYYYMMDDTHHMMSSZ>/`, copy `cal.toml` there, run, write outputs, return their exit code.

- [ ] **Step 1: Write the failing tests**

```python
def test_check_prints_readings(capsys): ...                  # fakes: exit 0, output has "Air" and "uA"
def test_run_bad_config_exits_2(tmp_path): ...
def test_run_end_to_end_with_fakes(tmp_path):
    # short plan via a temp config, fake clock, input_fn returns "" each time:
    # exit 0, run dir holds run.csv, summary.txt, summary.json, cal.toml, cell-*.toml
def test_run_prints_gas_use_and_checklist(tmp_path, capsys): ...
```

- [ ] **Step 2:** Run, expect FAIL. **Step 3:** Implement. **Step 4:** PASS, full suite green.
- [ ] **Step 5: Docs.**
  - `docs/calibration-run-data.md`: the student handout exactly as in the spec (without the `>` quote markers), title "H2S calibration run: what happens and how to log your data".
  - `docs/calibration.md`: new first section "Automated run" (equipment: two FF-A20K on 24 V and USB-C, MCP2221A breakout wired 5V, GND, SDA, SCL to CN1, PTFE tubing, open T vent to the hood; install `pip install -e "software[calibration]"`; `h2s-calibrate check`, then `run`; the plan table; what the outputs mean; link to the handout). The existing procedure becomes "Manual procedure (fallback)".
  - `software/README.md`: a short `h2s-calibrate` section.
  - `CHANGELOG.md`: an "Unreleased" entry.
- [ ] **Step 6: Commit** "h2s-calibrate command and calibration run docs".
