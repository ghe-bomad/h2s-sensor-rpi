from types import SimpleNamespace

import pytest

from h2s_calibration.analysis import (StepResult, calibrate, concentration, is_stable,
                                      mfc_error, slope_per_min, step_result)


def test_mfc_error():
    assert mfc_error(2.0) == pytest.approx(0.056)


def test_dilution_200_ppm():
    c, u = concentration(500.0, 0.01, 2.0, 3.0, 2.0, 3.0)
    assert c == pytest.approx(200.0) and u == pytest.approx(4.6737, rel=1e-3)


def test_bottle_only_ignores_air_reading():
    c, u = concentration(498.0, 0.02, 0.5, 0.0, 0.5, 0.012)
    assert c == 498.0 and u == pytest.approx(9.96)


def test_no_h2s_and_too_little_flow():
    assert concentration(500, 0.01, 0.0, 5.0, 0.0, 5.0) == (0.0, None)
    assert concentration(500, 0.01, 2.0, 3.0, 0.01, 0.02) == (None, None)
    assert concentration(500, 0.01, 2.0, 3.0, None, 3.0) == (None, None)


def test_measured_flows_drive_the_value_and_negatives_clamp():
    c, _ = concentration(500, 0.01, 2.0, 3.0, 2.1, 2.9)
    assert c == pytest.approx(210.0)
    c, _ = concentration(500, 0.01, 2.0, 3.0, 2.0, -0.01)
    assert c == pytest.approx(500.0)


def test_slope_and_stability():
    ts = [i * 2.0 for i in range(61)]                        # 120 s
    assert slope_per_min(ts, [1.0 + 0.001 * t for t in ts]) == pytest.approx(0.06)
    assert slope_per_min([0.0, 2.0], [1.0, 2.0]) is None
    assert not is_stable(ts, [10.0 + 0.002 * t for t in ts], i_zero=0.0)   # 0.12 > 0.1
    assert is_stable(ts, [10.0 + 0.001 * t for t in ts], i_zero=0.0)       # 0.06 < 0.1
    assert not is_stable(ts[:30], [10.0] * 30, i_zero=0.0)                  # window too short


def test_stability_near_zero_uses_the_absolute_floor():
    ts = [i * 2.0 for i in range(61)]
    assert is_stable(ts, [0.06 + 0.00004 * t for t in ts], i_zero=None)     # 0.0024/min
    assert not is_stable(ts, [0.06 + 0.0001 * t for t in ts], i_zero=None)  # 0.006/min


def test_stability_ignores_missing_values():
    ts = [i * 2.0 for i in range(61)]
    ys = [10.0 if i % 7 else None for i in range(61)]
    assert is_stable(ts, ys, i_zero=0.0)


def row(t, step, i, temp=22.0, conc=None, unc=None, stable=0):
    return SimpleNamespace(t_s=t, time_utc=f"T{t:g}Z", step=step, i_we_ua=i, temp_c=temp,
                           conc_ppm=conc, conc_unc_ppm=unc, stable=stable)


def test_step_result_averages_the_last_60_s():
    rows = [row(t, "zero_5", 0.1) for t in range(0, 20, 2)]
    rows += [row(t, "span", 1.0 if t < 140 else 2.0, conc=200.0, unc=4.0,
                 stable=1 if t >= 100 else 0) for t in range(20, 200, 2)]
    rows[-1].i_we_ua = None                                   # missing values are skipped
    r = step_result(rows, "span")
    assert r.mean_i_ua == pytest.approx(2.0) and r.n == 29
    assert (r.start_utc, r.end_utc) == ("T140Z", "T198Z")
    assert r.mean_conc_ppm == 200.0 and r.conc_unc_ppm == 4.0
    assert r.stable and r.settle_s == 80.0


def res(name, i, conc=0.0, temp=22.0, stable=True):
    return StepResult(name, "a", "b", i, temp, conc, None, 30, stable, None)


def test_calibrate():
    r = {"zero_5": res("zero_5", 0.10), "zero_0.5": res("zero_0.5", 0.06),
         "span_200": res("span_200", 19.9, 200.0, 22.0), "span_500": res("span_500", 49.6, 500.0, 24.0),
         "zero_end": res("zero_end", 0.08)}
    cal = calibrate(r)
    assert cal.i0_ua == 0.06
    assert cal.sensitivity_ua_per_ppm == pytest.approx((49.6 - 0.06) / 500)
    assert cal.check_sensitivity == pytest.approx((19.9 - 0.10) / 200)
    assert cal.check_deviation_pct == pytest.approx(100 * (0.099 / 0.09908 - 1), abs=1e-6)
    assert cal.check_passed and cal.cal_temp_c == pytest.approx(23.0)
    assert cal.flow_effect_ua == pytest.approx(0.04) and cal.drift_ua == pytest.approx(0.02)
    assert cal.all_stable


def test_calibrate_check_fails_and_missing_steps():
    r = {"zero_5": res("zero_5", 0.10), "zero_0.5": res("zero_0.5", 0.06),
         "span_200": res("span_200", 18.0, 200.0, stable=False), "span_500": res("span_500", 49.6, 500.0)}
    cal = calibrate(r)
    assert not cal.check_passed and not cal.all_stable and cal.drift_ua is None
    del r["span_200"]
    cal = calibrate(r)
    assert cal.check_sensitivity is None and not cal.check_passed
    with pytest.raises(ValueError, match="span_500"):
        calibrate({"zero_0.5": r["zero_0.5"]})


def test_calibrate_refuses_a_non_positive_sensitivity():
    for span_i in (0.06, 0.01):
        r = {"zero_0.5": res("zero_0.5", 0.06), "span_500": res("span_500", span_i, 500.0)}
        with pytest.raises(ValueError, match="polarity"):
            calibrate(r)
