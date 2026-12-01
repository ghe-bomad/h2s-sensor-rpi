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
    assert span[-1].t_step_s == 120.0          # the first row at min_s is stable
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
    assert [r.stable for r in out.rows if r.step == "zero_5"] == [0] * 30 + [1] * 30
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
    span = [r for r in out.rows if r.step == "span_500"]
    assert all(r.conc_ppm == 500.0 and r.conc_unc_ppm == pytest.approx(5.0) for r in span)


# --- final review fixes -------------------------------------------------------

import os
import signal

FULL = (Step("zero_0.5", 0.0, 0.5, "fixed", 10, 10),
        Step("span_500", 0.5, 0.0, "fixed", 10, 10),
        Step("purge_wait", 0.0, 0.5, "wait_enter", 0, 0, "swap"),
        Step("purge", 2.0, 0.0, "fixed", 10, 10))


def test_sigterm_takes_the_safe_exit(tmp_path):
    clock = FakeClock()
    h2s = FakeMfc("h2s", clock)

    def current(t):
        if t >= 14 and not getattr(current, "sent", False):
            current.sent = True
            os.kill(os.getpid(), signal.SIGTERM)
        return 5.0
    runner, _, air, said, _ = rig(tmp_path, FULL, clock, sensor=FakeSensor(clock, current), h2s=h2s)
    before = signal.getsignal(signal.SIGTERM)
    out = runner.run()
    assert not out.completed and h2s.setpoint == 0.0 and air.setpoints[-1] == 0.0
    assert signal.getsignal(signal.SIGTERM) is before       # handlers restored


def test_ctrl_c_during_safe_exit_is_ignored(tmp_path):
    clock = FakeClock()
    sent = []

    def on_set(q):
        if q == 0 and not sent:
            sent.append(1)
            os.kill(os.getpid(), signal.SIGINT)   # a second Ctrl-C while zeroing
    h2s = FakeMfc("h2s", clock, on_set=on_set)

    def wait_enter(prompt):
        raise KeyboardInterrupt
    runner, *_ = rig(tmp_path, FULL, clock, h2s=h2s, wait_enter=wait_enter)
    out = runner.run()
    assert h2s.setpoint == 0.0 and not out.h2s_zero_failed
    assert any(r.step == "safe_exit" for r in out.rows)


def test_plan_without_purge_flushes_and_asks_for_manual_purge(tmp_path):
    clock = FakeClock()
    runner, h2s, air, said, _ = rig(tmp_path, FULL[:2], clock)
    out = runner.run()
    assert out.completed
    assert any(r.step == "safe_exit" for r in out.rows)
    assert any("purge the H2S MFC by hand" in s for s in said)


def test_full_plan_with_purge_needs_no_manual_purge(tmp_path):
    runner, h2s, air, said, _ = rig(tmp_path, FULL)
    out = runner.run()
    assert out.completed and not any("by hand" in s for s in said)
    assert not any(r.step == "safe_exit" for r in out.rows)


def test_concentration_is_zero_after_the_bottle_is_disconnected(tmp_path):
    runner, *_ = rig(tmp_path, FULL)
    out = runner.run()
    purge = [r for r in out.rows if r.step == "purge"]
    assert purge and all(r.conc_ppm == 0.0 and r.conc_unc_ppm is None for r in purge)
    assert all(r.conc_ppm == 500.0 for r in out.rows if r.step == "span_500")


def test_flush_setpoint_is_retried(tmp_path):
    clock = FakeClock()
    air = FakeMfc("air", clock)

    def wait_enter(prompt):
        air.fail_next_sets = 1           # the flush set_flow(5) times out once
        raise KeyboardInterrupt
    runner, *_ = rig(tmp_path, FULL, clock, air=air, wait_enter=wait_enter)
    out = runner.run()
    assert any(r.step == "safe_exit" for r in out.rows)


# --- deferred minors ------------------------------------------------------------

def test_step_stable_on_its_last_row_is_reported_stable(tmp_path):
    steps = (Step("zero_5", 0.0, 5.0, "fixed", 10, 10), Step("span", 2.0, 3.0, "stable", 108, 110))
    runner, *_ = rig(tmp_path, steps)
    out = runner.run()
    span = [r for r in out.rows if r.step == "span"]
    assert span[-1].t_step_s == 108.0 and span[-1].stable == 1
    assert out.stable["span"]


def test_stable_flag_only_from_min_s(tmp_path):
    steps = (Step("zero_5", 0.0, 5.0, "fixed", 10, 10), Step("span", 2.0, 3.0, "stable", 200, 300))
    runner, *_ = rig(tmp_path, steps)
    out = runner.run()
    span = [r for r in out.rows if r.step == "span"]
    assert all(r.stable == 0 for r in span if r.t_step_s < 200)
    assert span[-1].t_step_s == 200.0 and span[-1].stable == 1
    assert out.settle_s["span"] == 108.0          # first time the reading was stable


def test_sampling_catches_up_with_real_time_after_a_stall(tmp_path):
    clock = FakeClock()

    def current(t):
        if t == 10.0:
            clock.sleep(7.0)                     # a read that hangs for 7 s
        return 5.0
    steps = (Step("zero_5", 0.0, 5.0, "fixed", 30, 30),)
    runner, *_ = rig(tmp_path, steps, clock, sensor=FakeSensor(clock, current))
    out = runner.run()
    ts = [r.t_s for r in out.rows if r.step == "zero_5"]
    assert ts[:7] == [0.0, 2.0, 4.0, 6.0, 8.0, 10.0, 18.0]
    for r in out.rows[:10]:
        real = (int(r.time_utc[14:16]) * 60 + float(r.time_utc[17:23]))
        assert abs(real - r.t_s) < 0.001
