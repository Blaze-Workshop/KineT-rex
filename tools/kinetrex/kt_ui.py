"""kt_ui - the look of the KineT-rex command line, stdlib only. Minimal on purpose: a small coloured pixel dino that moves, short aligned rows with a dim
hint line under what needs advice, thin line bars. Real numbers only: nothing here shows made-up data.

Everything degrades by itself or by choice:
  colour   truecolor when the terminal can show it, none for NO_COLOR, a pipe or --ui plain
  glyphs   braille (Windows Terminal, VS Code) > block > ascii
  panels   every visual element can be switched off one by one (config "ui" -> "panels")
Settings come from ~/.kinetrex/config.json ("ui"), then the environment (KT_UI, KT_GLYPHS, KT_COLOR, KT_ANIM), then the command line (--ui, --plain, --no-anim).

The dino, a T-rex on its feet: in every banner (also the one over the chat) it walks a few steps with its tail swinging, blinks and wags its tail (a model load shows only a quiet spinner line, Wait),
and on the home screen (`kinetrex` without a command) it blinks and wags its tail now and then and hops when you click it or press space. The home screen uses the alternate
screen and mouse reporting and puts the console back in every case: see Home.close().
"""

import atexit
import os
import random
import re
import shutil
import sys
import textwrap
import threading
import time
import unicodedata

DEFAULTS = {
    "mode": "full",        # full | compact | plain
    "theme": "rex",        # rex | ice | light | mono
    "code_theme": "minimal",  # the colours of code blocks in the chat: minimal | soft | vivid | mono | none
    "wrap_marker": "↪",    # the dim mark at the start of a row that continues a long code line (one character)
    "spinner": "dino",     # the working line of the chat before the answer starts: dino | plain | off
    "glyphs": "auto",      # auto | braille | block | ascii
    "color": "auto",       # auto | on | off
    "animation": "on",     # on (the dino moves) | off
    "panels": {"banner": True, "result": True, "spark": True, "split": True, "ram": True, "dino_click": True},
}

THEMES = {
    "rex":  {"accent": (111, 211, 130), "ok": (111, 231, 146), "warn": (255, 196, 77), "bad": (255, 99, 99), "dim": (128, 134, 144),
             "fill": (235, 238, 242), "track": (58, 64, 74), "title": (255, 255, 255), "b": (110, 200, 255)},
    "ice":  {"accent": (110, 190, 255), "ok": (120, 225, 190), "warn": (255, 207, 110), "bad": (255, 120, 140), "dim": (125, 140, 160),
             "fill": (214, 236, 255), "track": (56, 68, 88), "title": (255, 255, 255), "b": (180, 160, 255)},
    "light": {"accent": (20, 128, 56), "ok": (18, 128, 52), "warn": (165, 102, 0), "bad": (195, 38, 38), "dim": (96, 104, 116),
              "fill": (28, 32, 38), "track": (206, 212, 220), "title": (15, 18, 22), "b": (24, 102, 198)},
    "mono": {},
}


def is_compiled():
    """True when running inside a compiled/frozen executable (e.g. Nuitka / PyInstaller) rather than a .py source checkout."""
    return bool(getattr(sys, "frozen", False) or "__compiled__" in globals() or not __file__.lower().endswith(".py"))

ANSI_RE = re.compile(r"\x1b\[[0-9;?<]*[A-Za-z]")
LEVELS = "▁▂▃▄▅▆▇█"
LEVELS_ASCII = " .:-=+*#"
BRAILLE_BITS = [[0x01, 0x02, 0x04, 0x40], [0x08, 0x10, 0x20, 0x80]]  # [dot column][dot row, top to bottom]

state = {"color": 0, "glyphs": "ascii", "anim": "off", "theme": "rex", "code_theme": "minimal", "wrap_marker": ">", "spinner": "dino", "mode": "full", "panels": dict(DEFAULTS["panels"]),
         "ready": False, "vt": False}

# The colours of the code in a code block, per kind of token: (red, green, blue) and flags (i italic, b bold, d dim). minimal (the default) = three quiet colours: the
# words that give the code its shape (keywords, html tags, css selectors, decorators), the literals (strings, numbers, css values), the comments; everything else is the
# colour of the text. soft = a pastel colour for every kind of token, vivid = the saturated colours of the rest of the UI, mono = no colour (keywords bold, comments dim),
# none = no colouring at all. ins / del are the added and removed lines of a diff.
_SHAPE, _LIT, _COM = (137, 170, 214), (166, 198, 150), (130, 140, 156, "i")
CODE_THEMES = {
    "minimal": {"kw": _SHAPE, "tag": _SHAPE, "sel": _SHAPE, "deco": _SHAPE, "str": _LIT, "num": _LIT, "val": _LIT, "color": _LIT, "esc": _LIT, "ins": _LIT,
                "del": (220, 140, 145), "com": _COM},
    "soft": {"kw": (192, 158, 236), "str": (152, 206, 142), "num": (232, 187, 127), "com": (130, 140, 156, "i"), "fn": (127, 178, 232), "type": (108, 201, 190),
             "var": (226, 146, 151), "tag": (226, 128, 138), "attr": (224, 182, 124), "deco": (224, 182, 124), "prop": (127, 178, 232), "sel": (226, 128, 138),
             "val": (172, 206, 226), "color": (240, 163, 124), "op": (168, 178, 194), "punct": (142, 150, 163), "esc": (108, 201, 190), "ins": (152, 206, 142),
             "del": (226, 146, 151)},
    "vivid": {"kw": (110, 200, 255), "str": (111, 231, 146), "num": (255, 196, 77), "com": (128, 134, 144), "fn": (255, 220, 120), "type": (110, 230, 210),
              "var": (255, 140, 140), "tag": (110, 200, 255), "attr": (255, 196, 77), "deco": (255, 196, 77), "prop": (110, 200, 255), "sel": (255, 120, 120),
              "val": (111, 231, 146), "color": (255, 196, 77), "op": (200, 205, 215), "punct": (150, 156, 168), "esc": (110, 230, 210), "ins": (111, 231, 146),
              "del": (255, 140, 140)},
    "mono": {"kw": (None, "b"), "com": (None, "di"), "deco": (None, "b"), "tag": (None, "b"), "ins": (None, "b"), "del": (None, "d")},
    "none": {},
}
_saved_console = {}


def vlen(s):
    """visible length (every glyph used here is one cell wide)"""
    return len(ANSI_RE.sub("", s))


def width(default=100, maximum=100):
    try:
        return max(40, min(maximum, shutil.get_terminal_size((default, 24)).columns))
    except Exception:
        return default


# ----------------------------------------------------------------------------------------------- setup

