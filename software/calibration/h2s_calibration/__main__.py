"""Command line: h2s-calibrate check CONFIG | h2s-calibrate run CONFIG"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from h2s_reader.__main__ import format_reading
from h2s_reader.calibration import Calibration, CalibrationError

from .config import ConfigError, RunConfig, load_config
from .output import write_outputs
from .runlog import RunLog
from .runner import Runner

CHECKLIST = [
    "the H2S bottle is connected to the H2S MFC and its valve is open",
    "building compressed air is connected to the air MFC",
    "the outlet (open T after the cells) is vented to the fume hood",
    "the students' loggers are running",
    "this Mac uses automatic (network) time",
]


PURGE_WORD = "purge"


def flush_typeahead() -> None:
    """Drop keys typed earlier, so a stray Enter cannot answer the next prompt."""
    try:
        if sys.stdin.isatty():
            import termios
            termios.tcflush(sys.stdin, termios.TCIFLUSH)
    except Exception:
        pass


def ask(input_fn, prompt: str) -> str:
    flush_typeahead()
    return input_fn(prompt)


def ask_word(input_fn, prompt: str, word: str = PURGE_WORD) -> None:
    """Wait until the operator types the word (the step's prompt was already shown)."""
    while ask(input_fn, f'Type "{word}" and press Enter: ').strip().lower() != word:
        pass


def keep_awake():
    """Stop macOS from sleeping while this process runs (the MFCs keep their
    setpoints while the Mac sleeps)."""
    if shutil.which("caffeinate") is None:
        return None
    try:
        return subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
    except OSError:
        return None


def zero_both(h2s, air) -> None:
    h2s.set_flow(0.0)
    air.set_flow(0.0)


class SystemClock:
    def now(self):
        return datetime.now(timezone.utc)

    def monotonic(self) -> float:
        return time.monotonic()

    def sleep(self, s: float) -> None:
        if s > 0:
            time.sleep(s)


def open_hardware(cfg: RunConfig, cal: Calibration):
    from h2s_reader.h2s_sensor import H2SSensor

    from .i2c_bus import Mcp2221Bus
    from .mfc import FlexiFlow
    h2s = FlexiFlow(cfg.h2s_port, cfg.h2s_address)
    air = FlexiFlow(cfg.air_port, cfg.air_address)
    sensor = H2SSensor(Mcp2221Bus.open(), cal)
    sensor.configure()
    return h2s, air, sensor


def step_duration(step) -> float:
    return step.max_s if step.mode == "stable" else step.min_s


def bottle_gas_l(cfg: RunConfig) -> float:
    """Bottle gas up to the first wait step (after it the H2S MFC runs on air)."""
    total = 0.0
    for step in cfg.steps:
        if step.mode == "wait_enter":
            break
        total += step.h2s_lnpm * step_duration(step) / 60.0
    return total


def print_plan(cfg: RunConfig) -> None:
    print(f"Bottle: {cfg.bottle_ppm:g} ppm H2S in {cfg.balance_gas}")
    print(f"{'step':<12} {'H2S':>6} {'air':>6}  duration")
    for s in cfg.steps:
        dur = ("until Enter" if s.mode == "wait_enter" else
               f"{s.min_s / 60:g} to {s.max_s / 60:g} min, until stable" if s.mode == "stable"
               else f"{s.min_s / 60:g} min")
        print(f"{s.name:<12} {s.h2s_lnpm:>6g} {s.air_lnpm:>6g}  {dur}")
    total = sum(step_duration(s) for s in cfg.steps)
    print(f"At most {total / 60:.0f} min plus the wait steps; "
          f"bottle gas at most {bottle_gas_l(cfg):.1f} L.")


def _load(path: Path) -> tuple[RunConfig, Calibration]:
    cfg = load_config(path)
    if cfg.cell_calibration is None:
        print("Note: no cell_calibration in the config, the ppm column uses datasheet values.")
        return cfg, Calibration()
    return cfg, Calibration.from_toml(cfg.cell_calibration)


def cmd_check(cfg, cal, hardware) -> int:
    h2s, air, sensor = hardware(cfg, cal)
    zero_both(h2s, air)
    for name, mfc in (("H2S MFC", h2s), ("air MFC", air)):
        mfc.select_air()
        r = mfc.read()
        print(f"{name}: fluid {mfc.fluid_name()}, setpoint {r.setpoint_lnpm:g} ln/min, "
              f"flow {r.flow_lnpm:.4f} ln/min, p_in {r.p_in_bara:.3f} bar a, "
              f"p_out {r.p_out_bara:.3f} bar a, {r.temp_c:.1f} C")
    print("H2S board:", format_reading(sensor.read(average=4)))
    return 0


def cmd_run(cfg_path: Path, cfg, cal, hardware, clock, input_fn) -> int:
    h2s, air, sensor = hardware(cfg, cal)
    runner = None
    try:
        zero_both(h2s, air)
        h2s.select_air()
        air.select_air()
        print_plan(cfg)
        print("\nBefore starting, check that:")
        for item in CHECKLIST:
            print(f"  - {item}")
        try:
            ask(input_fn, "Press Enter to start (Ctrl-C to cancel): ")
        except (KeyboardInterrupt, EOFError):
            print("\nCancelled, nothing was started.")
            return 1
        start = clock.now()
        run_dir = cfg.output_dir / start.strftime("%Y%m%dT%H%M%SZ")
        run_dir.mkdir(parents=True, exist_ok=False)
        shutil.copy(cfg_path, run_dir / "cal.toml")
        log = RunLog(run_dir / "run.csv")
        print(f"Logging to {run_dir / 'run.csv'}")
        keep_awake()
        runner = Runner(cfg, h2s, air, sensor, clock, log,
                        wait_enter=lambda prompt: ask_word(input_fn, prompt), say=print)
        try:
            outcome = runner.run(keep_signals_held=True)
        finally:
            log.close()
        code = write_outputs(run_dir, cfg, outcome, cal)
        print((run_dir / "summary.txt").read_text(encoding="utf-8"))
        print(f"Files in {run_dir}")
        return code
    finally:
        if runner is None:   # the runner's safe exit did not run: make sure no H2S flows
            for _ in range(3):
                try:
                    h2s.set_flow(0.0)
                    break
                except BaseException:
                    continue
        else:
            runner.release_signals()
        for mfc in (h2s, air):
            try:
                mfc.close()
            except Exception:
                pass


def main(argv=None, hardware=None, clock=None, input_fn=input) -> int:
    p = argparse.ArgumentParser(prog="h2s-calibrate",
                                description="Calibration run with two Bronkhorst MFCs and the H2S board.")
    p.add_argument("command", choices=["check", "run"],
                   help="check: one reading of each device; run: the whole calibration")
    p.add_argument("config", type=Path, help="run config (TOML), see calibration/cal.example.toml")
    args = p.parse_args(argv)
    try:
        cfg, cal = _load(args.config)
    except (ConfigError, CalibrationError) as exc:
        print(f"Config error: {exc}", file=sys.stderr)
        return 2
    hardware = hardware or open_hardware
    clock = clock or SystemClock()
    try:
        if args.command == "check":
            return cmd_check(cfg, cal, hardware)
        return cmd_run(args.config, cfg, cal, hardware, clock, input_fn)
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 1
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
