"""config.toml (v0.2 Phase 6): written and read back the same, every wrong value reported in one line (and left out), config.json taken over once"""
import json
import os
import sys
import tomllib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import kt_config  # noqa: E402

GOOD = {"models_dir": "C:\\Stack\\models", "model": "qwen3.8-flash-next", "results_dir": "C:\\Stack\\results", "kv": "lowloss", "layout": "fast", "vision": "auto", "mmproj_offload": False,
        "ui": {"mode": "full", "spinner": "dino", "panels": {"banner": True, "ram": False}},
        "search": {"provider": "brave", "brave_key": "k\"ey"}, "think": {"low": 512, "medium": 2048, "high": 8192},
        "ram": {"reserve_mib": 2560, "allow": ["obs64.exe", "Discord.exe"]}, "image": {"max_side": 768}}


def test_round_trip():
    text = kt_config.dumps(GOOD)
    assert tomllib.loads(text) == GOOD, text
    good, problems = kt_config.validate(tomllib.loads(text))
    assert good == GOOD and problems == []


def test_vision_modes():
    for v in ("auto", "on", "off"):
        assert kt_config.validate({"vision": v}) == ({"vision": v}, [])
    good, problems = kt_config.validate({"vision": "sometimes"})
    assert good == {} and "vision = 'sometimes' is not one of auto, on, off" in problems[0]


def test_wrong_values_are_reported_in_one_line_each_and_left_out():
    bad = {"kv": "q3", "think": {"low": "much", "high": 10 ** 9}, "ram": {"allow": "obs64.exe", "reserve_mib": True}, "ui": {"mode": "fancy"}, "vision": 1, "layout": "slow",
           "colour": "red", "image": 5}
    good, problems = kt_config.validate(bad)
    assert all("\n" not in p for p in problems)
    text = "\n".join(problems)
    for needle in ("kv = 'q3' is not one of f16, q8, lowloss, q4", "think.low = 'much' must be a whole number", "think.high = 1000000000 is outside 64..65536",
                   "ram.allow = 'obs64.exe' must be a list", "ram.reserve_mib = True must be a whole number", "ui.mode = 'fancy' is not one of",
                   "vision = 1 is not one of auto, on, off", "layout = 'slow' is not one of auto, fast, strict", "unknown key 'colour'", "[image] must be a table"):
        assert needle in text, (needle, text)
    assert "kv" not in good and good["think"] == {} and good["colour"] == "red"


def test_config_json_is_taken_over_once(tmp_path):
    (tmp_path / "config.json").write_text(json.dumps({"models_dir": "D:\\m", "model": "lfm2.5-8b", "ram": {"auto_clean": True}, "ui": {"panels": {"banner": True}}}))
    c = kt_config.Config(tmp_path)
    cfg = c.load()
    assert cfg == {"models_dir": "D:\\m", "model": "lfm2.5-8b", "ram": {}, "ui": {"panels": {"banner": True}}}  # the automatic clean is gone
    assert (tmp_path / "config.toml").is_file() and (tmp_path / "config.json.bak").is_file() and not (tmp_path / "config.json").exists()
    assert kt_config.Config(tmp_path).load() == cfg


def test_a_broken_file_gives_the_defaults_and_one_line(tmp_path):
    (tmp_path / "config.toml").write_text("kv = \n[ram")
    c = kt_config.Config(tmp_path)
    assert c.load() == {} and len(c.problems) == 1 and "cannot be read" in c.problems[0]