def _enable_windows_console():
    """virtual terminal processing (ANSI colours) and a UTF-8 code page; both restored when the program ends"""
    if os.name != "nt":
        return True
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.windll.kernel32
        h = k32.GetStdHandle(-11)
        mode = wintypes.DWORD()
        if not k32.GetConsoleMode(h, ctypes.byref(mode)):
            return False
        _saved_console["mode"] = (h, mode.value)
        _saved_console["cp"] = k32.GetConsoleOutputCP()
        ok = bool(k32.SetConsoleMode(h, mode.value | 0x0004 | 0x0001))  # ENABLE_VIRTUAL_TERMINAL_PROCESSING | ENABLE_PROCESSED_OUTPUT
        k32.SetConsoleOutputCP(65001)

        def restore():
            try:
                k32.SetConsoleMode(_saved_console["mode"][0], _saved_console["mode"][1])
                k32.SetConsoleOutputCP(_saved_console["cp"])
            except Exception:
                pass
        atexit.register(restore)
        return ok
    except Exception:
        return False


def init(cfg_ui=None, env=None):
    """decide colour, glyph level, animation and panels from the config, the environment and the terminal"""
    env = env if env is not None else os.environ
    ui = {k: (dict(v) if isinstance(v, dict) else v) for k, v in DEFAULTS.items()}
    for k, v in (cfg_ui or {}).items():
        if k == "panels" and isinstance(v, dict):
            ui["panels"].update(v)
        else:
            ui[k] = v
    for key, name in (("mode", "KT_UI"), ("glyphs", "KT_GLYPHS"), ("color", "KT_COLOR"), ("animation", "KT_ANIM"), ("theme", "KT_THEME"), ("code_theme", "KT_CODE_THEME"),
                      ("wrap_marker", "KT_WRAP_MARKER"), ("spinner", "KT_SPINNER")):
        if env.get(name):
            ui[key] = env[name]

    tty = sys.stdout.isatty()
    plain = ui["mode"] == "plain"
    modern = bool(env.get("WT_SESSION") or env.get("TERM_PROGRAM") in ("vscode", "WezTerm", "ghostty", "iTerm.app") or env.get("ConEmuANSI") == "ON"
                  or (os.name != "nt" and env.get("TERM", "") not in ("", "dumb", "linux")))
    vt = _enable_windows_console() if (tty and os.name == "nt") else tty
    state["vt"] = vt

    want = ui["color"]  # colour: truecolor or nothing (a 16-colour fallback would only make the palette ugly)
    if plain or env.get("NO_COLOR") or want == "off":
        state["color"] = 0
    elif want == "on":
        state["color"] = 3
    else:
        state["color"] = 3 if (tty and vt) else 0

    g = ui["glyphs"]
    if g == "auto":
        g = "braille" if modern else "block"
        if not tty:
            g = "ascii"
    if plain:
        g = "ascii"
    state["glyphs"] = g
    if g != "ascii":
        for s in (sys.stdout, sys.stderr):
            try:
                s.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

    state["anim"] = "off" if (plain or not tty or not vt or ui["animation"] == "off") else "on"
    state["theme"] = ui["theme"] if ui["theme"] in THEMES else "rex"
    state["code_theme"] = ui["code_theme"] if ui["code_theme"] in CODE_THEMES else DEFAULTS["code_theme"]
    want_console = env.get("KT_CONSOLE")  # classic | modern: for the tests, and for a terminal that the detection gets wrong
    state["classic"] = (want_console == "classic") if want_console else (env is os.environ and tty and not modern and _classic_console())  # ConEmu and the like hide a conhost: their fonts are their own
    marker = ui.get("wrap_marker")
    if state["classic"] and not (env.get("KT_WRAP_MARKER") or (cfg_ui or {}).get("wrap_marker")):  # the classic console's font has no U+21AA
        marker = "»"
    state["wrap_marker"] = wrap_marker(marker, g)
    state["spinner"] = ui["spinner"] if ui.get("spinner") in ("dino", "plain", "off") else "dino"
    state["mode"] = ui["mode"]
    if plain:
        state["panels"] = {k: False for k in ui["panels"]}
    elif ui["mode"] == "compact":  # compact keeps only the result block of a benchmark
        state["panels"] = {k: bool(v) and k == "result" for k, v in ui["panels"].items()}
    else:
        state["panels"] = {k: bool(v) for k, v in ui["panels"].items()}
    state["ready"] = True
    return dict(state)


def wrap_marker(want, glyphs):
    """the marker of a continued code line: one printable character one cell wide (a wide or invisible one is refused), plain ascii where the glyphs are ascii"""
    m = str(want or "")
    good = len(m) == 1 and m.isprintable() and not m.isspace() and unicodedata.east_asian_width(m) not in ("W", "F") and unicodedata.category(m)[0] not in "MC"
    if not good:
        m = DEFAULTS["wrap_marker"]
    return m if (glyphs != "ascii" or m.isascii()) else ">"


def panel(name):
    return bool(state["panels"].get(name, False))


# ----------------------------------------------------------------------------------------------- colour

def paint(text, role="fill", bold=False):
    if not state["color"]:
        return text
    th = THEMES.get(state["theme"], {})
    rgb = th.get(role)
    if not th or rgb is None:  # mono theme: bold for the strong roles, dim for the quiet ones
        code = "2" if role in ("dim", "track") else ("1" if bold or role in ("title", "accent", "fill") else "")
        return f"\x1b[{code}m{text}\x1b[0m" if code else text
    return f"\x1b[{'1;' if bold else ''}38;2;{rgb[0]};{rgb[1]};{rgb[2]}m{text}\x1b[0m"


def dim(text):
    return paint(text, "dim")


def code_sgr(token):
    """the escape codes that colour one kind of token of a code block in the current code theme ("" for no colour, an unknown token or the theme none)"""
    if not state["color"]:
        return ""
    spec = CODE_THEMES.get(state["code_theme"], {}).get(token)
    if not spec:
        return ""
    rgb = [p for p in spec if isinstance(p, int)]
    flags = "".join(p for p in spec if isinstance(p, str))
    out = "\x1b[38;2;%d;%d;%dm" % tuple(rgb) if len(rgb) == 3 else ""
    return out + ("\x1b[1m" if "b" in flags else "") + ("\x1b[2m" if "d" in flags else "") + ("\x1b[3m" if "i" in flags else "")


def _uni():
    return state["glyphs"] != "ascii"


def _classic_console():
    """True in the classic console window (conhost.exe): its font has no U+276F (the prompt arrow) and no U+21AA (the mark of a continued code line), both come out as a
    box with a question mark. Windows Terminal (also as the default terminal, which sets no WT_SESSION, so glyphs say "block" there too), VS Code and the other
    terminals are pseudo consoles with fonts that have them"""
    if os.name != "nt":
        return False
    try:
        import kt_screen
        return kt_screen.console_kind() == "conhost"
    except Exception:
        return False


