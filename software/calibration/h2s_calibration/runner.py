"""Runs the step plan: setpoints, a logged row every interval, and a safe exit.

Rows are taken on one fixed time grid for the whole run, so the log has no gaps.
A step change happens on a grid tick, and that tick's row already carries the
new step. Every exit path sets the H2S MFC to 0 first.
"""

from __future__ import annotations

import math
import signal
import threading
from dataclasses import dataclass, field
from typing import Callable, Protocol

from .analysis import MIN_FLOW_LNPM, concentration, is_stable, step_result
from .config import RunConfig, Step
from .mfc import MfcError
from .runlog import Row, RunLog, format_time

MFC_TRIES = 3
SENSOR_AVERAGE = 4
FIXED_STABLE_LAST_S = 60.0
SAFE_FLUSH_LNPM = 5.0
SAFE_FLUSH_S = 60.0
LEAK_CHECK_AFTER_S = 5.0
ZERO_RETRY_S = 0.2
MANUAL_PURGE = "Close the bottle valve, then purge the H2S MFC by hand."
STOP_SIGNALS = tuple(getattr(signal, n) for n in ("SIGTERM", "SIGHUP") if hasattr(signal, n))


def _raise_interrupt(signum, frame):
    raise KeyboardInterrupt


class _Signals:
    """During the run, SIGTERM and SIGHUP (closing the terminal) act like Ctrl-C, so
    they take the safe exit. During the safe exit, Ctrl-C and both are only counted."""

    def __init__(self):
        self.saved: dict = {}
        self.ignored = 0

    def _set(self, sig, handler) -> None:
        if threading.current_thread() is not threading.main_thread():
            return
        self.saved.setdefault(sig, signal.getsignal(sig))
        signal.signal(sig, handler)

    def stop_like_ctrl_c(self) -> None:
        for sig in STOP_SIGNALS:
            self._set(sig, _raise_interrupt)

    def hold(self) -> None:
        for sig in (signal.SIGINT, *STOP_SIGNALS):
            self._set(sig, self._count)

    def _count(self, signum, frame) -> None:
        self.ignored += 1

    def restore(self) -> None:
        for sig, handler in self.saved.items():
            signal.signal(sig, handler)
        self.saved.clear()


class Clock(Protocol):
    def now(self): ...
    def monotonic(self) -> float: ...
    def sleep(self, s: float) -> None: ...


class RunAborted(Exception):
    """The run cannot go on (an MFC stopped answering)."""


@dataclass
class RunOutcome:
    completed: bool
    aborted_reason: str | None
    rows: list[Row]
    step_windows: dict[str, tuple[float, float]] = field(default_factory=dict)
    stable: dict[str, bool] = field(default_factory=dict)
    settle_s: dict[str, float | None] = field(default_factory=dict)
    h2s_zero_failed: bool = False


class _Waiter:
    """Runs wait_enter(prompt) in a background thread, so rows keep coming."""

    def __init__(self, fn: Callable[[str], None], prompt: str):
        self.error: BaseException | None = None
        self.thread = threading.Thread(target=self._run, args=(fn, prompt), daemon=True)
        self.thread.start()

    def _run(self, fn, prompt):
        try:
            fn(prompt)
        except BaseException as exc:  # handed to the main thread
            self.error = exc

    def done(self) -> bool:
        self.thread.join(timeout=0.05)
        if self.error is not None:
            raise self.error
        return not self.thread.is_alive()


