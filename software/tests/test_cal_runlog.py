from datetime import datetime, timezone

from h2s_calibration.runlog import COLUMNS, Row, RunLog, format_time


def test_header_and_row(tmp_path):
    log = RunLog(tmp_path / "run.csv")
    log.write(Row(time_utc="2026-12-01T10:00:00.000Z", t_s=0.0, step="warmup", t_step_s=0.0, stable=0))
    log.close()
    lines = (tmp_path / "run.csv").read_text().splitlines()
    assert lines[0] == ",".join(COLUMNS)
    assert lines[1].startswith("2026-12-01T10:00:00.000Z,0.0,warmup,0.0,0,")
    assert lines[1].count(",") == len(COLUMNS) - 1


def test_values_are_rounded(tmp_path):
    log = RunLog(tmp_path / "run.csv")
    log.write(Row(time_utc="x", t_s=2.0, step="s", t_step_s=2.0, stable=1,
                  h2s_flow_lnpm=1.987654, conc_ppm=199.87654, i_we_ua=19.876543,
                  temp_c=22.34567, saturated=False))
    log.close()
    cells = dict(zip(COLUMNS, (tmp_path / "run.csv").read_text().splitlines()[1].split(",")))
    assert cells["h2s_flow_lnpm"] == "1.9877" and cells["conc_ppm"] == "199.88"
    assert cells["i_we_ua"] == "19.8765" and cells["temp_c"] == "22.35"
    assert cells["saturated"] == "0" and cells["air_flow_lnpm"] == ""


def test_format_time():
    assert format_time(datetime(2026, 12, 1, 10, 0, 0, 123456, tzinfo=timezone.utc)) == "2026-12-01T10:00:00.123Z"


def test_rows_are_flushed(tmp_path):
    log = RunLog(tmp_path / "run.csv")
    log.write(Row(time_utc="x", t_s=0.0, step="s", t_step_s=0.0, stable=0))
    assert len((tmp_path / "run.csv").read_text().splitlines()) == 2
    log.close()