def arrow():
    """the prompt arrow: ❯, the single guillemet in the classic console window, > in ASCII"""
    if state["glyphs"] == "ascii":
        return ">"
    return "›" if state.get("classic") else "❯"


# ----------------------------------------------------------------------------------------------- text blocks

def rule(w=None):
    return dim(("─" if _uni() else "-") * (w or min(width(80, 80), 64)))


def section(title):
    return "\n  " + paint(title, "title", bold=True)


def kv(label, text, indent=2, label_w=9, w=None):
    """`label  text` with the text wrapped under itself; returns a list of lines"""
    w = w or width(100, 100)
    pad = " " * (indent + label_w + 1)
    chunks = textwrap.wrap(text, max(30, w - len(pad) - 1)) or [""]
    return [" " * indent + dim(label.ljust(label_w)) + " " + chunks[0]] + [pad + c for c in chunks[1:]]


def hint(text, indent=12):
    """an advice line under a row: dim, with an arrow, wrapped"""
    arrow = "→ " if _uni() else "-> "
    pad = " " * indent
    chunks = textwrap.wrap(text, max(30, width(100, 100) - indent - 3))
    return [pad + dim((arrow if i == 0 else "  ") + c) for i, c in enumerate(chunks)]


def status(kind, label, text, advice=None):
    """one check row: ok / warn / bad / info, an optional dim hint line below; returns the lines"""
    marks = {"ok": ("✓", "[ok]  "), "warn": ("!", "[warn]"), "bad": ("✗", "[FAIL]"), "info": ("→", "[->]  ")}
    role = {"ok": "ok", "warn": "warn", "bad": "bad", "info": "accent"}[kind]
    m = marks[kind][0] if _uni() else marks[kind][1]
    lines = [f"  {paint(m, role, bold=True)} {paint(label.ljust(8), 'title')} {text}"]
    if advice:
        lines += hint(advice, indent=13 if _uni() else 18)
    return lines


# ----------------------------------------------------------------------------------------------- bars and charts

def _clamp(v, lo=0.0, hi=1.0):
    return max(lo, min(hi, v))


BLOCK_STEPS = " ▏▎▍▌▋▊▉█"


def _cells(frac, w):
    """a high-contrast block bar in 1/8-cell steps (█ filled + ░ track): (char, role) per cell"""
    eighths = int(round(_clamp(frac) * w * 8))
    full, rem = divmod(eighths, 8)
    cells = []
    for i in range(w):
        if i < full:
            cells.append(("█", "fill"))
        elif i == full and rem:
            cells.append((BLOCK_STEPS[rem], "fill"))
        else:
            cells.append(("░", "track"))
    return cells


def _render(cells):
    out, run, role = [], "", None
    for ch, r in cells:
        if r != role and run:
            out.append(paint(run, role))
            run = ""
        role = r
        run += ch
    if run:
        out.append(paint(run, role))
    return "".join(out)


def bar(frac, w=24, role="fill"):
    """a crisp block bar: filled part in `role` (1/8-cell steps), empty track in dim shade"""
    if not _uni():
        n = int(round(_clamp(frac) * w))
        return "[" + paint("#" * n, role) + paint("-" * (w - n), "track") + "]"
    return _render([(ch, role if r == "fill" else r) for ch, r in _cells(frac, w)])


def _resample(vals, n):
    vals = list(vals)[-n:]
    return [None] * (n - len(vals)) + vals


def spark(vals, w=20, lo=None, hi=None, role="fill"):
    """the last `w` values as a sparkline (None = empty cell)"""
    cells = _resample(vals, w)
    real = [v for v in cells if v is not None]
    if not real:
        return " " * w
    lo = min(real) if lo is None else lo
    hi = max(real) if hi is None else hi
    span = (hi - lo) or 1.0
    chars = LEVELS if _uni() else LEVELS_ASCII
    return paint("".join(" " if v is None else chars[int(_clamp((v - lo) / span) * (len(chars) - 1) + 0.5)] for v in cells), role)


def split_bar(parts, w=48, unit="", suffix="", fmt="g"):
    """one thin bar cut into coloured parts from (label, value, role), and a legend with a dot per part; returns [bar, legend]"""
    total = sum(v for _, v, _ in parts) or 1.0
    ch = "━" if _uni() else "="
    segs, used, acc = [], 0, 0.0
    for _, v, role in parts:
        acc += v
        end = int(round(acc / total * w))
        segs.append(paint(ch * max(0, end - used), role))
        used = end
    dot = "●" if _uni() else "*"
    legend = "   ".join(paint(dot, role) + f" {lab} {format(v, fmt)}" for lab, v, role in parts)
    return ["".join(segs), legend + dim(f"   {format(total, fmt)}{unit}{suffix}")]


# ----------------------------------------------------------------------------------------------- the dino

# letters: G body, D darker (back spikes, mouth line, arm, closed eye), L lighter (belly), W white (eye, teeth), K pupil, . nothing
# A T-rex standing upright: the head and the neck up, the body in the middle with the spikes on its back and the light belly, the tail pointing left, two legs. Filled, mixed
# colours (no empty pixels inside), the look of the first dino but on its feet.
DINO_BODY = [
    "......GGGGGGG.",
    ".....GGGGGGGGG",
    ".....GWWGGGGGG",
    ".....GWKGGGGGG",
    ".....GGGGGGGGG",
    ".....GGGDDDDDD",
    "......GGWGGWG.",
    ".....GGGGGGD..",
    "..D.DGGGGGGGD.",
    ".DGDGGGLLLLG..",
    "GGGGGGGLLLLG..",
    ".GGGGGGGLLG...",
]
DINO_LEGS = {  # the last two pixel rows: standing, right foot up, left foot up
    "stand": ["....GGG.GGG...", "...GGGG.GGGG.."],
    "a": ["....GGG.GGG...", "...GGGG......."],
    "b": ["....GGG.GGG...", "........GGGG.."],
}
DINO_MINI = [
    "....GGGGGG",
    "....GWKGGG",
    "....GGGGGG",
    "....GGDDDD",
    "..D.GGGGG.",
    ".DGGGLLLGD",
    "GGGGGGLLG.",
    ".DDGGGLLG.",
]
MINI_LEGS = {
    "stand": ["...GG..GG.", "..GGG..GGG"],
    "a": ["...GG..GG.", "..GGG....."],
    "b": ["...GG..GG.", ".......GGG"],
}

