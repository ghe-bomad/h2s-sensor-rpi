"""Files written at the end of a run: summary.txt, summary.json and the cell's
new calibration file (never overwriting an existing one)."""

from __future__ import annotations

import json
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

from h2s_reader.calibration import Calibration

from .analysis import CHECK_LIMIT_PCT, CalResult, calibrate, step_result
from .config import RunConfig
from .runner import RunOutcome

SPANS = ("span_200", "span_500")


def _fmt(v, d=4, unit=""):
    return "-" if v is None else f"{v:.{d}f}{unit}"


def _toml_value(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(float(v)) if isinstance(v, float) else str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    return json.dumps(str(v))


def cal_toml(base: Calibration, cal: CalResult, warnings: list[str], run_name: str = "") -> str:
    """The new calibration file: this run's zero, sensitivity and temperature, every
    other key copied from the cell's previous calibration."""
    values = {
        "i0_ua": round(cal.i0_ua, 5),
        "sensitivity_ua_per_ppm": round(cal.sensitivity_ua_per_ppm, 6),
        "cal_temp_c": round(cal.cal_temp_c, 2) if cal.cal_temp_c is not None else base.cal_temp_c,
        "polarity": base.polarity,
        "int_z": base.int_z,
        "temp_compensation": base.temp_compensation,
        "temp_sensitivity_pct": [list(p) for p in base.temp_sensitivity_pct],
        "temp_baseline_ppm": [list(p) for p in base.temp_baseline_ppm],
        "ntc_vsupply_v": base.ntc_vsupply_v,
    }
    lines = [f"# WARNING: {w}" for w in warnings]
    lines.append(f"# Calibration of one 4-H2S-1000 cell, written by h2s-calibrate {run_name}".rstrip())
    lines += [f"{k} = {_toml_value(v)}" for k, v in values.items()]
    return "\n".join(lines) + "\n"


def _free_name(run_dir: Path, date: str) -> Path:
    path = run_dir / f"cell-{date}.toml"
    n = 2
    while path.exists():
        path = run_dir / f"cell-{date}-{n}.toml"
        n += 1
    return path


def write_outputs(run_dir: Path, cfg: RunConfig, outcome: RunOutcome, base_cal: Calibration) -> int:
    run_dir = Path(run_dir)
    names = list(dict.fromkeys(r.step for r in outcome.rows if r.step != "safe_exit"))
    results = {}
    for name in names:
        res = step_result(outcome.rows, name)
        if res is not None:
            results[name] = replace(res, stable=outcome.stable.get(name, res.stable),
                                    settle_s=outcome.settle_s.get(name))
    warnings: list[str] = []
    cal: CalResult | None = None
    problem: str | None = None
    if not outcome.completed:
        problem = f"run stopped: {outcome.aborted_reason}"
    else:
        try:
            cal = calibrate(results)
        except ValueError as exc:
            problem = str(exc)
    if outcome.h2s_zero_failed:
        warnings.append("the H2S MFC could not be set to 0 at the end")
    if cal is not None:
        for name in SPANS:
            if name in results and not results[name].stable:
                warnings.append(f"{name} did not reach a stable reading")
        if cal.check_sensitivity is None:
            warnings.append("no linearity check (span_200 or zero_5 missing)")
        elif not cal.check_passed:
            warnings.append(f"span_200 sensitivity differs by {cal.check_deviation_pct:+.1f} % "
                            f"from span_500 (limit {CHECK_LIMIT_PCT:g} %)")

    cell_file = None
    if cal is not None:
        first = outcome.rows[0].time_utc[:10] if outcome.rows else \
            datetime.now(timezone.utc).strftime("%Y-%m-%d")
        cell_file = _free_name(run_dir, first)
        cell_file.write_text(cal_toml(base_cal, cal, warnings, run_dir.name), encoding="utf-8")

    summary = {
        "completed": outcome.completed,
        "aborted_reason": outcome.aborted_reason,
        "bottle_ppm": cfg.bottle_ppm,
        "bottle_rel_uncertainty": cfg.bottle_rel_unc,
        "balance_gas": cfg.balance_gas,
        "steps": [asdict(r) for r in results.values()],
        "result": asdict(cal) if cal is not None else None,
        "problem": problem,
        "warnings": warnings,
        "cell_file": cell_file.name if cell_file else None,
    }
    (run_dir / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    (run_dir / "summary.txt").write_text(_summary_text(cfg, outcome, results, cal, problem,
                                                       warnings, cell_file), encoding="utf-8")
    return 0 if cal is not None and not warnings else 1


def _summary_text(cfg, outcome, results, cal, problem, warnings, cell_file) -> str:
    out = ["H2S calibration run", ""]
    out.append(f"Bottle: {cfg.bottle_ppm:g} ppm H2S in {cfg.balance_gas}, "
               f"uncertainty {100 * cfg.bottle_rel_unc:g} %")
    out.append("Run: completed" if outcome.completed else f"Run: STOPPED ({outcome.aborted_reason})")
    out += ["", "Averages over the last 60 s of each step (window in UTC):", ""]
    out.append(f"{'step':<11} {'window':<53} {'I (uA)':>9} {'T (C)':>6} "
               f"{'conc (ppm)':>17} {'stable':>6} {'settle':>7}")
    for r in results.values():
        conc = "-" if r.mean_conc_ppm is None else (
            f"{r.mean_conc_ppm:.1f}" + ("" if r.conc_unc_ppm is None else f" ± {r.conc_unc_ppm:.1f}"))
        settle = "-" if r.settle_s is None else f"{r.settle_s:.0f} s"
        out.append(f"{r.name:<11} {r.start_utc} to {r.end_utc}  {_fmt(r.mean_i_ua):>9} "
                   f"{_fmt(r.mean_temp_c, 2):>6} {conc:>17} {'yes' if r.stable else 'no':>6} {settle:>7}")
    out.append("")
    if cal is not None:
        out += [
            "Result:",
            f"  i0_ua                  = {cal.i0_ua:.5f}   (zero_0.5)",
            f"  sensitivity_ua_per_ppm = {cal.sensitivity_ua_per_ppm:.6f}   (span_500 - zero_0.5)",
            f"  cal_temp_c             = {_fmt(cal.cal_temp_c, 2)}",
            f"  check (span_200 - zero_5) = {_fmt(cal.check_sensitivity, 6)} uA/ppm, "
            f"deviation {_fmt(cal.check_deviation_pct, 1, ' %')}: "
            f"{'pass' if cal.check_passed else 'FAIL'}",
            f"  flow effect (zero_5 - zero_0.5) = {_fmt(cal.flow_effect_ua)} uA",
            f"  drift (zero_end - zero_0.5)     = {_fmt(cal.drift_ua)} uA",
        ]
    if problem:
        out.append(f"No calibration file: {problem}")
    for w in warnings:
        out.append(f"WARNING: {w}")
    if cell_file:
        out.append(f"Calibration file: {cell_file.name}")
    return "\n".join(out) + "\n"
