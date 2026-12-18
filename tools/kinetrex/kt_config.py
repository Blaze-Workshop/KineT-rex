"""kt_config - the settings of kinetrex in ~/.kinetrex/config.toml (stdlib: tomllib reads, a small writer for this shape writes).

Every key is checked: a wrong value is reported in one line and the default is used, an unknown key is reported and left alone. The old config.json is
taken over once (it stays as config.json.bak). Example:

    model = "qwen3.8-flash-next"
    results_dir = "~/.kinetrex/results"   # where the log of every RAM clean goes (default ~/.kinetrex/results)
    kv = "q8"                 # f16 | q8 | lowloss | q4
    layout = "auto"           # auto | fast | strict   (Qwen3.8: auto = the strict layout when the context asked for does not fit the fast one)
    [search]
    provider = "duckduckgo"   # duckduckgo | tavily | brave (with tavily_key / brave_key)
    [think]                   # thinking tokens of Alt+T: low 1024, mid 2048, high 4096, max 8192 (medium = mid, the old name)
    low = 1024
    [ram]
    reserve_mib = 2560
    allow = ["obs64.exe"]
"""

import json
import os
import re
import tomllib
from pathlib import Path

ONE_OF = tuple
SCHEMA = {
    "models_dir": str, "model": str, "results_dir": str,
    "kv": ("f16", "q8", "lowloss", "q4", "q5"), "layout": ("auto", "fast", "strict"),
    "vision": ("auto", "on", "off"), "mmproj_offload": bool, "autosave": bool, "fullscreen": bool, "mouse": bool,
    "ui": {"mode": ("full", "compact", "plain"), "theme": ("rex", "ice", "light", "mono"), "code_theme": ("minimal", "soft", "vivid", "mono", "none"), "wrap_marker": str,
           "spinner": ("dino", "plain", "off"), "glyphs": ("auto", "braille", "block", "ascii"), "color": ("auto", "on", "off"), "animation": ("on", "off"),
           "panels": {"banner": bool, "result": bool, "spark": bool, "split": bool, "ram": bool, "dino_click": bool}},
    "search": {"provider": ("duckduckgo", "tavily", "brave"), "tavily_key": str, "brave_key": str},
    "think": {"low": int, "mid": int, "medium": int, "high": int, "max": int},
    "ram": {"reserve_mib": int, "allow": list, "min_mib": int, "protect": list},
    "image": {"max_side": int, "reader": ("auto", "ocr", "vision")},
}
RANGES = {"think.low": (64, 65536), "think.mid": (64, 65536), "think.medium": (64, 65536), "think.high": (64, 65536), "think.max": (64, 65536), "ram.reserve_mib": (0, 65536), "ram.min_mib": (0, 65536),
          "image.max_side": (64, 4096)}


def validate(cfg, schema=SCHEMA, where=""):
    """(the config with only good values, [one line per problem])"""
    good, problems = {}, []
    for k, v in (cfg or {}).items():
        key = f"{where}{k}"
        want = schema.get(k)
        if want is None:
            problems.append(f"config.toml: unknown key '{key}' (left alone)")
            good[k] = v
        elif isinstance(want, dict):
            if isinstance(v, dict):
                good[k], p = validate(v, want, key + ".")
                problems += p
            else:
                problems.append(f"config.toml: [{key}] must be a table")
        elif isinstance(want, ONE_OF):
            if v in want:
                good[k] = v
            else:
                problems.append(f"config.toml: {key} = {v!r} is not one of {', '.join(want)}: the default is used")
        elif want is bool and not isinstance(v, bool):
            problems.append(f"config.toml: {key} = {v!r} must be true or false: the default is used")
        elif want is int and (isinstance(v, bool) or not isinstance(v, int)):
            problems.append(f"config.toml: {key} = {v!r} must be a whole number: the default is used")
        elif want in (str, list) and not isinstance(v, want):
            problems.append(f"config.toml: {key} = {v!r} must be a {'text' if want is str else 'list'}: the default is used")
        elif key in RANGES and not (RANGES[key][0] <= v <= RANGES[key][1]):
            problems.append(f"config.toml: {key} = {v} is outside {RANGES[key][0]}..{RANGES[key][1]}: the default is used")
        else:
            good[k] = v
    return good, problems


def _val(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_val(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)  # a TOML basic string is a JSON string


def dumps(cfg):
    """the config as TOML: plain keys first, then [tables] (nested ones as [a.b])"""
    lines, tables = [], []

    def walk(d, prefix):
        plain = [(k, v) for k, v in d.items() if not isinstance(v, dict)]
        subs = [(k, v) for k, v in d.items() if isinstance(v, dict)]
        if prefix and (plain or not subs):
            tables.append(f"\n[{prefix}]")
        for k, v in plain:
            key = k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k)
            (tables if prefix else lines).append(f"{key} = {_val(v)}")
        for k, v in subs:
            walk(v, f"{prefix}.{k}" if prefix else k)
    walk(cfg, "")
    return "\n".join(lines + tables).strip() + "\n"


class Config:
    def __init__(self, home):
        self.home = Path(home)
        self.path = self.home / "config.toml"
        self.problems = []

    def load(self):
        """the settings (checked); takes config.json over once"""
        old = self.home / "config.json"
        if not self.path.is_file() and old.is_file():
            try:
                data = json.loads(old.read_text(encoding="utf-8"))
                data.get("ram", {}).pop("auto_clean", None)  # gone in v0.2: nothing is cleaned without being asked
                self.save(data)
                os.replace(old, self.home / "config.json.bak")
            except (OSError, ValueError):
                pass
        if not self.path.is_file():
            return {}
        try:
            raw = tomllib.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, tomllib.TOMLDecodeError) as e:
            self.problems = [f"config.toml cannot be read ({e}): the defaults are used"]
            return {}
        good, self.problems = validate(raw)
        return good

    def save(self, cfg):
        self.home.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text("# kinetrex settings (run: kinetrex config)\n" + dumps(cfg), encoding="utf-8")
        os.replace(tmp, self.path)