DINO_W, DINO_H = 14, 7  # text cells of the big dino without headroom (14 pixel rows)
MINI_W, MINI_H = 10, 5  # the small one: 10 pixel rows
HOP = [(1, "stand"), (2, "a"), (3, "b"), (4, "a"), (4, "b"), (3, "a"), (2, "b"), (1, "a"), (0, "stand")]  # (pixels up, legs) per frame of a hop
RUN = ["a", "b"]
WALK = ["a", "stand", "b", "stand"]  # a walk: two strides with the passing pose between them
WAG = ["up", None, "down", None]     # the tip of the tail: up, level, down, level
# the tail points left, its tip (one pixel) moves one pixel row: (pixel row, column, new pixel) per size and direction
TAILS = {
    "big": {"up": [(9, 0, "G"), (10, 0, ".")], "down": [(10, 0, "."), (11, 0, "G")]},
    "mini": {"up": [(5, 0, "G"), (6, 0, ".")], "down": [(6, 0, "."), (7, 0, "G")]},
}
# the banner: the dino walks with its tail swinging, blinks, then wags its tail and stands: (legs, tail, blink) per frame, ending in the rest pose
BANNER_ANIM = [("a", "up", False), ("stand", None, False), ("b", "down", False), ("stand", None, True), ("a", "up", True), ("stand", None, False), ("b", "down", False),
               ("stand", None, False), ("stand", "up", False), ("stand", None, False), ("stand", "down", False), ("stand", None, False)]


def _palette():
    th = THEMES.get(state["theme"], {})
    g = th.get("accent") or (200, 200, 200)

    def mix(c, k, to):
        return tuple(int(c[i] * k + to[i] * (1 - k)) for i in range(3))
    return {"G": g, "D": mix(g, 0.52, (0, 0, 0)), "L": mix(g, 0.35, (255, 255, 255)), "W": (250, 250, 250), "K": (20, 24, 30)}


def _px_lines(rows):
    """pixel rows -> text lines, two pixel rows per text row (half blocks, each cell has a top and a bottom colour)"""
    w = max(len(r) for r in rows)
    rows = [r.ljust(w, ".") for r in rows]
    if len(rows) % 2:
        rows.append("." * w)
    pal = _palette() if state["color"] else None
    out = []
    for i in range(0, len(rows), 2):
        line = ""
        for t, b in zip(rows[i], rows[i + 1]):
            if pal is None:  # no colour: a silhouette, the pupil is a hole
                tt, bb = t in "GDLW", b in "GDLW"
                line += {(True, True): "█", (True, False): "▀", (False, True): "▄", (False, False): " "}[(tt, bb)]
                continue
            ct, cb = pal.get(t), pal.get(b)
            if ct is None and cb is None:
                line += " "
            elif cb is None:
                line += "\x1b[38;2;%d;%d;%dm▀\x1b[0m" % ct
            elif ct is None:
                line += "\x1b[38;2;%d;%d;%dm▄\x1b[0m" % cb
            elif ct == cb:
                line += "\x1b[38;2;%d;%d;%dm█\x1b[0m" % ct
            else:
                line += "\x1b[38;2;%d;%d;%d;48;2;%d;%d;%dm▀\x1b[0m" % (ct + cb)
        out.append(line)
    return out


def sprite_rows(size="big", legs="stand", blink=False, tail=None):
    """the pixel rows (letters) of one pose: legs "stand" / "a" / "b", eyes closed, tail tip None (level) / "up" / "down" """
    if size == "mini":
        rows = list(DINO_MINI) + list(MINI_LEGS[legs])
        if blink:  # the eye closes: a dark lid line instead of the white and the pupil
            rows[1] = rows[1][:5] + "DD" + rows[1][7:]
    else:
        body = list(DINO_BODY)
        if blink:
            body[2] = body[2][:6] + "GG" + body[2][8:]
            body[3] = body[3][:6] + "DD" + body[3][8:]
        rows = [r.ljust(DINO_W, ".")[:DINO_W] for r in body + DINO_LEGS[legs]]
    for r, c, px in TAILS[size].get(tail, ()):
        rows[r] = rows[r][:c] + px + rows[r][c + 1:]
    return rows


def dino(size="big", legs="stand", lift=0, blink=False, headroom=0, tail=None):
    """the dino as text lines (coloured when colour is on). lift = pixels above the ground; the canvas gets `headroom` pixels of space on top"""
    rows = sprite_rows(size, legs, blink, tail)
    if size == "mini":
        return _px_lines(rows)
    blank = "." * DINO_W
    return _px_lines([blank] * (headroom - lift) + rows + [blank] * lift)


MAKER = "BlazeWorkshop"

DINO_ANSI_LINES = [
    "      \u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;250;250;250m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;20;24;30m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u2584\u001b[0m ",
    "      \u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m ",
    "      \u001b[38;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;57;109;67m\u001b[48;2;250;250;250m\u2580\u001b[0m\u001b[38;2;57;109;67m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;57;109;67m\u001b[48;2;250;250;250m\u2580\u001b[0m\u001b[38;2;57;109;67m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;57;109;67m\u2580\u001b[0m ",
    "     \u001b[38;2;111;211;130m\u2584\u001b[0m\u001b[38;2;111;211;130m\u2584\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;57;109;67m\u2584\u001b[0m  ",
    " \u001b[38;2;57;109;67m\u2584\u001b[0m\u001b[38;2;57;109;67m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;57;109;67m\u2584\u001b[0m\u001b[38;2;57;109;67m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;204;239;211m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;204;239;211m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;204;239;211m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;57;109;67m\u2580\u001b[0m ",
    "\u001b[38;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;204;239;211m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;204;239;211m\u2580\u001b[0m\u001b[38;2;204;239;211m\u2580\u001b[0m\u001b[38;2;204;239;211m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u001b[48;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u2580\u001b[0m  ",
    "    \u001b[38;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u2580\u001b[0m  \u001b[38;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u2580\u001b[0m\u001b[38;2;111;211;130m\u2580\u001b[0m  ",
]


