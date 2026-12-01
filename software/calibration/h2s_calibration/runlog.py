"""The run's CSV log: one row every interval, every row flushed."""

from __future__ import annotations

import csv
import math
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from pathlib import Path

COLUMNS = [
    "time_utc", "t_s", "step", "t_step_s", "stable",
    "h2s_setpoint_lnpm", "h2s_flow_lnpm", "h2s_p_in_bara", "h2s_p_out_bara", "h2s_temp_c",
    "air_setpoint_lnpm", "air_flow_lnpm", "air_p_in_bara", "air_p_out_bara", "air_temp_c",
    "conc_ppm", "conc_unc_ppm",
    "ppm", "i_we_ua", "vout_v", "temp_c", "r_ntc_ohm", "saturated",
]

DECIMALS = {
    "t_s": 1, "t_step_s": 1, "conc_ppm": 2, "conc_unc_ppm": 2, "ppm": 2,
    "i_we_ua": 4, "vout_v": 5, "temp_c": 2, "r_ntc_ohm": 0,
}
for _c in COLUMNS:
    if _c.endswith("_lnpm"):
        DECIMALS[_c] = 4
    elif _c.endswith("_bara"):
        DECIMALS[_c] = 4
    elif _c.endswith("_temp_c"):
        DECIMALS[_c] = 2


@dataclass
class Row:
    time_utc: str
    t_s: float
    step: str
    t_step_s: float
    stable: int
    h2s_setpoint_lnpm: float | None = None
    h2s_flow_lnpm: float | None = None
    h2s_p_in_bara: float | None = None
    h2s_p_out_bara: float | None = None
    h2s_temp_c: float | None = None
    air_setpoint_lnpm: float | None = None
    air_flow_lnpm: float | None = None
    air_p_in_bara: float | None = None
    air_p_out_bara: float | None = None
    air_temp_c: float | None = None
    conc_ppm: float | None = None
    conc_unc_ppm: float | None = None
    ppm: float | None = None
    i_we_ua: float | None = None
    vout_v: float | None = None
    temp_c: float | None = None
    r_ntc_ohm: float | None = None
    saturated: bool | None = None


assert [f.name for f in fields(Row)] == COLUMNS


def format_time(dt: datetime) -> str:
    """ISO 8601 in UTC with milliseconds and a Z."""
    dt = dt.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def _cell(name: str, value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, float):
        if not math.isfinite(value):
            return ""
        d = DECIMALS.get(name)
        return f"{value:.{d}f}" if d is not None else repr(value)
    return str(value)


class RunLog:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._file = self.path.open("w", newline="", encoding="utf-8")
        self._writer = csv.writer(self._file)
        self._writer.writerow(COLUMNS)
        self._file.flush()

    def write(self, row: Row) -> None:
        self._writer.writerow([_cell(c, getattr(row, c)) for c in COLUMNS])
        self._file.flush()

    def close(self) -> None:
        if not self._file.closed:
            self._file.close()
