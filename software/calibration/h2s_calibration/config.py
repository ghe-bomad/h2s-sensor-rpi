"""Run configuration (TOML): bottle, MFC ports, output and the step plan."""

from __future__ import annotations

import math
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

MODES = ("fixed", "stable", "wait_enter")
MAX_FLOW_LNPM = 20.0


class ConfigError(ValueError):
    """The run config is not usable; the message lists every problem."""


@dataclass(frozen=True)
class Step:
    name: str
    h2s_lnpm: float
    air_lnpm: float
    mode: Literal["fixed", "stable", "wait_enter"]
    min_s: float
    max_s: float
    prompt: str = ""


@dataclass(frozen=True)
class RunConfig:
    bottle_ppm: float
    bottle_rel_unc: float
    balance_gas: str
    h2s_port: str
    h2s_address: int
    air_port: str
    air_address: int
    cell_calibration: Path | None
    output_dir: Path
    interval_s: float
    steps: tuple[Step, ...]


def load_config(path: str | Path) -> RunConfig:
    path = Path(path)
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from exc
    return parse_config(raw, path.resolve().parent)


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def parse_config(raw: dict, base_dir: Path) -> RunConfig:
    problems: list[str] = []

    def number(table: dict, key: str, label: str, lo: float, hi: float, default=None):
        v = table.get(key, default)
        if not _num(v) or not lo <= v <= hi:
            problems.append(f"{label} must be a number from {lo:g} to {hi:g}, got {v!r}")
            return lo
        return float(v)

    def text(table: dict, key: str, label: str, default=None) -> str:
        v = table.get(key, default)
        if not isinstance(v, str) or not v.strip():
            problems.append(f"{label} must be a text, got {v!r}")
            return ""
        return v

    bottle = raw.get("bottle", {})
    ppm = bottle.get("ppm")
    if not _num(ppm) or ppm <= 0:
        problems.append(f"bottle.ppm must be the certified concentration (> 0), got {ppm!r}")
        ppm = 0.0
    rel = number(bottle, "rel_uncertainty", "bottle.rel_uncertainty", 0.0, 0.2)
    balance = text(bottle, "balance", "bottle.balance", "synthetic air")

    mfc = raw.get("mfc", {})
    ports = {}
    for which in ("h2s", "air"):
        t = mfc.get(which, {})
        port = text(t, "port", f"mfc.{which}.port")
        addr = t.get("address", 3)
        if not isinstance(addr, int) or isinstance(addr, bool) or not 1 <= addr <= 247:
            problems.append(f"mfc.{which}.address must be a whole number from 1 to 247, got {addr!r}")
            addr = 3
        ports[which] = (port, addr)

    if ports["h2s"] == ports["air"] and ports["h2s"][0]:
        problems.append("mfc.h2s and mfc.air use the same port and address: they must be two instruments")

    cell = raw.get("cell_calibration")
    if cell is not None and (not isinstance(cell, str) or not cell.strip()):
        problems.append(f"cell_calibration must be a file name, got {cell!r}")
        cell = None
    out = text(raw, "output_dir", "output_dir", "runs")
    interval = raw.get("interval_s", 2.0)
    if not _num(interval) or not 0.5 <= interval <= 60:
        problems.append(f"interval_s must be a number from 0.5 to 60, got {interval!r}")
        interval = 2.0

    steps = []
    raw_steps = raw.get("step", [])
    if not isinstance(raw_steps, list) or not raw_steps:
        problems.append("the plan needs at least one [[step]]")
        raw_steps = []
    for i, t in enumerate(raw_steps):
        label = f"step {i + 1} ({t.get('name', '?')})"
        name = text(t, "name", f"{label}: name")
        h2s = number(t, "h2s_lnpm", f"{label}: h2s_lnpm", 0.0, MAX_FLOW_LNPM, 0.0)
        air = number(t, "air_lnpm", f"{label}: air_lnpm", 0.0, MAX_FLOW_LNPM, 0.0)
        mode = t.get("mode")
        if mode not in MODES:
            problems.append(f"{label}: mode must be one of {', '.join(MODES)}, got {mode!r}")
            mode = "fixed"
        if mode == "wait_enter":
            min_s = max_s = 0.0
        else:
            min_s = number(t, "min_s", f"{label}: min_s", 0.0, 86400.0)
            max_s = min_s
            if mode == "stable":
                max_s = number(t, "max_s", f"{label}: max_s", 0.0, 86400.0)
                if max_s < min_s:
                    problems.append(f"{label}: max_s must be at least min_s ({min_s:g})")
        prompt = t.get("prompt", "")
        if not isinstance(prompt, str):
            problems.append(f"{label}: prompt must be a text")
            prompt = ""
        steps.append(Step(name, h2s, air, mode, min_s, max_s, prompt))
    names = [s.name for s in steps]
    for dup in sorted({n for n in names if names.count(n) > 1}):
        problems.append(f"step name {dup!r} is used more than once")

    if problems:
        raise ConfigError("; ".join(problems))
    return RunConfig(
        bottle_ppm=float(ppm), bottle_rel_unc=rel, balance_gas=balance,
        h2s_port=ports["h2s"][0], h2s_address=ports["h2s"][1],
        air_port=ports["air"][0], air_address=ports["air"][1],
        cell_calibration=(base_dir / cell) if cell else None,
        output_dir=base_dir / out, interval_s=float(interval), steps=tuple(steps))
