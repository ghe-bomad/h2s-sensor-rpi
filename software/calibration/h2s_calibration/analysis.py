"""Concentration and its uncertainty, the stability rule, and the calibration maths."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

MFC_RD = 0.008          # FF-A20K accuracy: 0.8 % of reading ...
MFC_FS_LNPM = 0.04      # ... plus 0.2 % of 20 ln/min full scale
MIN_FLOW_LNPM = 0.04    # turndown 1:500
STABLE_WINDOW_S = 120.0
STABLE_REL_PER_MIN = 0.01
STABLE_ABS_UA_PER_MIN = 0.005
AVERAGE_WINDOW_S = 60.0
CHECK_LIMIT_PCT = 5.0


def mfc_error(q: float) -> float:
    """Accuracy of one MFC at flow q (ln/min), Rd and FS terms added."""
    return MFC_RD * q + MFC_FS_LNPM


def concentration(bottle_ppm: float, bottle_rel_unc: float, sp_h2s: float, sp_air: float,
                  q_h2s: float | None, q_air: float | None) -> tuple[float | None, float | None]:
    """H2S concentration (ppm) and its absolute uncertainty (ppm).

    The setpoints decide the case: no H2S gives 0; no air gives the bottle value with
    the certificate's uncertainty (a closed MFC's reading is noise). Otherwise the
    measured flows are used."""
    if sp_h2s == 0:
        return 0.0, None
    if sp_air == 0:
        return bottle_ppm, bottle_ppm * bottle_rel_unc
    if q_h2s is None or q_air is None:
        return None, None
    qh, qa = max(q_h2s, 0.0), max(q_air, 0.0)
    qt = qh + qa
    if qt < MIN_FLOW_LNPM:
        return None, None
    c = bottle_ppm * qh / qt
    if qh == 0:
        return 0.0, None
    u_rel = math.sqrt((qa / qt * mfc_error(qh) / qh) ** 2 + (mfc_error(qa) / qt) ** 2
                      + bottle_rel_unc ** 2)
    return c, c * u_rel


def _pairs(ts: Sequence[float], ys: Sequence[float | None]) -> list[tuple[float, float]]:
    return [(t, y) for t, y in zip(ts, ys) if y is not None and math.isfinite(y)]


def slope_per_min(ts: Sequence[float], ys: Sequence[float | None]) -> float | None:
    """Least-squares slope in units per minute; None with fewer than 3 points."""
    pts = _pairs(ts, ys)
    if len(pts) < 3:
        return None
    n = len(pts)
    mt = sum(t for t, _ in pts) / n
    my = sum(y for _, y in pts) / n
    stt = sum((t - mt) ** 2 for t, _ in pts)
    if stt == 0:
        return None
    return 60.0 * sum((t - mt) * (y - my) for t, y in pts) / stt


def is_stable(ts: Sequence[float], ys: Sequence[float | None], i_zero: float | None,
              window_s: float = STABLE_WINDOW_S) -> bool:
    """Slope over the last window_s below 1 %/min of the signal above the zero, or
    below 0.005 uA/min, whichever is larger. Needs data covering 90 % of the window."""
    if not ts:
        return False
    end = ts[-1]
    pts = [(t, y) for t, y in _pairs(ts, ys) if t >= end - window_s]
    if len(pts) < 3 or pts[-1][0] - pts[0][0] < 0.9 * window_s:
        return False
    slope = slope_per_min([t for t, _ in pts], [y for _, y in pts])
    if slope is None:
        return False
    mean = sum(y for _, y in pts) / len(pts)
    limit = STABLE_ABS_UA_PER_MIN
    if i_zero is not None:
        limit = max(limit, STABLE_REL_PER_MIN * abs(mean - i_zero))
    return abs(slope) < limit


@dataclass(frozen=True)
class StepResult:
    name: str
    start_utc: str          # averaging window
    end_utc: str
    mean_i_ua: float | None
    mean_temp_c: float | None
    mean_conc_ppm: float | None
    conc_unc_ppm: float | None
    n: int                  # rows with a current in the window
    stable: bool
    settle_s: float | None  # from the step start to the first stable row


def _mean(values) -> float | None:
    vals = [v for v in values if v is not None and math.isfinite(v)]
    return sum(vals) / len(vals) if vals else None


def step_result(rows, name: str, window_s: float = AVERAGE_WINDOW_S) -> StepResult | None:
    """Average of the last window_s of one step. Rows need t_s, time_utc, step,
    i_we_ua, temp_c, conc_ppm, conc_unc_ppm and stable."""
    mine = [r for r in rows if r.step == name]
    if not mine:
        return None
    end = mine[-1].t_s
    win = [r for r in mine if r.t_s > end - window_s]
    first_stable = next((r.t_s for r in mine if r.stable), None)
    return StepResult(
        name=name, start_utc=win[0].time_utc, end_utc=win[-1].time_utc,
        mean_i_ua=_mean(r.i_we_ua for r in win), mean_temp_c=_mean(r.temp_c for r in win),
        mean_conc_ppm=_mean(r.conc_ppm for r in win),
        conc_unc_ppm=_mean(r.conc_unc_ppm for r in win),
        n=sum(1 for r in win if r.i_we_ua is not None),
        stable=bool(mine[-1].stable),
        settle_s=None if first_stable is None else first_stable - mine[0].t_s)


@dataclass(frozen=True)
class CalResult:
    i0_ua: float
    sensitivity_ua_per_ppm: float
    cal_temp_c: float | None
    check_sensitivity: float | None
    check_deviation_pct: float | None
    check_passed: bool
    flow_effect_ua: float | None   # zero_5 - zero_0.5
    drift_ua: float | None         # zero_end - zero_0.5
    all_stable: bool               # both span steps reached stability


def _diff(a: StepResult | None, b: StepResult | None) -> float | None:
    if a is None or b is None or a.mean_i_ua is None or b.mean_i_ua is None:
        return None
    return a.mean_i_ua - b.mean_i_ua


def calibrate(results: dict[str, StepResult]) -> CalResult:
    zero, span = results.get("zero_0.5"), results.get("span_500")
    for label, r in (("zero_0.5", zero), ("span_500", span)):
        if r is None or r.mean_i_ua is None or (label == "span_500" and not r.mean_conc_ppm):
            raise ValueError(f"step {label} is missing or has no data")
    sens = (span.mean_i_ua - zero.mean_i_ua) / span.mean_conc_ppm
    if sens <= 0:
        raise ValueError("the sensitivity is not positive (span_500 current not above zero_0.5): "
                         "check the polarity in the cell calibration and the cell itself")
    span200, zero5 = results.get("span_200"), results.get("zero_5")
    check = dev = None
    passed = False
    d = _diff(span200, zero5)
    if d is not None and span200.mean_conc_ppm:
        check = d / span200.mean_conc_ppm
        dev = 100.0 * (check - sens) / sens
        passed = abs(dev) <= CHECK_LIMIT_PCT
    temps = [r.mean_temp_c for r in (span200, span) if r is not None and r.mean_temp_c is not None]
    spans = [r for r in (span200, span) if r is not None]
    return CalResult(
        i0_ua=zero.mean_i_ua, sensitivity_ua_per_ppm=sens,
        cal_temp_c=sum(temps) / len(temps) if temps else None,
        check_sensitivity=check, check_deviation_pct=dev, check_passed=passed,
        flow_effect_ua=_diff(zero5, zero), drift_ua=_diff(results.get("zero_end"), zero),
        all_stable=all(r.stable for r in spans) and span200 is not None)