# Exact decoded 14x14 pixel grid of DINO_ANSI_LINES for the zero-flicker launch fire breath (12 frames, same count as BANNER_ANIM)
_FIRE_PAL = {
    "G": (111, 211, 130), "D": (57, 109, 67), "L": (204, 239, 211), "W": (250, 250, 250), "K": (20, 24, 30),
    "I": (255, 250, 220), "Y": (253, 224, 71), "O": (249, 115, 22), "R": (220, 38, 38), "S": (125, 134, 146), "s": (74, 82, 92),
}
_DINO_CLOSED_PX = (
    "......GGGGGG..", "......GWKGGGG.", "......GGGGGGG.", "......GGGGGGG.", "......GGDDDDD.", ".......GWGWG..", ".......GGGG...",
    ".....GGGGGGD..", "..D.DGGGGGGGD.", ".DGDGGGLLLGG..", "GGGGGGLLLLGG..", ".....GG..GG...", "....GGG..GGG..", "..............",
)
_DINO_OPEN_PX = (
    "......GGGGGG..", "......GWKGGGG.", "......GGGGGGG.", "......GGGGGGG.", "......GWGWGDD.", ".......G.RIIO.", ".......GGGG...",
    ".....GGGGGGD..", "..D.DGGGGGGGD.", ".DGDGGGLLLGG..", "GGGGGGLLLLGG..", ".....GG..GG...", "....GGG..GGG..", "..............",
)
_FIRE_SEQ = (
    (False, False, {}),
    (False, True,  {}),
    (True,  False, {4: ".O..", 5: "IIYO", 6: ".R.."}),
    (True,  False, {3: "...R..", 4: ".OYO..", 5: "IIIYOR", 6: ".OOR.."}),
    (True,  False, {2: "......R..", 3: "...O.OR..", 4: ".OYYYYOR.", 5: "IIIYYYORR", 6: ".OOOR.R.."}),
    (True,  False, {2: "........R..R", 3: "...O.OYO..R.", 4: ".OYYYYYOOR..", 5: "IIIYYYYYOORR", 6: ".OOYYOOR.R..", 7: "....R...R..."}),
    (True,  False, {1: "..........R.", 2: "......R.OR..", 3: "..OYOYYO.R..", 4: ".OYYYOOR.R..", 5: "IIYYOORR..R.", 6: ".OOR..R....."}),
    (True,  False, {1: "...........s", 2: ".......S..R.", 3: "....O.YO.R..", 4: "..OYYOOR....", 5: ".IYOOR..R...", 6: "..R..R......"}),
    (False, False, {1: "...........s", 2: "........s...", 3: ".....R..S.R.", 4: "...s..O.....", 5: ".S..R......."}),
    (False, False, {2: "........s..s", 3: ".....s..S...", 4: "..S..s......", 5: "s..........."}),
    (False, True,  {2: ".........s.."}),
    (False, False, {}),
)


def _ansi_to_cells(s):
    cells, sgr, i = [], "", 0
    while i < len(s):
        if s[i] == "\x1b":
            j = s.find("m", i)
            if j < 0:
                break
            code = s[i:j + 1]
            sgr = "" if code == "\x1b[0m" else (sgr + code)
            i = j + 1
        else:
            cells.append((s[i], sgr))
            i += 1
    return cells