class Runner:
    def __init__(self, cfg: RunConfig, h2s_mfc, air_mfc, sensor, clock: Clock, log: RunLog,
                 wait_enter: Callable[[str], None], say: Callable[[str], None]):
        self.cfg, self.h2s, self.air, self.sensor = cfg, h2s_mfc, air_mfc, sensor
        self.clock, self.log, self.wait_enter, self.say = clock, log, wait_enter, say
        self.rows: list[Row] = []
        self.sp_h2s = 0.0
        self.sp_air = 0.0
        self._t0 = 0.0
        self._tick = 0
        self.bottle_off = False   # a wait step passed: the H2S MFC inlet is on air now
        self.purged = False       # an air purge through the H2S MFC completed
        self.signals = _Signals()

    # --- hardware ---------------------------------------------------------------

    def _read_mfc(self, mfc, name: str, strict: bool):
        for attempt in range(MFC_TRIES):
            try:
                return mfc.read()
            except MfcError as exc:
                if attempt == MFC_TRIES - 1:
                    if strict:
                        raise RunAborted(f"MFC {name} not answering: {exc}") from exc
                    return None

    def _set(self, h2s: float, air: float) -> None:
        for mfc, name, q in ((self.h2s, "h2s", h2s), (self.air, "air", air)):
            for attempt in range(MFC_TRIES):
                try:
                    mfc.set_flow(q)
                    break
                except MfcError as exc:
                    if attempt == MFC_TRIES - 1:
                        raise RunAborted(f"MFC {name} not answering: {exc}") from exc
        self.sp_h2s, self.sp_air = h2s, air

    # --- sampling ---------------------------------------------------------------

    def _next_tick(self) -> float:
        """Sleep until the next grid point; returns seconds since the run start.
        After a stall (slow device, sleep) the missed grid points are skipped, so
        t_s stays the real time since the start."""
        interval = self.cfg.interval_s
        now = self.clock.monotonic()
        target = self._t0 + self._tick * interval
        if now - target > interval:
            self._tick = math.ceil((now - self._t0) / interval - 1e-9)
            target = self._t0 + self._tick * interval
        self.clock.sleep(target - now)
        t = self._tick * self.cfg.interval_s
        self._tick += 1
        return t

    def _sample(self, t: float, step: str, t_step: float, stable: int, strict: bool = True,
                decide: Callable[[Row], int] | None = None) -> Row:
        """Read everything and log one row. `decide` may set the stable flag from the
        row's own reading before it is written."""
        now = self.clock.now()
        h = self._read_mfc(self.h2s, "h2s", strict)
        a = self._read_mfc(self.air, "air", strict)
        try:
            r = self.sensor.read(average=SENSOR_AVERAGE)
        except Exception:
            r = None
        if self.bottle_off:
            c, u = 0.0, None
        else:
            c, u = concentration(self.cfg.bottle_ppm, self.cfg.bottle_rel_unc, self.sp_h2s,
                                 self.sp_air, h.flow_lnpm if h else None,
                                 a.flow_lnpm if a else None)
        row = Row(time_utc=format_time(now), t_s=t, step=step, t_step_s=t_step, stable=stable,
                  conc_ppm=c, conc_unc_ppm=u)
        for prefix, m in (("h2s", h), ("air", a)):
            if m is not None:
                setattr(row, f"{prefix}_setpoint_lnpm", m.setpoint_lnpm)
                setattr(row, f"{prefix}_flow_lnpm", m.flow_lnpm)
                setattr(row, f"{prefix}_p_in_bara", m.p_in_bara)
                setattr(row, f"{prefix}_p_out_bara", m.p_out_bara)
                setattr(row, f"{prefix}_temp_c", m.temp_c)
        if r is not None:
            row.ppm, row.i_we_ua, row.vout_v = r.ppm, r.i_we_uA, r.vout_v
            row.temp_c, row.r_ntc_ohm, row.saturated = r.temp_c, r.r_ntc_ohm, r.saturated
        if decide is not None:
            row.stable = decide(row)
        self.log.write(row)
        self.rows.append(row)
        return row

    # --- the plan ----------------------------------------------------------------

    def _run_step(self, step: Step, i_zero: float | None, out: RunOutcome) -> None:
        self._set(step.h2s_lnpm, step.air_lnpm)
        waiter = None
        if step.mode == "wait_enter":
            self.say(step.prompt)
            waiter = _Waiter(self.wait_enter, step.prompt)
        ts: list[float] = []
        ys: list[float | None] = []
        settle: float | None = None   # first time the reading was stable (diagnostic)
        done = False                  # stable at or after min_s: the step ends
        start: float | None = None

        def decide(row: Row) -> int:
            """Stable flag of a span row, from the readings up to and including it.
            Only counts from min_s on, as the step may only end from then."""
            nonlocal settle, done
            ts.append(row.t_step_s)
            ys.append(row.i_we_ua)
            ok = is_stable(ts, ys, i_zero)
            if ok and settle is None:
                settle = row.t_step_s
            done = ok and row.t_step_s >= step.min_s
            return int(done)

        while True:
            t = self._next_tick()
            if start is None:
                start = t
            t_step = t - start
            if step.mode == "fixed":
                if t_step >= step.min_s:
                    break
                self._sample(t, step.name, t_step, int(t_step >= step.min_s - FIXED_STABLE_LAST_S))
            elif step.mode == "stable":
                if done or t_step >= step.max_s:
                    break
                self._sample(t, step.name, t_step, 0, decide=decide)
            else:
                if t_step > 0 and waiter.done():   # at least one row per step
                    break
                self._sample(t, step.name, t_step, 0)
        self._tick -= 1   # the tick that ended the step is the next step's first
        mine = [r for r in self.rows if r.step == step.name]
        if mine:
            out.step_windows[step.name] = (mine[0].t_s, mine[-1].t_s)
        out.stable[step.name] = step.mode != "wait_enter" and bool(mine) and bool(mine[-1].stable)
        out.settle_s[step.name] = settle

    def run(self, keep_signals_held: bool = False) -> RunOutcome:
        """Run the plan. With keep_signals_held, Ctrl-C stays ignored after the return
        until release_signals() (the caller still has files to write)."""
        out = RunOutcome(completed=False, aborted_reason=None, rows=self.rows)
        self._t0 = self.clock.monotonic()
        self.signals.stop_like_ctrl_c()
        try:
            try:
                self._run_steps(out)
                out.completed = True
            except KeyboardInterrupt:
                out.aborted_reason = "interrupted"
            except RunAborted as exc:
                out.aborted_reason = str(exc)
            except Exception as exc:
                out.aborted_reason = f"error: {exc}"
        except KeyboardInterrupt:   # pressed again inside one of the handlers above
            out.aborted_reason = out.aborted_reason or "interrupted"
        finally:
            self.signals.hold()
            out.h2s_zero_failed = self._safe_exit()
            if not out.completed:
                self.say(f"Run stopped: {out.aborted_reason}.")
            if not self.purged:
                self.say(MANUAL_PURGE)
            if not keep_signals_held:
                self.signals.restore()
        return out

    def release_signals(self) -> None:
        self.signals.restore()

    def _run_steps(self, out: RunOutcome) -> None:
        i_zero: float | None = None
        for step in self.cfg.steps:
            self._run_step(step, i_zero, out)
            if step.mode == "wait_enter":
                self.bottle_off = True
            elif self.bottle_off and step.h2s_lnpm > 0 and step.air_lnpm == 0:
                self.purged = True
            if step.name.startswith("zero"):
                res = step_result(self.rows, step.name)
                if res is not None and res.mean_i_ua is not None:
                    i_zero = res.mean_i_ua

    # --- safe exit ------------------------------------------------------------------

    def _zero_h2s(self) -> bool:
        """H2S setpoint 0, retried; a Ctrl-C here does not stop it."""
        for attempt in range(MFC_TRIES + 2):
            if attempt:
                self.clock.sleep(ZERO_RETRY_S)
            try:
                self.h2s.set_flow(0.0)
                self.sp_h2s = 0.0
                return True
            except BaseException:
                continue
        return False

    def _leak_check(self, flow: float | None, zero_ok: bool) -> None:
        if not zero_ok:
            self.say("!!! COULD NOT SET THE H2S MFC TO 0. CLOSE THE BOTTLE VALVE NOW. !!!")
        elif flow is not None and flow > MIN_FLOW_LNPM:
            self.say(f"The H2S MFC still reads {flow:.3f} ln/min at setpoint 0: "
                     "close the bottle valve.")

    def _safe_exit(self) -> bool:
        """H2S to 0 first; unless the H2S MFC was purged, flush the cap with air."""
        zero_ok = self._zero_h2s()
        checked = False
        if not self.purged:
            try:
                for attempt in range(MFC_TRIES):
                    try:
                        self.air.set_flow(SAFE_FLUSH_LNPM)
                        break
                    except MfcError:
                        if attempt == MFC_TRIES - 1:
                            raise
                self.sp_air = SAFE_FLUSH_LNPM
                start = None
                while True:
                    t = self._next_tick()
                    start = t if start is None else start
                    if t - start >= SAFE_FLUSH_S:
                        break
                    row = self._sample(t, "safe_exit", t - start, 0, strict=False)
                    if not checked and t - start >= LEAK_CHECK_AFTER_S:
                        self._leak_check(row.h2s_flow_lnpm, zero_ok)
                        checked = True
            except BaseException:
                pass   # no flush possible, or interrupted again: go on to air 0
        if not checked:
            self.clock.sleep(LEAK_CHECK_AFTER_S)
            flow = None
            try:
                flow = self.h2s.read().flow_lnpm
            except BaseException:
                pass
            self._leak_check(flow, zero_ok)
        for _ in range(MFC_TRIES):
            try:
                self.air.set_flow(0.0)
                self.sp_air = 0.0
                break
            except BaseException:
                continue
        return not zero_ok
