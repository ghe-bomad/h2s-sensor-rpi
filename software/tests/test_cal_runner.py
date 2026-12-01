from pathlib import Path

import pytest

from cal_fakes import FakeClock, FakeMfc, FakeSensor
from h2s_calibration.config import RunConfig, Step
from h2s_calibration.runlog import RunLog
from h2s_calibration.runner import Runner

SHORT = (Step("zero_5", 0.0, 5.0, "fixed", 10, 10),
         Step("span", 2.0, 3.0, "stable", 10, 30),
         Step("purge_wait", 0.0, 0.5, "wait_enter", 0, 0, "swap the inlet"),
         Step("purge", 2.0, 0.0, "fixed", 10, 10))


def cfg(steps=SHORT):
    return RunConfig(500.0, 0.01, "synthetic air", "p1", 3, "p2", 3, None, Path("runs"), 2.0, steps)


def rig(tmp_path, steps=SHORT, clock=None, sensor=None, h2s=None, air=None, wait_enter=None):
    clock = clock or FakeClock()
    h2s = h2s or FakeMfc("h2s", clock)
    air = air or FakeMfc("air", clock)
    sensor = sensor or FakeSensor(clock)
    said = []
    runner = Runner(cfg(steps), h2s, air, sensor, clock, RunLog(tmp_path / "run.csv"),
                    wait_enter or (lambda prompt: None), said.append)
    return runner, h2s, air, said, clock


def test_full_run_sequence_and_setpoints(tmp_path):
    runner, h2s, air, said, _ = rig(tmp_path)
    out = runner.run()
    assert out.completed and out.aborted_reason is None
    assert h2s.setpoints[:3] == [0.0, 2.0, 0.0] and h2s.setpoints[-1] == 0.0
    assert air.setpoints[-1] == 0.0
    steps = [r.step for r in out.rows]
    assert steps[0] == "zero_5" and steps[-1] == "purge"
    assert [s for i, s in enumerate(steps) if i == 0 or steps[i - 1] != s] == \
        ["zero_5", "span", "purge_wait", "purge"]
    assert not any("purge the H2S MFC by hand" in s for s in said)


def test_rows_every_interval_and_step_change_row(tmp_path):
    runner, *_ = rig(tmp_path)
    out = runner.run()
    assert [r.t_s for r in out.rows] == [2.0 * k for k in range(len(out.rows))]
    first_span = next(r for r in out.rows if r.step == "span")
    assert first_span.h2s_setpoint_lnpm == 2.0 and first_span.t_step_s == 0.0
    assert first_span.t_s == 10.0
    assert first_span.conc_ppm == pytest.approx(200.0)
    assert (tmp_path / "run.csv").read_text().count("\n") == len(out.rows) + 1


def test_stable_step_ends_at_min_s_and_marks_stable(tmp_path):
    steps = (Step("zero_5", 0.0, 5.0, "fixed", 10, 10), Step("span", 2.0, 3.0, "stable", 120, 300))
    runner, *_ = rig(tmp_path, steps)
    out = runner.run()
    span = [r for r in out.rows if r.step == "span"]
    assert span[-1].t_step_s == 118.0
    assert out.stable["span"] and span[0].stable == 0 and span[-1].stable == 1
    assert out.settle_s["span"] == 108.0


def test_unstable_step_runs_to_max_and_reports_not_stable(tmp_path):
    steps = (Step("zero_5", 0.0, 5.0, "fixed", 10, 10), Step("span", 2.0, 3.0, "stable", 120, 300))
    clock = FakeClock()
    runner, *_ = rig(tmp_path, steps, clock, sensor=FakeSensor(clock, lambda t: 1.0 + 0.01 * t))
    out = runner.run()
    span = [r for r in out.rows if r.step == "span"]
    assert span[-1].t_step_s == 298.0
    assert not out.stable["span"] and out.completed


def test_fixed_steps_are_stable_in_their_last_60_s(tmp_path):
    steps = (Step("zero_5", 0.0, 5.0, "fixed", 120, 120),)
    runner, *_ = rig(tmp_path, steps)
    out = runner.run()
    assert [r.stable for r in out.rows] == [0] * 30 + [1] * 30
    assert out.stable["zero_5"] and out.settle_s["zero_5"] is None


def test_sensor_failure_leaves_empty_cells_and_continues(tmp_path):
    clock = FakeClock()
    runner, *_ = rig(tmp_path, clock=clock, sensor=FakeSensor(clock, fail_at={1, 2, 3}))
    out = runner.run()
    assert out.completed
    assert [r.i_we_ua for r in out.rows[:5]] == [5.0, None, None, None, 5.0]
    assert out.rows[1].h2s_flow_lnpm == 0.0          # MFC values still logged


def test_mfc_failure_aborts_and_zeroes_h2s(tmp_path):
    clock = FakeClock()
    h2s = FakeMfc("h2s", clock)
    air = FakeMfc("air", clock, fail_read_from=12.0)
    runner, _, _, said, _ = rig(tmp_path, clock=clock, h2s=h2s, air=air)
    out = runner.run()
    assert not out.completed and "air" in out.aborted_reason
    assert h2s.setpoint == 0.0 and h2s.setpoints[-1] == 0.0
    assert air.reads >= 3
    assert any("purge the H2S MFC by hand" in s for s in said)


def test_ctrl_c_in_wait_enter_and_second_ctrl_c_in_safe_exit(tmp_path):
    clock = FakeClock()
    h2s = FakeMfc("h2s", clock, interrupt_zero=0)

    def wait_enter(prompt):
        h2s.interrupt_zero = 1           # the next set_flow(0) is interrupted once
        raise KeyboardInterrupt

    runner, _, air, said, _ = rig(tmp_path, clock=clock, h2s=h2s, air=FakeMfc("air", clock), wait_enter=wait_enter)
    out = runner.run()
    assert not out.completed and out.aborted_reason == "interrupted"
    assert h2s.setpoint == 0.0 and not out.h2s_zero_failed
    assert air.setpoints[-1] == 0.0
    assert any("purge the H2S MFC by hand" in s for s in said)
    assert any(r.step == "safe_exit" for r in out.rows)


def test_h2s_zero_failure_is_reported(tmp_path):
    clock = FakeClock()
    h2s = FakeMfc("h2s", clock, fail_read_from=12.0)      # set_flow fails from 12 s on too
    runner, _, _, said, _ = rig(tmp_path, clock=clock, h2s=h2s, air=FakeMfc("air", clock))
    out = runner.run()
    assert out.h2s_zero_failed
    assert any("CLOSE THE BOTTLE VALVE" in s for s in said)


def test_h2s_leak_warning(tmp_path):
    clock = FakeClock()
    runner, _, _, said, _ = rig(tmp_path, clock=clock, h2s=FakeMfc("h2s", clock, leak=0.1), air=FakeMfc("air", clock))
    out = runner.run()
    assert out.completed
    assert any("close the bottle valve" in s.lower() for s in said)


def test_concentration_column_follows_setpoint_rules(tmp_path):
    clock = FakeClock()
    steps = (Step("span_500", 0.5, 0.0, "fixed", 10, 10),)
    runner, *_ = rig(tmp_path, steps, clock, h2s=FakeMfc("h2s", clock), air=FakeMfc("air", clock, leak=0.012))
    out = runner.run()
    assert all(r.conc_ppm == 500.0 and r.conc_unc_ppm == pytest.approx(5.0) for r in out.rows)
