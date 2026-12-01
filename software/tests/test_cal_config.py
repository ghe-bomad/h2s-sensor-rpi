import tomllib
from pathlib import Path

import pytest

from h2s_calibration.config import ConfigError, Step, load_config, parse_config

EXAMPLE = Path(__file__).resolve().parents[1] / "calibration" / "cal.example.toml"


def example_raw(**bottle):
    raw = tomllib.loads(EXAMPLE.read_text(encoding="utf-8"))
    raw["bottle"].update({"ppm": 498.0, **bottle})
    return raw


def test_example_loads_with_the_agreed_plan():
    cfg = parse_config(example_raw(), EXAMPLE.parent)
    assert [s.name for s in cfg.steps] == ["warmup", "zero_5", "zero_0.5", "span_200",
                                           "span_500", "zero_end", "purge_wait", "purge"]
    span200 = cfg.steps[3]
    assert (span200.h2s_lnpm, span200.air_lnpm, span200.mode,
            span200.min_s, span200.max_s) == (2.0, 3.0, "stable", 300, 900)
    assert (cfg.steps[4].h2s_lnpm, cfg.steps[4].air_lnpm) == (0.5, 0.0)
    assert (cfg.steps[6].h2s_lnpm, cfg.steps[6].air_lnpm, cfg.steps[6].mode) == (0.0, 0.5, "wait_enter")
    assert "bottle valve" in cfg.steps[6].prompt
    assert (cfg.steps[7].h2s_lnpm, cfg.steps[7].air_lnpm, cfg.steps[7].min_s) == (2.0, 0.0, 300)
    assert cfg.steps[0] == Step("warmup", 0.0, 0.5, "fixed", 3600, 3600)
    assert cfg.interval_s == 2.0
    assert cfg.bottle_ppm == 498.0 and cfg.bottle_rel_unc == 0.02
    assert cfg.output_dir == EXAMPLE.parent / "runs"
    assert cfg.cell_calibration is None


def test_shipped_example_refuses_without_bottle_value():
    with pytest.raises(ConfigError, match="bottle.ppm"):
        load_config(EXAMPLE)


def test_relative_paths_resolve_against_the_config_dir(tmp_path):
    raw = example_raw()
    raw["cell_calibration"] = "cells/my-cell.toml"
    cfg = parse_config(raw, tmp_path)
    assert cfg.cell_calibration == tmp_path / "cells" / "my-cell.toml"


def _change(raw, key, value):
    if key.startswith("step_"):
        raw["step"][int(key[5:])].update(value)
    elif isinstance(value, dict):
        raw[key].update(value)
    else:
        raw[key] = value
    return raw


@pytest.mark.parametrize("key, value, msg", [
    ("bottle", {"ppm": -5}, "bottle.ppm"),
    ("bottle", {"rel_uncertainty": 0.5}, "rel_uncertainty"),
    ("step_0", {"h2s_lnpm": 25}, "h2s_lnpm"),
    ("step_0", {"mode": "maybe"}, "mode"),
    ("step_3", {"max_s": 100}, "max_s"),
    ("interval_s", 0, "interval_s"),
])
def test_rejects(key, value, msg):
    with pytest.raises(ConfigError, match=msg):
        parse_config(_change(example_raw(), key, value), EXAMPLE.parent)


def test_lists_every_problem():
    raw = _change(example_raw(ppm=-1), "interval_s", 0)
    with pytest.raises(ConfigError) as exc:
        parse_config(raw, EXAMPLE.parent)
    assert "bottle.ppm" in str(exc.value) and "interval_s" in str(exc.value)


def test_rejects_the_same_port_and_address_for_both_mfcs():
    raw = example_raw()
    raw["mfc"]["air"] = dict(raw["mfc"]["h2s"])
    with pytest.raises(ConfigError, match="same"):
        parse_config(raw, EXAMPLE.parent)
