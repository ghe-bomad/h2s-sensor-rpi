import json
from pathlib import Path

import pytest

from h2s_calibration.config import RunConfig
from h2s_calibration.output import write_outputs
from h2s_calibration.runlog import Row
from h2s_calibration.runner import RunOutcome
from h2s_reader.calibration import Calibration

CFG = RunConfig(500.0, 0.02, "synthetic air", "p1", 3, "p2", 3, None, Path("runs"), 2.0, ())
LEVELS = [("zero_5", 0.10, 0.0), ("zero_0.5", 0.06, 0.0), ("span_200", 19.9, 200.0),
          ("span_500", 49.6, 500.0), ("zero_end", 0.08, 0.0)]


def rows_for(levels):
    rows, t = [], 0.0
    for name, i, conc in levels:
        for k in range(60):
            rows.append(Row(time_utc=f"2026-12-01T10:{int(t // 60):02d}:{int(t % 60):02d}.000Z",
                            t_s=t, step=name, t_step_s=2.0 * k, stable=int(k >= 30),
                            conc_ppm=conc, conc_unc_ppm=conc * 0.02 or None,
                            i_we_ua=i, temp_c=23.0))
            t += 2.0
    return rows


def good_outcome():
    return RunOutcome(True, None, rows_for(LEVELS),
                      stable={n: True for n, _, _ in LEVELS})


def test_good_run_writes_cell_file_that_loads(tmp_path):
    code = write_outputs(tmp_path, CFG, good_outcome(), Calibration(polarity=-1, int_z=0.67))
    assert code == 0
    cal = Calibration.from_toml(tmp_path / "cell-2026-12-01.toml")
    assert cal.polarity == -1 and cal.int_z == pytest.approx(0.67)
    assert cal.i0_ua == pytest.approx(0.06)
    assert cal.sensitivity_ua_per_ppm == pytest.approx((49.6 - 0.06) / 500)
    assert cal.cal_temp_c == pytest.approx(23.0)
    data = json.loads((tmp_path / "summary.json").read_text())
    assert data["completed"] and data["result"]["check_passed"]
    assert [s["name"] for s in data["steps"]] == [n for n, _, _ in LEVELS]


def test_unstable_span_writes_warning_and_exit_1(tmp_path):
    out = good_outcome()
    out.stable["span_200"] = False
    code = write_outputs(tmp_path, CFG, out, Calibration())
    text = (tmp_path / "cell-2026-12-01.toml").read_text()
    assert code == 1 and text.startswith("# WARNING:") and "span_200" in text
    Calibration.from_toml(tmp_path / "cell-2026-12-01.toml")


def test_failed_check_writes_warning(tmp_path):
    levels = [l if l[0] != "span_200" else ("span_200", 17.0, 200.0) for l in LEVELS]
    out = RunOutcome(True, None, rows_for(levels), stable={n: True for n, _, _ in LEVELS})
    assert write_outputs(tmp_path, CFG, out, Calibration()) == 1
    assert "5 %" in (tmp_path / "cell-2026-12-01.toml").read_text().splitlines()[0]


def test_aborted_run_writes_only_summaries(tmp_path):
    out = RunOutcome(False, "interrupted", rows_for(LEVELS[:2]))
    assert write_outputs(tmp_path, CFG, out, Calibration()) == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == ["summary.json", "summary.txt"]
    assert "interrupted" in (tmp_path / "summary.txt").read_text()


def test_completed_without_span_500_writes_no_cell_file(tmp_path):
    out = RunOutcome(True, None, rows_for(LEVELS[:3]))
    assert write_outputs(tmp_path, CFG, out, Calibration()) == 1
    assert not list(tmp_path.glob("cell-*.toml"))


def test_never_overwrites(tmp_path):
    (tmp_path / "cell-2026-12-01.toml").write_text("old")
    write_outputs(tmp_path, CFG, good_outcome(), Calibration())
    assert (tmp_path / "cell-2026-12-01.toml").read_text() == "old"
    assert (tmp_path / "cell-2026-12-01-2.toml").exists()


def test_summary_lists_windows_in_utc(tmp_path):
    write_outputs(tmp_path, CFG, good_outcome(), Calibration())
    text = (tmp_path / "summary.txt").read_text()
    line = next(l for l in text.splitlines() if l.startswith("zero_0.5"))
    assert "2026-12-01T10:03:" in line and "Z" in line
    assert "check" in text.lower()


def test_dead_cell_writes_summaries_but_no_cell_file(tmp_path):
    levels = [(n, 0.06, c) for n, _, c in LEVELS]
    out = RunOutcome(True, None, rows_for(levels), stable={n: True for n, _, _ in LEVELS})
    assert write_outputs(tmp_path, CFG, out, Calibration()) == 1
    assert not list(tmp_path.glob("cell-*.toml"))
    assert "polarity" in (tmp_path / "summary.txt").read_text()


def test_fixed_steps_show_no_settle_time(tmp_path):
    out = good_outcome()
    out.settle_s = {"span_200": 120.0, "span_500": 150.0}
    write_outputs(tmp_path, CFG, out, Calibration())
    lines = {l.split()[0]: l for l in (tmp_path / "summary.txt").read_text().splitlines() if l[:4] in ("zero", "span")}
    assert lines["zero_5"].rstrip().endswith("-") and lines["span_500"].rstrip().endswith("150 s")
