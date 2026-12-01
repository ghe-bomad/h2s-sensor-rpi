import tomllib
from pathlib import Path

from cal_fakes import FakeClock, FakeMfc, FakeSensor
from h2s_calibration.__main__ import main

EXAMPLE = Path(__file__).resolve().parents[1] / "calibration" / "cal.example.toml"

SHORT_PLAN = """
[bottle]
ppm = 500.0
rel_uncertainty = 0.02
[mfc.h2s]
port = "p1"
[mfc.air]
port = "p2"
output_dir = "runs"
[[step]]
name = "zero_5"
h2s_lnpm = 0.0
air_lnpm = 5.0
mode = "fixed"
min_s = 10
[[step]]
name = "zero_0.5"
h2s_lnpm = 0.0
air_lnpm = 0.5
mode = "fixed"
min_s = 10
[[step]]
name = "span_200"
h2s_lnpm = 2.0
air_lnpm = 3.0
mode = "fixed"
min_s = 10
[[step]]
name = "span_500"
h2s_lnpm = 0.5
air_lnpm = 0.0
mode = "fixed"
min_s = 10
[[step]]
name = "zero_end"
h2s_lnpm = 0.0
air_lnpm = 5.0
mode = "fixed"
min_s = 10
[[step]]
name = "purge_wait"
h2s_lnpm = 0.0
air_lnpm = 0.5
mode = "wait_enter"
prompt = "swap the inlet"
[[step]]
name = "purge"
h2s_lnpm = 2.0
air_lnpm = 0.0
mode = "fixed"
min_s = 10
"""


def fake_hardware(clock, h2s=None, air=None):
    h2s, air = h2s or FakeMfc("h2s", clock), air or FakeMfc("air", clock)

    def current(t):
        h, a = h2s.setpoint, air.setpoint
        conc = 500.0 * h / (h + a) if h else 0.0
        return 0.06 + 0.099 * conc

    sensor = FakeSensor(clock, current)
    return lambda cfg, cal: (h2s, air, sensor)


def write_cfg(tmp_path, text=SHORT_PLAN):
    p = tmp_path / "cal.toml"
    p.write_text(text)
    return p


def test_check_prints_readings(tmp_path, capsys):
    clock = FakeClock()
    code = main(["check", str(write_cfg(tmp_path))], hardware=fake_hardware(clock), clock=clock)
    out = capsys.readouterr().out
    assert code == 0 and "Air" in out and "uA" in out


def test_check_reports_hardware_errors(tmp_path, capsys):
    def broken(cfg, cal):
        raise OSError("no MCP2221A found")
    assert main(["check", str(write_cfg(tmp_path))], hardware=broken, clock=FakeClock()) == 1
    assert "no MCP2221A found" in capsys.readouterr().err


def test_run_bad_config_exits_2(tmp_path, capsys):
    p = tmp_path / "cal.toml"
    p.write_text(EXAMPLE.read_text())          # no bottle.ppm
    assert main(["run", str(p)], hardware=fake_hardware(FakeClock()), clock=FakeClock()) == 2
    assert "bottle.ppm" in capsys.readouterr().err


def test_run_end_to_end_with_fakes(tmp_path, capsys):
    clock = FakeClock()
    code = main(["run", str(write_cfg(tmp_path))], hardware=fake_hardware(clock), clock=clock,
                input_fn=lambda prompt="": "purge")
    runs = list((tmp_path / "runs").iterdir())
    assert code == 0, capsys.readouterr()
    assert len(runs) == 1 and runs[0].name == "20261201T100000Z"
    names = sorted(p.name for p in runs[0].iterdir())
    assert names == ["cal.toml", "cell-2026-12-01.toml", "run.csv", "summary.json", "summary.txt"]
    cell = tomllib.loads((runs[0] / "cell-2026-12-01.toml").read_text())
    assert abs(cell["sensitivity_ua_per_ppm"] - 0.099) < 1e-6


def test_run_prints_gas_use_and_checklist(tmp_path, capsys):
    clock = FakeClock()
    main(["run", str(write_cfg(tmp_path))], hardware=fake_hardware(clock), clock=clock,
         input_fn=lambda prompt="": "purge")
    out = capsys.readouterr().out
    assert "bottle gas" in out.lower() and "fume hood" in out
    # bottle gas: span_200 2 ln/min and span_500 0.5 ln/min for 10 s each, purge excluded
    assert "0.4 L" in out


def test_ctrl_c_at_the_start_prompt_runs_nothing(tmp_path):
    clock = FakeClock()
    hw = fake_hardware(clock)

    def interrupt(prompt=""):
        raise KeyboardInterrupt
    assert main(["run", str(write_cfg(tmp_path))], hardware=hw, clock=clock, input_fn=interrupt) == 1
    h2s, air, _ = hw(None, None)
    assert set(h2s.setpoints) == {0.0} and set(air.setpoints) == {0.0}   # only zeros written
    assert not (tmp_path / "runs").exists()


def test_check_zeroes_both_mfcs(tmp_path):
    clock = FakeClock()
    h2s, air = FakeMfc("h2s", clock), FakeMfc("air", clock)
    h2s.setpoint = 2.0                       # left flowing by an earlier, killed run
    main(["check", str(write_cfg(tmp_path))], hardware=fake_hardware(clock, h2s, air), clock=clock)
    assert h2s.setpoints == [0.0] and air.setpoints == [0.0]


def test_purge_wait_needs_the_word(tmp_path):
    clock = FakeClock()
    answers = iter(["", "", "yes", "purge"])
    asked = []

    def input_fn(prompt=""):
        asked.append(prompt)
        return next(answers)
    code = main(["run", str(write_cfg(tmp_path))], hardware=fake_hardware(clock), clock=clock,
                input_fn=input_fn)
    assert code == 0 and len(asked) == 4 and '"purge"' in asked[1]


def test_error_before_the_run_zeroes_the_h2s_mfc(tmp_path):
    clock = FakeClock()
    h2s = FakeMfc("h2s", clock)
    cfg = write_cfg(tmp_path)
    (tmp_path / "runs").write_text("not a folder")      # mkdir of the run folder fails
    code = main(["run", str(cfg)], hardware=fake_hardware(clock, h2s), clock=clock,
                input_fn=lambda prompt="": "purge")
    assert code == 1 and h2s.setpoints[-1] == 0.0


def test_keep_awake_uses_caffeinate(monkeypatch):
    from h2s_calibration import __main__ as cli
    started = []
    monkeypatch.setattr(cli.shutil, "which", lambda name: "/usr/bin/caffeinate")
    monkeypatch.setattr(cli.subprocess, "Popen", lambda args, **kw: started.append(args) or "proc")
    assert cli.keep_awake() == "proc"
    assert started[0][:3] == ["caffeinate", "-i", "-w"]
    monkeypatch.setattr(cli.shutil, "which", lambda name: None)
    assert cli.keep_awake() is None


def test_flush_typeahead_is_safe_without_a_terminal():
    from h2s_calibration.__main__ import flush_typeahead
    flush_typeahead()