def _fire_banner_frame(side_lines, is_open, blink, flame, text_start=18):
    w = 28
    base = _DINO_OPEN_PX if is_open else _DINO_CLOSED_PX
    rows = [r.ljust(w, ".") for r in base]
    if blink:
        rows[1] = rows[1][:7] + "DD" + rows[1][9:]
    if flame:
        out_r = []
        for ri, row in enumerate(rows):
            fl = flame.get(ri, "")
            if not fl:
                out_r.append(row)
                continue
            lst = list(row)
            for ci, ch in enumerate(fl):
                tx = 12 + ci
                if 0 <= tx < w and ch != ".":
                    lst[tx] = ch
            out_r.append("".join(lst))
        rows = out_r
    out = []
    for ri in range(0, 14, 2):
        pt_row, pb_row = rows[ri], rows[ri + 1]
        tcells = _ansi_to_cells(side_lines[ri // 2]) if ri // 2 < len(side_lines) else []
        cw = max(1 + len(pt_row), text_start + len(tcells))
        line, last_sgr = [], ""
        for x in range(cw):
            pt = pt_row[x - 1] if 1 <= x < 1 + len(pt_row) else "."
            pb = pb_row[x - 1] if 1 <= x < 1 + len(pb_row) else "."
            ct, cb = _FIRE_PAL.get(pt), _FIRE_PAL.get(pb)
            if ct is not None or cb is not None:
                if cb is None:
                    sgr, ch = "\x1b[38;2;%d;%d;%dm" % ct, "▀"
                elif ct is None:
                    sgr, ch = "\x1b[38;2;%d;%d;%dm" % cb, "▄"
                elif ct == cb:
                    sgr, ch = "\x1b[38;2;%d;%d;%dm" % ct, "█"
                else:
                    sgr, ch = "\x1b[38;2;%d;%d;%d;48;2;%d;%d;%dm" % (ct + cb), "▀"
            elif text_start <= x < text_start + len(tcells):
                ch, sgr = tcells[x - text_start]
            else:
                ch, sgr = " ", ""
            if sgr != last_sgr:
                line.append(("\x1b[0m" + sgr) if last_sgr else sgr)
                last_sgr = sgr
            line.append(ch)
        if last_sgr:
            line.append("\x1b[0m")
        out.append("".join(line))
    return out


def _banner_side(version, lines, art_len, about=True):
    side = [title_line(version)] + list(lines or [])[:2]
    if about:
        extra = about_lines(big=(art_len >= 7))
        side += [""] * max(1, art_len - len(extra) - len(side)) + extra
    side += [""] * (art_len - len(side))
    return side


def about_lines(big=False):
    """who made KineT-rex. A terminal has one font, so the look is made of weight, slant and colour: the maker's line in italic with a thin rule before it and the name in
    the dino's green"""
    uni = _uni()
    it = "\x1b[3m" if state["color"] else ""
    maker = dim(("── " if uni else "-- ")) + paint(f"{it}created by ", "dim") + paint(f"{it}{MAKER}", "accent", bold=True)
    if big:
        return [
            dim("Runs large Mixture-of-Experts models"),
            dim("on small devices at the fastest possible speed."),
            maker,
        ]
    return [maker]


def title_line(version):
    """'KineT-rex' in a contrasting box with ink, then the version"""
    if not state["color"]:
        return f"KineT-rex {version}"
    rgb = THEMES.get(state["theme"], {}).get("fill")
    if rgb:
        lum = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]
        ink = (250, 250, 250) if lum < 128 else (12, 12, 12)
        box = "\x1b[1;38;2;%d;%d;%d;48;2;%d;%d;%dm" % (ink + tuple(rgb))
    else:
        box = "\x1b[1;7m"
    return f"{box} KineT-rex \x1b[0m" + paint(version, "title", bold=True)


def banner_lines(version="v1.0.0", lines=None, legs="stand", blink=False, tail=None, about=True, size="big"):
    """the dino with the name and up to two lines of facts next to its head (Claude Code style), and under them, beside its body, who made it"""
    side = [title_line(version)] + list(lines or [])[:2]
    if size == "big" and _uni() and state["color"]:
        art = list(DINO_ANSI_LINES)
    else:
        art = dino(size, legs, blink=blink, tail=tail)
    if about:
        extra = about_lines(big=(len(art) >= 7))
        side += [""] * max(1, len(art) - len(extra) - len(side)) + extra  # the maker's line on the last row of the body, an empty row (at least) between it and the facts
    side += [""] * (len(art) - len(side))
    return [" " + a + "   " + s for a, s in zip(art, side)]


start_banner = None  # what the banner of `kinetrex chat` says ({"version", "first", "facts", "ctx"}), kept so the chat can draw it again (fullscreen start, /clear)


def banner_frames(version="v1.0.0", lines=None, animate=True, size="big"):
    """the banner as frames, each a list of rows: on color terminals the dino breathes fire across the banner with zero gap (ending in the exact rest pose);
    a single row of text where the dino is off (no unicode, --panel banner=off)"""
    lines = list(lines or [])
    if not panel("banner") or not _uni():
        return [[paint("KineT-rex", "accent", bold=True) + dim(f" {version}" + "".join((" · " if _uni() else " - ") + l for l in lines))]]
    if animate and state["anim"] == "on":
        if size == "big" and state["color"]:
            side = _banner_side(version, lines, DINO_H)
            frames = [_fire_banner_frame(side, is_open, blink, flame) for is_open, blink, flame in _FIRE_SEQ[:-1]]
            frames.append(banner_lines(version, lines, size=size))
            return frames
        return [banner_lines(version, lines, legs, blink, tail, size=size) for legs, tail, blink in BANNER_ANIM]
    return [banner_lines(version, lines, size=size)]


def show_banner(version="v1.0.0", lines=None, animate=True, size="big"):
    """print the banner; on a color terminal the dino breathes fire across the banner (zero flicker via synchronized output, ending on the exact rest pose).
    Returns the lines it printed"""
    lines = list(lines or [])
    h = DINO_H if size == "big" else MINI_H
    if not panel("banner") or not _uni():
        print(paint("KineT-rex", "accent", bold=True) + dim(f" {version}" + "".join((" · " if _uni() else " - ") + l for l in lines)))
        return 1
    if animate and state["anim"] == "on":
        frames = banner_frames(version, lines, animate=True, size=size)
        is_fire = (size == "big" and state["color"])
        out = sys.stdout
        out.write("\x1b[?25l")
        try:
            for i, frame in enumerate(frames):
                prefix = "\x1b[?2026h" + (f"\x1b[{h}A" if i else "")
                out.write(prefix + "\n".join("\r" + l + "\x1b[K" for l in frame) + "\n\x1b[?2026l")
                out.flush()
                time.sleep((0.072 if 2 <= i <= 8 else 0.11) if is_fire else 0.085)
        finally:
            out.write("\x1b[?25h")
            out.flush()
        return h
    print("\n".join(banner_lines(version, lines, size=size)))
    return h


# ----------------------------------------------------------------------------------------------- outer wordmark (no dino)

WORDMARK_LINES = (
    r"    __ __ _            ______                      ",
    r"   / //_/(_)___  ___  /_  __/       ________  _  __",
    r"  / ,<  / / __ \/ _ \  / /  ______ / ___/ _ \| |/_/",
    r" / /| |/ / / / /  __/ / /  /_____// /  /  __/>  <  ",
    r"/_/ |_/_/_/ /_/\___/ /_/         /_/   \___/_/|_|  ",
)


def wordmark_lines():
    """the clean slanted ASCII 'KineT-rex' wordmark for outer screens (home); no dino, no tagline dialog"""
    return [paint(line, "accent", bold=True) for line in WORDMARK_LINES]


def header_lines(version="v1.0.0", what=None, facts=None, wordmark=False):
    """compact outer header without the dino or tagline dialog: optional ASCII wordmark + one clean title/facts line"""
    sep = " · " if _uni() else " | "
    meta = [x for x in ([what] if what else []) + list(facts or []) if x]
    title = paint("KineT-rex", "accent", bold=True) + " " + dim(version)
    line = title + (dim(sep) + paint(meta[0], "title") if meta else "") + (dim(sep + sep.join(meta[1:])) if len(meta) > 1 else "")
    if wordmark and panel("banner") and width(80, 120) >= 56:
        return ["  " + l for l in wordmark_lines()] + ["", "  " + line]
    return ["  " + line]


def show_header(version="v1.0.0", what=None, facts=None, wordmark=False):
    """print the compact outer header (no dino, no tagline dialog). Returns the lines printed."""
    rows = header_lines(version, what=what, facts=facts, wordmark=wordmark)
    for r in rows:
        print(r)
    return len(rows)


# ----------------------------------------------------------------------------------------------- waits

DOTS = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"  # the quiet spinner of the chat while a long prompt is read
SPIN_FRAMES = {"braille": DOTS, "block": "▖▘▝▗", "ascii": "|/-\\"}
WORK_VERBS = ("Roaring", "Hunting", "Stomping", "Stalking", "Prowling", "Charging", "Rumbling", "Thundering", "Sniffing out tokens", "Chasing the answer",
              "Tail-whipping", "Digging for fossils", "Hatching an answer", "Raaawwrrr")


class Working:
    """the line of the chat while the model works and nothing of its answer is on the screen yet: '<spinner> Roaring… 12s · 140 tokens'.
      dino   a verb that changes every ~2.5 s (at random, never the same one twice in a row) and a light that slides over it, the spinner, the seconds, the tokens
      plain  the spinner, 'generating…', the seconds, the tokens
      off    a still 'generating…' (so is every kind without animation: --no-anim, a console that cannot redraw)
    tokens: the engine's own count of what it did for this answer (prompt tokens read, then tokens generated), None while it has said nothing. text(now) is the
    line at that moment, styled; the caller draws it at most FPS times a second"""

    FPS = 10
    EVERY = 2.5

    def __init__(self, kind="dino", t0=None, rnd=None, label=None):
        self.kind = kind if (state["anim"] == "on" and kind in ("dino", "plain")) else "off"
        self.t0 = time.perf_counter() if t0 is None else t0
        self.rnd = rnd or random.Random()
        self.verb, self.t_verb = self.rnd.choice(WORK_VERBS), self.t0
        self.tokens = None
        self._label = label  # a fixed word instead of the verbs ("Loading the model")
        self.note, self.width, self.ver = None, None, 0  # the last words of the thinking that is folded away (set_note), the width of the window, and a count of the changes (a still line is drawn again when it changes)

    @property
    def label(self):
        return self._label

    @label.setter
    def label(self, text):
        if text != self._label:  # (a still line is drawn again for the new word)
            self._label, self.ver = text, self.ver + 1

    def set_note(self, note, width):
        """the text the model is thinking (folded away): its last words stand at the end of the line while there is room for them; None takes them away"""
        if note != self.note:
            self.note, self.ver = note, self.ver + 1
        self.width = width

    def verb_at(self, now):
        """the verb shown at `now`: a new one (another one) every EVERY seconds"""
        while now - self.t_verb >= self.EVERY:
            self.verb = self.rnd.choice([v for v in WORK_VERBS if v != self.verb])
            self.t_verb += self.EVERY
        return self.verb

    def shimmer(self, word, t):
        """the word in the quiet colour, with a light that slides over it from left to right (14 cells a second, then a short pause)"""
        th = THEMES.get(state["theme"]) or {}
        if not state["color"] or "dim" not in th:
            return word
        base, hi = th["dim"], th["title"]
        pos = (t * 14) % (len(word) + 8) - 3
        out = []
        for i, ch in enumerate(word):
            k = max(0.0, 1.0 - abs(i - pos) / 3.0)
            out.append("\x1b[38;2;%d;%d;%dm%s" % (*(round(b + (h - b) * k) for b, h in zip(base, hi)), ch))
        return "".join(out) + "\x1b[0m"

    def text(self, now):
        line = self._line(now)
        if not self.note or not self.width:
            return line
        room = self.width - 3 - vlen(line) - 3  # (the bar's margin, and " · " between)
        if room < 12:
            return line
        words = " ".join(self.note.split())
        if len(words) > room:
            ell = "…" if state["glyphs"] != "ascii" else "..."
            words = ell + words[len(words) - room + len(ell):]
        return line + dim(" · ") + ("\x1b[3m" if state["color"] else "") + dim(words)

    def _line(self, now):
        dots = "…" if state["glyphs"] != "ascii" else "..."
        if self.kind == "off":
            return dim((self.label or "generating") + dots)
        tail = f" {max(0, int(now - self.t0))}s" + (f" · {self.tokens} tokens" if self.tokens else "")
        frames = SPIN_FRAMES.get(state["glyphs"], SPIN_FRAMES["ascii"])
        sp = paint(frames[int((now - self.t0) * self.FPS) % len(frames)], "accent")
        if self.kind == "plain":
            return f"{sp} {dim((self.label or 'generating') + dots + tail)}"
        if self.label:
            return f"{sp} {self.shimmer(self.label + dots, now - self.t0)}{dim(tail)}"
        verb = self.verb_at(now)
        return f"{sp} {self.shimmer(verb + dots, now - self.t_verb)}{dim(tail)}"


class Wait:
    """`with Wait("loading the model", "the first start reads the weights from the SSD"):` one quiet line with a spinner and the seconds while the block runs
    (the dino stays in the banner above, there is no second one); a plain line when the animation is off"""

    def __init__(self, label, detail=""):
        self.label, self.detail = label, detail
        self.stop = threading.Event()
        self.thread = None
        self.t0 = 0.0
        self.on = state["anim"] == "on" and _uni()

    def seconds(self):
        return time.time() - self.t0

    def __enter__(self):
        self.t0 = time.time()
        if not self.on:
            print(f"  {self.label} ...", flush=True)
            return self
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()
        return self

    def _run(self):
        out = sys.stdout
        out.write("\x1b[?25l")
        i = 0
        while not self.stop.wait(0.1):
            line = f"  {paint(DOTS[i % len(DOTS)], 'accent')} {paint(self.label, 'title')}  {dim(f'{self.seconds():.0f} s')}"
            if self.detail:
                line += "   " + dim(self.detail)
            out.write("\r" + line + "\x1b[K")
            out.flush()
            i += 1

    def __exit__(self, *exc):
        if self.thread:
            self.stop.set()
            self.thread.join()
            sys.stdout.write("\r\x1b[K\x1b[?25h")
            sys.stdout.flush()
        return False


def progress_line(label, done, total, rate_bps=None, extra=""):
    """one download line (for \\r updates): label, bar, percent, sizes, speed and ETA, clamped to terminal width so it never wraps"""
    cols = shutil.get_terminal_size((100, 24)).columns
    frac = done / total if total else 0.0
    sep = " · " if _uni() else " | "
    eta = ""
    if rate_bps and rate_bps > 0 and total > done:
        s = int((total - done) / rate_bps)
        eta = sep + (f"ETA {s // 3600}h{(s % 3600) // 60:02d}m" if s >= 3600 else (f"ETA {s // 60}m{s % 60:02d}s" if s >= 60 else f"ETA {s}s"))
    speed = f"{rate_bps / 1e6:.0f} MB/s" if rate_bps else ""
    name_w = min(26, max(10, cols - 62))
    bar_w = 10 if cols < 60 else (14 if cols < 105 else 24)
    head = f"  {label[:name_w]:{name_w}} {bar(frac, bar_w)} {frac * 100:3.0f}%  {done / 1e9:.1f}/{total / 1e9:.1f} GB"
    room = max(0, cols - 1 - vlen(head) - 2)
    tail_txt = (speed + eta + extra)[:room]
    tail = ("  " + dim(tail_txt)) if tail_txt else ""
    return head + tail + ("\x1b[K" if state["color"] else "")


# ----------------------------------------------------------------------------------------------- the home screen (the dino that hops)

_SGR_MOUSE = re.compile(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])")


class Home:
    """raw console for the home screen: the alternate screen, mouse reporting, keys and left clicks. Everything is put back by close(), which runs on
    exit, on an error, on Ctrl+C and from atexit; Windows only (a terminal that does not report the mouse still has the space bar)"""

    def __init__(self):
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.k32 = ctypes.windll.kernel32
        self.k32.GetStdHandle.restype = ctypes.c_void_p
        self.hin = ctypes.c_void_p(self.k32.GetStdHandle(-10))
        self.hout = ctypes.c_void_p(self.k32.GetStdHandle(-11))
        self.saved = None
        self.open = False
        self.buf = ""
        self.left_down = False
        self.last_click = 0.0

        class COORD(ctypes.Structure):
            _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

        class KEY(ctypes.Structure):
            _fields_ = [("down", wintypes.BOOL), ("repeat", wintypes.WORD), ("vk", wintypes.WORD), ("scan", wintypes.WORD), ("ch", ctypes.c_wchar), ("ctrl", wintypes.DWORD)]

        class MOUSE(ctypes.Structure):
            _fields_ = [("pos", COORD), ("buttons", wintypes.DWORD), ("ctrl", wintypes.DWORD), ("flags", wintypes.DWORD)]

        class EVENT(ctypes.Union):
            _fields_ = [("key", KEY), ("mouse", MOUSE), ("pad", ctypes.c_byte * 16)]

        class RECORD(ctypes.Structure):
            _fields_ = [("kind", wintypes.WORD), ("ev", EVENT)]

        class SMALL_RECT(ctypes.Structure):
            _fields_ = [("Left", ctypes.c_short), ("Top", ctypes.c_short), ("Right", ctypes.c_short), ("Bottom", ctypes.c_short)]

        class CSBI(ctypes.Structure):
            _fields_ = [("size", COORD), ("cursor", COORD), ("attr", wintypes.WORD), ("window", SMALL_RECT), ("maxsize", COORD)]
        self.RECORD, self.CSBI = RECORD, CSBI

    def __enter__(self):
        mode = self.wt.DWORD()
        if not self.k32.GetConsoleMode(self.hin, self.ct.byref(mode)):
            raise OSError("no console input")
        self.saved = mode.value
        # mouse input + extended flags on; line input, echo and quick edit (it swallows the mouse) off; Ctrl+C keeps working
        self.k32.SetConsoleMode(self.hin, (mode.value | 0x0010 | 0x0080) & ~(0x0002 | 0x0004 | 0x0040))
        self.open = True
        atexit.register(self.close)
        self.write("\x1b[?1049h\x1b[?25l\x1b[?1000h\x1b[?1006h\x1b[2J")
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def close(self):
        if not self.open:
            return
        self.open = False
        try:
            # every mouse mode off, whatever was on, then the cursor and the normal screen back
            self.write("\x1b[0m\x1b[?1006l\x1b[?1015l\x1b[?1005l\x1b[?1003l\x1b[?1002l\x1b[?1000l\x1b[?25h\x1b[?1049l")
        finally:
            if self.saved is not None:
                self.k32.SetConsoleMode(self.hin, self.saved)

    @staticmethod
    def write(s):
        sys.stdout.write(s)
        sys.stdout.flush()

    def origin(self):
        info = self.CSBI()
        if self.k32.GetConsoleScreenBufferInfo(self.hout, self.ct.byref(info)):
            return info.window.Left, info.window.Top
        return 0, 0

    def events(self, timeout):
        """wait up to `timeout` seconds; returns [("key", char) | ("click", col, row)] with 0-based screen cells"""
        out = []
        if self.k32.WaitForSingleObject(self.hin, int(timeout * 1000)) != 0:
            if self.buf == "\x1b":  # a lone escape key
                self.buf = ""
                out.append(("key", "esc"))
            return out
        n = self.wt.DWORD()
        self.k32.GetNumberOfConsoleInputEvents(self.hin, self.ct.byref(n))
        if not n.value:
            return out
        recs = (self.RECORD * min(n.value, 64))()
        got = self.wt.DWORD()
        if not self.k32.ReadConsoleInputW(self.hin, recs, len(recs), self.ct.byref(got)):
            return out
        ox, oy = self.origin()
        for r in recs[:got.value]:
            if r.kind == 1 and r.ev.key.down:  # KEY_EVENT: characters, including the escape sequences of a terminal that sends the mouse as text
                ch = r.ev.key.ch
                if ch == "\x03":
                    raise KeyboardInterrupt
                if ch and ch != "\x00":
                    self.buf += ch
            elif r.kind == 2:  # MOUSE_EVENT of a console that reports the mouse itself
                m = r.ev.mouse
                pressed = bool(m.buttons & 1)
                if m.flags == 0 and pressed and not self.left_down:
                    out.append(("click", m.pos.X - ox, m.pos.Y - oy))
                if m.flags == 0:
                    self.left_down = pressed
        return self._parse(out)

    def _parse(self, out):
        while self.buf:
            m = _SGR_MOUSE.match(self.buf)
            if m:
                b, x, y, kind = int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4)
                if kind == "M" and b == 0:
                    out.append(("click", x - 1, y - 1))
                self.buf = self.buf[m.end():]
            elif self.buf[0] == "\x1b":
                if len(self.buf) >= 2 and not (self.buf[1] == "[" and len(self.buf) < 24):
                    out.append(("key", "esc"))
                    self.buf = self.buf[1:]
                else:
                    break  # an escape sequence that is still arriving
            else:
                out.append(("key", "enter" if self.buf[0] == "\r" else self.buf[0].lower()))
                self.buf = self.buf[1:]
        keep, now = [], time.time()
        for e in out:  # the same click can arrive twice (as a record and as text)
            if e[0] == "click":
                if now - self.last_click < 0.15:
                    continue
                self.last_click = now
            keep.append(e)
        return keep


def home(info, menu, footer=""):
    """the start screen: clean KineT-rex ASCII wordmark (no dino, no tagline dialog), short info lines and a key menu.
    Returns the key chosen, "" for quit, None when it cannot run here (not a console, plain mode, a terminal that is too small)"""
    if os.name != "nt" or state["mode"] == "plain" or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return None
    cols, rows = shutil.get_terminal_size()
    wm = wordmark_lines()
    top, left = 2, 3
    need_h = top + len(wm) + 1 + len(info) + 2 + len(menu) + 3
    if cols < 58 or rows < need_h:
        return None
    with Home() as con:
        for i, line in enumerate(wm):
            con.write(f"\x1b[{top + i};{left}H" + line)
        iy = top + len(wm) + 1
        for i, line in enumerate(info):
            con.write(f"\x1b[{iy + i};{left}H" + (paint(line, "title", bold=True) if i == 0 else dim(line)))
        my = iy + len(info) + 1
        con.write(f"\x1b[{my};{left}H" + rule(min(cols - left - 2, 56)))
        for i, (key, name, text) in enumerate(menu):
            con.write(f"\x1b[{my + 1 + i};{left}H" + paint(key, "accent", bold=True) + "  " + paint(name.ljust(9), "title") + dim(text))
        foot = footer or "press a key above · q quits"
        con.write(f"\x1b[{my + len(menu) + 2};{left}H" + dim(foot))
        try:
            keys = {k for k, _, _ in menu}
            while True:
                for ev in con.events(0.1):
                    if ev[0] == "key":
                        if ev[1] in ("q", "esc"):
                            return ""
                        if ev[1] in keys:
                            return ev[1]
        except KeyboardInterrupt:
            return ""


# ----------------------------------------------------------------------------------------------- the terminal check

def terminal_check(version="v1.0.0"):
    """kinetrex ui-test: the dino moves in the banner, and a row of the characters the look uses, so you can see whether this terminal draws them"""
    sep = " · " if _uni() else ", "
    print()
    show_banner(version, ["your terminal" + sep + ("Windows Terminal" if os.environ.get("WT_SESSION") else "console"),
                         sep.join([f"colour {'on' if state['color'] else 'off'}", f"glyphs {state['glyphs']}", f"animation {state['anim']}"])])
    print()
    print("  " + dim("characters") + "   " + "✓ ! ✗ → ● ━━━ ▀▄█ ⠿" if _uni() else "  characters   (ascii mode: only plain characters)")
    print("  " + dim("all clear?") + "   then you are set. otherwise: kinetrex config --glyphs block   (or ascii),  --color off,  --ui plain")
    print("  " + dim("click it") + "     run kinetrex with no command: the dino hops when you click it (or press space)")
