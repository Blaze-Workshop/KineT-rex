"""Step 7 of the chat UI: code blocks while they stream. No model, no GPU. A code line that is finished is drawn once, coloured, and never touched again; only the line that is
being written is live (redrawn as it grows, coloured as far as it goes); a block without a label is plain until it is over and is looked at then; a long line wraps
under itself (its indent + 2, a dim marker) and only the last two rows of the line being written ever change; /copy gives the lines as written; line numbers are off
unless asked for; a pipe or --no-anim gets no cursor tricks and no markers.
usage: python test_chat_code.py"""
import os
import re
import sys
import threading
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kt_chat  # noqa: E402
import kt_md  # noqa: E402
import kt_screen  # noqa: E402
import kt_ui  # noqa: E402
from fake_llama import FakeLlama  # noqa: E402
from kt_console import Event  # noqa: E402
from vt_emu import VT  # noqa: E402

kt_ui.init({"mode": "full", "code_theme": "soft"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})  # soft tells every kind of token apart; the default (minimal) is checked in 6.
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))


def TC(tok):
    return tuple(kt_ui.CODE_THEMES["soft"][tok][:3])


def visible(vt):
    """how many characters of text are on the screen (blanks and the ─ of the rules above and below a code block do not count)"""
    return sum(1 for row in vt.text(strip=False) for ch in row if ch not in " ─")


class Snap:
    def __init__(self, vt):
        self.rows, self.attr, self.r, self.n = vt.text(strip=False), [list(a) for a in vt.attr], vt.r, visible(vt)


def stream(text, cols=80, rows=200, live=True, line_numbers=False, piece=1, mode="simple", margin=2, finish=True, snaps=False, hooks=None):
    """text -> (vt, snapshots, raw writes, the code_line calls). Fed in pieces of `piece` characters, the screen flushed after each; hooks = {index: function(vt)}"""
    vt = VT(cols, rows)
    raw, calls, shots = [], [], []
    scr = kt_screen.Screen(write=lambda s: (raw.append(s), vt.feed(s)), size_fn=lambda: (vt.cols, vt.rows), mode=mode)
    orig = scr.code_line
    scr.code_line = lambda text, runs, final, number=None, live=True, marker=True, start=0: (calls.append((final, live, text)), orig(text, runs, final, number, live, marker, start))[1]
    scr.set_margin(margin)
    scr.blank()
    md = kt_md.MarkdownStream(scr, line_numbers=line_numbers, live=live)
    for i in range(0, len(text), piece):
        md.feed(text[i:i + piece])
        scr.flush()
        if snaps:
            shots.append(Snap(vt))
        if hooks and i in hooks:
            hooks[i](vt)
    if finish:
        md.finish()
        scr.flush()
    return vt, shots, raw, calls


def find(vt, needle, nth=0):
    n = 0
    for r, row in enumerate(vt.text(strip=False)):
        c = row.find(needle)
        while c >= 0:
            if n == nth:
                return r, c
            n += 1
            c = row.find(needle, c + 1)
    raise AssertionError(f"{needle!r} is not on the screen")


def style_of(vt, needle, nth=0):
    """the colour (r, g, b) of the first character of `needle`, None for no colour"""
    r, c = find(vt, needle, nth)
    nums = [int(x) for x in vt.attr[r][c].split(";") if x.isdigit()]
    color, i = None, 0
    while i < len(nums):
        if nums[i] == 38 and i + 4 < len(nums) and nums[i + 1] == 2:
            color = tuple(nums[i + 2:i + 5])
            i += 4
        i += 1
    return color


def lines(vt):
    t = list(vt.text())
    while t and not t[-1].strip():
        t.pop()
    while t and not t[0].strip():
        t.pop(0)
    return t


MARK = kt_ui.state["wrap_marker"]
CONT = re.compile(r"( *)" + re.escape(MARK) + " ")


def nows(s):
    return "".join(s.split())


def block_rows(vt):
    """the rows between the rules of the first code block (the scrollback too)"""
    t = vt.scrollback + list(vt.text())
    a = next(i for i, l in enumerate(t) if l.startswith("─"))
    b = next(i for i in range(a + 1, len(t)) if t[i].startswith("─"))
    return t[a + 1:b]


def groups(rows, cont=CONT):
    """the rows of each line: a row that starts with the marker (after its indent) goes on with the line before it"""
    out = []
    for l in rows:
        if cont.match(l) and out:
            out[-1].append(l)
        else:
            out.append([l])
    return out


# ------------------------------------------------------------------------------------------------------------------------ 1. a streaming html page with <style> and <script>
STYLE = """Here is the page:

```html
<style>
  body { margin: 0; font-family: "Segoe UI", sans-serif; }
  .card > h1:hover { color: #4a90d9; padding: 12px 1.5rem !important; }
</style>
<form id="f">
  <input type="text" name="user" required>
</form>
<script>
  const form = document.getElementById("f");
  // check it
  function go(n) { return n > 3.5 ? 'big' : `small ${n}`; }
</script>
```

Done."""
body_start = STYLE.index("```html\n") + len("```html\n")
body_end = STYLE.index("\n```\n", body_start)
code_lines = STYLE[body_start:body_end].split("\n")

vt, shots, raw, calls = stream(STYLE, cols=100, snaps=True)
prev = visible(VT(100, 200))
steps = [(i, shots[i].n - (shots[i - 1].n if i else 0)) for i in range(len(shots))]
inside = [(i, d) for i, d in steps if body_start <= i < body_end and STYLE[i] not in " \n\t"]
check(f"no word burst: while the code is written one character at a time, every character appears at once (the most in one step: {max(d for _, d in inside)})",
      all(d == 1 for _, d in inside), str([(i, d) for i, d in inside if d != 1][:5]))
silent = [i for i, d in inside if d == 0]
check("no character is held back (not at the end of a word, not at a < or a quote)", not silent, str(silent[:5]))
vt3, shots3, _, _ = stream(STYLE, cols=100, piece=3, snaps=True)
d3 = [shots3[j].n - (shots3[j - 1].n if j else 0) for j in range(len(shots3)) if body_start <= 3 * j < body_end]
check(f"in pieces of 3 characters at most 3 appear per step inside the code (the most: {max(d3)})", max(d3) <= 3, str(max(d3)))

frozen_bad = []
for k in range(len(shots) - 1):
    a, b = shots[k], shots[k + 1]
    if a.rows[:a.r] != b.rows[:a.r] or a.attr[:a.r] != b.attr[:a.r]:
        frozen_bad.append(k)
check("a finished line is never touched again: the rows above the cursor are the same at every next step (characters and colours)", not frozen_bad, str(frozen_bad[:5]))
finals = [c for c in calls if c[0]]
live_calls = [c for c in calls if not c[0]]
check(f"every code line is drawn as a finished line exactly once ({len(finals)} for {len(code_lines)} lines), the live calls are only for the line being written", len(finals) == len(code_lines)
      and [c[2] for c in finals] == code_lines and all(c[1] for c in finals), f"{len(finals)} vs {len(code_lines)}")
ups = [s for s in raw if re.search(r"\x1b\[\d*A", s)]
check("a labelled block never moves the cursor up (nothing is redrawn above the line being written)", not ups, str(ups[:2]))
t_ = lines(vt)
i_ = t_.index(code_lines[0])
check("the finished screen shows the block exactly as written: every line whole, flush left, in order", t_[i_:i_ + len(code_lines)] == [l.rstrip() for l in code_lines], str(t_[i_:i_ + 3]))

# the line being written is coloured as far as it goes
cut_style = STYLE.index("color: #4a90") + len("color: #4a90")
cut_js = STYLE.index("const form = docu") + len("const form = docu")
cut_tpl = STYLE.index("`small ${n") + len("`small ${n")
v1 = stream(STYLE[:cut_style], cols=100, finish=False)[0]
check("live line inside <style>: the selector, the property and the colour of a line that is not finished are already coloured",
      style_of(v1, ".card") == TC("sel") and style_of(v1, "h1") == TC("tag") and style_of(v1, ":hover") == TC("attr") and style_of(v1, "color") == TC("prop") and style_of(v1, "#4a90") == TC("color")
      and style_of(v1, "body") == TC("tag") and style_of(v1, '"Segoe UI"') == TC("str") and style_of(v1, "margin") == TC("prop"))
v2 = stream(STYLE[:cut_js], cols=100, finish=False)[0]
check("live line inside <script>: javascript colours (the css block above it is done)", style_of(v2, "const") == TC("kw") and style_of(v2, "form =") is None and style_of(v2, "margin") == TC("prop")
      and style_of(v2, "</style>") == TC("tag") and style_of(v2, "<form") == TC("tag"))
v3 = stream(STYLE[:cut_tpl], cols=100, finish=False)[0]
check("live line inside a template literal: the string and the ${ expression", style_of(v3, "`small") == TC("str") and style_of(v3, "${") == TC("esc") and style_of(v3, "function") == TC("kw"))
check("the cursor of an unfinished block stays on the line being written (the next character goes right after the last one)", v1.r == find(v1, "color: #4a90")[0] and v1.c == find(v1, "color: #4a90")[1] + len("color: #4a90"),
      f"cursor {(v1.r, v1.c)}")
vf = stream(STYLE, cols=100)[0]
bad = [(n, want, style_of(vf, n)) for n, want in {"body": TC("tag"), "margin": TC("prop"), '"Segoe UI"': TC("str"), "sans-serif": TC("val"), ".card": TC("sel"), "#4a90d9": TC("color"), "12px": TC("num"),
                                                  "!important": TC("kw"), "<input": TC("tag"), "required": TC("attr"), "getElementById": TC("fn"), "// check it": TC("com"), "3.5": TC("num"),
                                                  "'big'": TC("str"), "${": TC("esc")}.items() if style_of(vf, n) != want]
check("the finished page: html, css and javascript each in their own colours, in one block", not bad, str(bad))

# ------------------------------------------------------------------------------------------------------------------------ 2. a block without a label
UNL = "Try:\n\n```\ndef add(a, b):\n    # sum\n    return a + b\n\nprint(add(1, 2))\n```\n\nThat prints 3."
close_at = UNL.index("\n```\n\nThat")
mid = {}
vt, _, raw, calls = stream(UNL, hooks={close_at - 1: lambda v: mid.update(vt=Snap(v), plain=[style_of(v, w) for w in ("def", "add", "# sum", "return", "print")])})
check("a block without a label is plain while it streams (no colour at all)", all(c is None for c in mid["plain"]), str(mid["plain"]))
check("... and is looked at when it is over: now it is python, coloured where it stands", style_of(vt, "def") == TC("kw") and style_of(vt, "# sum") == TC("com") and style_of(vt, "return") == TC("kw")
      and style_of(vt, "print") == TC("fn") and style_of(vt, "1") == TC("num"))
after = Snap(vt)
check("... the rows are the same as before the colouring (it is drawn in place), plus the closing rule", mid["vt"].rows[:mid["vt"].r] == after.rows[:mid["vt"].r] and any(l.startswith("─") for l in after.rows)
      and lines(vt)[-1] == "  That prints 3.", str(lines(vt)[-3:]))
vn = stream(UNL, live=False)[0]
check("with --no-anim (no live drawing) a block without a label stays plain, a labelled one is coloured", style_of(vn, "def") is None and style_of(stream(UNL.replace("```\ndef", "```python\ndef"), live=False)[0], "def") == TC("kw"))
check("the text of the screen is the same live or not", lines(vt) == lines(vn))
for name, code in {"words": "hello world\nthis is some text", "one line of python": "x = 1", "broken json": '{"a": ', "empty": ""}.items():
    v = stream(f"```\n{code}\n```")[0]
    colours = {style_of(v, w) for w in code.replace("\n", " ").split()[:3] if w}
    check(f"a block without a label that is not clearly a language stays plain ({name})", colours <= {None})
big = "```\n" + "\n".join(f"def f{i}(x):\n    return x + {i}" for i in range(40)) + "\n```\n"
vb, _, rawb, _ = stream(big, rows=24)
vb2 = stream(big, rows=24, live=False)[0]
check("a block that is taller than the screen is not redrawn after it is over (the rows that scrolled away cannot be reached): no cursor up, same text as without live",
      not [s for s in rawb if re.search(r"\x1b\[\d*A", s)] and vb.scrollback + vb.text() == vb2.scrollback + vb2.text() and style_of(vb, "def", 0) is None, "")
ups_ = [m for s in stream(UNL)[2] for m in re.findall(r"\x1b\[(\d*)A", s)]
check("a block that fits is redrawn with a single move up, by exactly its number of lines", ups_ == ["5"], str(ups_))
UNLW = "```\ndef f(x):\n    return x + " + " + ".join(f"value_{i}" for i in range(12)) + "\n```\n"
vu, _, rawu, _ = stream(UNLW, cols=40)
ups_ = [m for s in rawu for m in re.findall(r"\x1b\[(\d*)A", s)]
nu = len(block_rows(vu))
check(f"a block without a label whose lines wrap is coloured in place as well: one move up by all its {nu} rows (the other moves are the one-row ones of the live line)",
      nu > 3 and ups_[-1] == str(nu) and set(ups_[:-1]) <= {"1"} and style_of(vu, "def") == TC("kw") and style_of(vu, "return") == TC("kw"), str(ups_[-3:]))

# ------------------------------------------------------------------------------------------------------------------------ 3. a long line wraps under itself; wide characters, tabs
LONG = "x = " + " + ".join(f"value_{i}" for i in range(40))
R = kt_screen.Screen.code_rows
check("break rule: a full row ends after the last ; , space { ( in its last 20 cells", R("aaaa, bbbb, cccc", 0, 8, 6) == [(0, 6), (6, 12), (12, 16)]
      and R("foo(bar, baz)", 0, 6, 6) == [(0, 4), (4, 9), (9, 13)], str((R("aaaa, bbbb, cccc", 0, 8, 6), R("foo(bar, baz)", 0, 6, 6))))
check("break rule: with none of them in the last 20 cells the row breaks at the exact column", R("x" * 20, 0, 8, 6) == [(0, 8), (8, 14), (14, 20)] and R("a," + "x" * 40, 0, 30, 30) == [(0, 30), (30, 42)])
check("break rule: a blank that does not fit is the break and is not drawn; a wide character is never split", R("abcdefgh ij", 0, 8, 6) == [(0, 8), (9, 11)] and R("ab日c", 0, 3, 3) == [(0, 2), (2, 4)])
for cols in (40, 80):
    v = stream(f"```python\n{LONG}\n    y = {LONG}\nz = 2\n```", cols=cols)[0]
    rows = block_rows(v)
    g = groups(rows)
    back = [nows("".join(CONT.sub("", l, 1) if i else l for i, l in enumerate(x))) for x in g]
    check(f"{cols} columns: a long line wraps under itself, nothing is cut off, no row is wider than the screen, the text is all there",
          len(rows) > 3 and "…" not in "".join(rows) and all(kt_screen.str_width(l) <= cols - 1 for l in rows) and back == [nows(LONG), nows("y = " + LONG), "z=2"], str(rows[:3]))
    check(f"{cols} columns: the rows that go on start with the dim marker under the line's own indent + 2", len(g) == 3 and len(g[0]) > 1 and len(g[1]) > 1
          and all(l.startswith(MARK + " ") for l in g[0][1:]) and all(l.startswith("    " + MARK + " ") for l in g[1][1:]) and style_of(v, MARK) == (128, 134, 144), str(g[1][:2]))
vs_ = stream("```python\ns = '" + "a" * 100 + "'  # done\n```", cols=40)[0]
check("the colour goes on over the wrap: a string that wraps is a string on every row", style_of(vs_, "aaaa", 0) == TC("str") and style_of(vs_, "aaaa", 1) == TC("str")
      and style_of(vs_, "aaaa", 2) == TC("str") and style_of(vs_, "#") == TC("com") and style_of(vs_, "done") == TC("com"))
vw = stream("```\n" + "日本語のコメント" * 12 + "\nok\n```", cols=30)[0]
rw = block_rows(vw)
check("wide characters wrap too: every row within the screen, none of them lost", all(kt_screen.str_width(l) <= 29 for l in rw) and rw[-1] == "ok" and "".join(rw).count("日") == 12, str(rw[:2]))
vt_ = stream("```c\n\tint x;\n\t\treturn;\n```")[0]
check("tabs become spaces", "\t" not in "".join(vt_.text()) and any(l.startswith("    int x;") for l in lines(vt_)), str(lines(vt_)))
JSL = "const data = [" + ", ".join(str(i) for i in range(70)) + "]; // " + "note " * 12
WR = f"Code:\n\n```js\n{JSL}\nconst b = 2;\n{JSL}\n```\n\nEnd."
_, shots_w, raw_w, _ = stream(WR, cols=40, snaps=True)
far, moved = [], 0
for k in range(len(shots_w) - 1):
    a, b = shots_w[k], shots_w[k + 1]
    lim = max(0, a.r - 1)  # the row over the cursor may change (the last two rows of the line being written), every row above it never
    if a.rows[:lim] != b.rows[:lim] or a.attr[:lim] != b.attr[:lim]:
        far.append(k)
    if b.r > a.r and len(b.rows[a.r].rstrip()) < len(a.rows[a.r].rstrip()):  # the cursor went on to a new row and took the end of its old row with it
        moved += 1
check("while long lines stream, only the last two rows of the line being written ever change: no row above them, characters or colours", not far, str(far[:5]))
check(f"... a word that no longer fits moves down to the next row as a whole ({moved} times in {len(shots_w)} steps)", moved > 0)
check("... the cursor never goes up more than one row while a line is written", not [m for s in raw_w for m in re.findall(r"\x1b\[(\d*)A", s) if m not in ("", "1")])
t0 = time.perf_counter()
vlong = stream("```js\n" + "var a = 1; " * 3000 + "\nok\n```", cols=80, piece=50)[0]
dt = time.perf_counter() - t0
check(f"a single line of 33000 characters (some 420 rows) streamed in pieces of 50 is drawn in {dt:.2f} s: only the last rows are looked at again", dt < 6 and "ok" in lines(vlong),
      f"{dt:.2f} s")

# ------------------------------------------------------------------------------------------------------------------------ 4. line numbers
SRC = "```python\ndef f(x):\n    return x\n\nprint(f(1))\n```\n\n```bash\nls | wc -l\n```"
v_off = stream(SRC)[0]
v_on = stream(SRC, line_numbers=True)[0]
t_off, t_on = lines(v_off), lines(v_on)
check("line numbers are off by default", not any(re.match(r"\s*\d+ ", l) for l in t_off) and "def f(x):" in t_off)
check("--line-numbers: a dim number before every line, each block counts from 1", [l for l in t_on if re.match(r"\s*\d+( |$)", l)] == ["  1 def f(x):", "  2     return x", "  3", "  4 print(f(1))", "  1 ls | wc -l"],
      str(t_on))
check("... the number is dim and the code keeps its colours", style_of(v_on, "1", 0) == (128, 134, 144) and style_of(v_on, "def") == TC("kw") and style_of(v_on, "wc") == TC("fn"))
vlive = stream(SRC, line_numbers=True, snaps=True)
check("... the line being written has its number too", any("  2     ret" in l for s in vlive[1] for l in s.rows))
rz = block_rows(stream("```\n" + "z" * 200 + "\nshort\n```", cols=40, line_numbers=True)[0])
check("... a wrapped line has its number on its first row only, its other rows have a blank there, then the marker", rz[0] == "  1 " + "z" * 35 and len(rz) == 7
      and all(l == "    " + MARK + " " + "z" * 33 for l in rz[1:6]) and rz[6] == "  2 short", str(rz))
vnu = stream(UNL, line_numbers=True)[0]
check("line numbers also on a block that is coloured afterwards (no label)", "  3     return a + b" in lines(vnu) and style_of(vnu, "def") == TC("kw"), str(lines(vnu)[:6]))
vnum_live = stream(UNL, line_numbers=True, live=False)[0]
check("line numbers without live drawing", lines(vnum_live) == lines(vnu))

# ------------------------------------------------------------------------------------------------------------------------ 5. a pipe and --no-anim: no cursor tricks
vp, _, rawp, callsp = stream(STYLE, mode="plain", live=True)
check("a pipe (plain mode): no escape code at all, the code as written, every line whole", "\x1b" not in "".join(rawp) and all(l in lines(vp) or l.strip() == "" for l in code_lines),
      repr("".join(rawp)[:80]))
vs, _, raws, callss = stream(STYLE, cols=100, live=False)
check("--no-anim (simple mode, no live drawing): a code line is written once when it is finished, nothing is erased or moved up",
      not [s for s in raws if re.search(r"\x1b\[\d*A|\x1b\[K", s)] and all(c[0] for c in callss) and not any(c[1] for c in callss), str(len(callss)))
check("... and the screen is the same as the live one (text and colours)", (vs.text(strip=False), [list(r) for r in vs.attr]) == (vf.text(strip=False), [list(r) for r in vf.attr]))
vna, _, rawna, _ = stream(f"```python\n{LONG}\n```", cols=40, live=False)
rna = block_rows(vna)
check("--no-anim: a long line wraps as well, without the marker (its other rows start with the indent only), and no cursor moves",
      MARK not in "".join(rawna) and len(rna) > 2 and all(l.startswith("  ") and not l.startswith("   ") for l in rna[1:]) and not [s for s in rawna if re.search(r"\x1b\[\d*[ABCK]", s)],
      str(rna[:2]))
_, _, rawp2, _ = stream(f"```python\n{LONG}\n```", cols=40, mode="plain")
check("a pipe: the long line goes out whole on one line, no marker, no escape code", LONG in "".join(rawp2) and MARK not in "".join(rawp2) and "\x1b" not in "".join(rawp2))

# ------------------------------------------------------------------------------------------------------------------------ 6. themes and the chat
os_env = {"KT_COLOR": "on", "KT_GLYPHS": "braille"}
for theme in ("vivid", "mono", "none"):
    kt_ui.init({"mode": "full", "code_theme": theme}, os_env)
    v = stream("```python\ndef f():\n    return 'x'  # c\n```")[0]
    cols_ = {w: style_of(v, w) for w in ("def", "'x'", "# c")}
    if theme == "vivid":
        check("code theme vivid: other colours than soft", cols_["def"] == tuple(kt_ui.CODE_THEMES["vivid"]["kw"][:3]) and cols_["def"] != TC("kw"), str(cols_))
    if theme == "mono":
        check("code theme mono: no colour, only bold / dim / italic", all(c is None for c in cols_.values()), str(cols_))
    if theme == "none":
        check("code theme none: plain text", all(c is None for c in cols_.values()) and "def f():" in lines(v), str(cols_))
kt_ui.init({"mode": "full"}, os_env)
MIN = {k: tuple(v[:3]) for k, v in kt_ui.CODE_THEMES["minimal"].items()}
vmi = stream("```python\n@cache\ndef area(r: float) -> float:\n    return 3.14 * r ** 2  # pi r squared\nprint(area(2), 'done')\n```\n\n```css\n.card { color: #fff; margin: 0 auto; }\n```")[0]
got = {w: style_of(vmi, w) for w in ("@cache", "def", "area", "float", "3.14", "# pi", "print", "'done'", ".card", "color", "#fff", "auto")}
want = {"@cache": MIN["deco"], "def": MIN["kw"], "area": None, "float": None, "3.14": MIN["num"], "# pi": MIN["com"], "print": None, "'done'": MIN["str"], ".card": MIN["sel"],
        "color": None, "#fff": MIN["color"], "auto": MIN["val"]}
check("the default code theme is minimal: keywords, decorators and selectors in one quiet colour, literals in another, comments dim, names and properties plain",
      kt_ui.state["code_theme"] == "minimal" and got == want, str({k: (got[k], want[k]) for k in want if got[k] != want[k]}))
check("... three colours and the comment grey, nothing more", len({v for k, v in MIN.items() if k != "del"}) == 3 and MIN["del"] != MIN["str"])
kt_ui.init({"mode": "full", "code_theme": "soft"}, os_env)
vcn = stream("```python\ndef f():\n    pass\n```")[0]
check("back to the soft theme", style_of(vcn, "def") == TC("kw"))
kt_ui.init({"mode": "full", "code_theme": "soft"}, {"KT_GLYPHS": "braille", "KT_COLOR": "off"})
vnc = stream("```python\ndef f():\n    pass\n```")[0]
check("without colour (NO_COLOR) nothing is coloured and the text is the same", style_of(vnc, "def") is None and lines(vnc) == lines(vcn))
kt_ui.init({"mode": "full", "code_theme": "soft"}, os_env)

# ------------------------------------------------------------------------------------------------------------------------ 7. code_blocks and /copy
LONGLINE = "const data = [" + ", ".join(str(i) for i in range(120)) + "];"
ANSWER = f"Install:\n\n```bash\nnpm install thing\n```\n\nThen:\n\n```js\n{LONGLINE}\nconsole.log(data.length);\n```\n\nAnd the page:\n\n  ```html\n  <p>hi</p>\n    <b>x</b>\n  ```\n\nEnd."
blocks = kt_chat.code_blocks(ANSWER)
check("code_blocks: three blocks, language, whole lines, closed", [b[0] for b in blocks] == ["bash", "js", "html"] and blocks[1][1] == LONGLINE + "\nconsole.log(data.length);\n" and all(b[2] for b in blocks),
      str([(b[0], len(b[1])) for b in blocks]))
check("code_blocks: an indented fence loses its indent, the rest of the indentation stays", blocks[2][1] == "<p>hi</p>\n  <b>x</b>\n", repr(blocks[2][1]))
check("code_blocks: ~~~ fences, a longer fence that holds a shorter one, an unclosed block", kt_chat.code_blocks("~~~sh\nls\n~~~")[0][:2] == ("sh", "ls\n")
      and kt_chat.code_blocks("````md\n```py\nx\n```\n````")[0][1] == "```py\nx\n```\n" and kt_chat.code_blocks("```py\nx = 1")[0][2] is False, str(kt_chat.code_blocks("````md\n```py\nx\n```\n````")))
check("code_blocks: no fence, no block; the label is the first word in lower case", kt_chat.code_blocks("just text") == [] and kt_chat.code_blocks("```Python title=a.py\nx\n```")[0][0] == "python")

got = []
saved_clip = kt_chat.set_clipboard
kt_chat.set_clipboard = lambda text: got.append(text)
try:
    def chat_with(answer, line_numbers=False):
        vt_ = VT(100, 50)
        c = kt_chat.Chat(0, Path("."), None, screen=kt_screen.Screen(write=vt_.feed, size_fn=lambda: (vt_.cols, vt_.rows), mode="simple"), line_numbers=line_numbers)
        c.last_text = answer
        return c, vt_

    c, vt_ = chat_with(ANSWER, line_numbers=True)
    c._command("/copy")
    check("/copy copies the whole last answer", got and got[-1] == ANSWER, repr(got[-1:]))
    c._command("/copy code")
    check("/copy code copies the last code block, whole lines, no line numbers (even with --line-numbers)", got and got[-1] == "<p>hi</p>\n  <b>x</b>\n", repr(got[-1:]))
    c._command("/copy code 2")
    check("/copy code 2 copies the second block with its long line whole (the screen wraps it, the clipboard gets the one line)", got[-1] == LONGLINE + "\nconsole.log(data.length);\n" and len(LONGLINE) > 500)
    c._command("/copy all")
    check("/copy all copies the whole answer", got[-1] == ANSWER)
    n = len(got)
    c._command("/copy 7")
    c._command("/copy x")  # a bare word is a typo, not a file name: nothing is copied or written
    check("/copy with a wrong number copies nothing and says what to type", len(got) == n and any("1..3" in l for l in vt_.text()), str(lines(vt_)[-2:]))
    check("... a bare word is not taken for a file name (nothing is written)", not os.path.exists("x") and any("/copy copies the last answer" in l for l in vt_.text()))
    c._command("/code")
    check("/code still copies the longest block", got[-1] == LONGLINE + "\nconsole.log(data.length);\n")
    c2, vt2_ = chat_with("no code here")
    c2._command("/copy code")
    check("/copy code without code in the answer says so (and /copy copies the whole answer)", any("no code" in l and "/copy copies the whole answer" in l for l in vt2_.text()) and got[-1] == LONGLINE + "\nconsole.log(data.length);\n")
    c3, vt3_ = chat_with("```py\nx = 1")
    c3._command("/copy code")
    check("/copy code of a block that was cut off copies it and warns", got[-1] == "x = 1" and any("cut off" in l for l in vt3_.text()), repr(got[-1]))
    c4, vt4_ = chat_with("")
    c4._command("/copy all")
    check("/copy before any answer: nothing to copy", any("nothing to copy" in l for l in vt4_.text()))
finally:
    kt_chat.set_clipboard = saved_clip

# the hint under an answer
fake = FakeLlama()
TM = {"prompt_n": 5, "prompt_per_second": 9.0, "predicted_n": 60, "predicted_per_second": 9.7}
fake.script([("c", ANSWER[i:i + 7]) for i in range(0, len(ANSWER), 7)], timings=TM)
vh = VT(100, 80)
ch = kt_chat.Chat(fake.port, Path("."), None, screen=kt_screen.Screen(write=vh.feed, size_fn=lambda: (vh.cols, vh.rows), mode="simple"), smooth=0)
ch.messages = [{"role": "user", "content": "hi"}]
text, tm, _ = ch._answer()
ch.last_text = text
ch._after(tm, 1.0, False)
scr_text = "\n".join(vh.text())
check("under an answer with code: the hint names /copy code (the last block) and /copy code 1 .. 3", "/copy code copies the last code block" in scr_text and "/copy code 1 .. /copy code 3" in scr_text and "/copy code FILE" in scr_text and "9.7 t/s" in scr_text, scr_text[-300:])
check("the answer on the screen has the three blocks, the long line wrapped (nothing cut off)", sum(1 for l in vh.text() if l.startswith("const data = [")) == 1 and "…" not in scr_text
      and "119];" in scr_text)

# ------------------------------------------------------------------------------------------------------------------------ 8. in the chat: smoothing in code, the pinned bar
kt_ui.state["anim"] = "on"  # the animated screen (the tests have no tty): live code lines and smoothing
PAGE = ("Here:\n\n```html\n<style>\n  body { margin: 0; color: #333; }\n  .card { padding: 12px; }\n</style>\n<script>\n  const n = 42; // answer\n  function go() { return n; }\n</script>\n```\n\n"
        "And without a label:\n\n```\ndef add(a, b):\n    return a + b\n```\n\nDone.")


class Rec:
    """a screen that remembers when it was written to and how many characters that added"""

    def __init__(self, vt):
        self.vt, self.log, self.n, self.started = vt, [], 0, False

    def write(self, s):
        self.vt.feed(s)
        n = visible(self.vt)
        if not self.started:  # the waiting line before the first character of the answer is not part of what is measured
            self.started = "Here:" in "".join(self.vt.text())
        self.log.append((time.perf_counter(), n - self.n if self.started else 0))
        self.n = n


def run_answer(smooth, chunk, gap):
    fk = FakeLlama()
    fk.script([("c", PAGE[i:i + chunk], gap) for i in range(0, len(PAGE), chunk)], timings=TM)
    vt_ = VT(80, 60)
    rec = Rec(vt_)
    c = kt_chat.Chat(fk.port, Path("."), None, screen=kt_screen.Screen(write=rec.write, size_fn=lambda: (vt_.cols, vt_.rows), mode="simple"), smooth=smooth)
    c.messages = [{"role": "user", "content": "hi"}]
    t0 = time.perf_counter()
    c._answer()
    return vt_, rec, time.perf_counter() - t0


vt_s, rec_s, wall_s = run_answer(1, 30, 0.1)
vt_n, rec_n, wall_n = run_answer(0, 30, 0.1)
check("in the chat the code of an answer is coloured the same with and without smoothing", (vt_s.text(strip=False), [list(r) for r in vt_s.attr]) == (vt_n.text(strip=False), [list(r) for r in vt_n.attr])
      and style_of(vt_s, "margin") == TC("prop") and style_of(vt_s, "function") == TC("kw") and style_of(vt_s, "def") == TC("kw"))
steps_s = sorted(d for _, d in rec_s.log if d > 0)
steps_n = sorted(d for _, d in rec_n.log if d > 0)
p90_s, p90_n = steps_s[int(len(steps_s) * 0.9)], steps_n[int(len(steps_n) * 0.9)]
med_s, med_n = steps_s[len(steps_s) // 2], steps_n[len(steps_n) // 2]
check(f"smoothing works inside code too: half the steps show at most {med_s} new characters, 9 in 10 at most {p90_s} (pieces of 30 arrive every 0.1 s); without smoothing {med_n} and {p90_n}",
      med_s <= 8 and med_n >= 3 * med_s and p90_s < p90_n, f"max {steps_s[-1]} vs {steps_n[-1]}")
check(f"... the answer takes about as long ({wall_s:.1f} s smoothed, {wall_n:.1f} s not): the smoothing buffer does not hold the end back", wall_s < wall_n + 1.5, f"{wall_s:.2f} vs {wall_n:.2f}")
kt_ui.state["anim"] = "off"

fake = FakeLlama()
fake.script([("c", PAGE[i:i + 11], 0.01) for i in range(0, len(PAGE), 11)], timings=TM)
kt_ui.state["anim"] = "on"


class FakeInput:
    def __init__(self, script):
        self.script, self.t0, self.idx = sorted(script, key=lambda x: x[0]), None, 0

    def __enter__(self):
        self.t0 = time.monotonic()
        return self

    def __exit__(self, *a):
        return False

    def events(self, timeout):
        end = time.monotonic() + timeout
        while True:
            now = time.monotonic() - self.t0
            if self.idx < len(self.script) and self.script[self.idx][0] <= now:
                item = self.script[self.idx][1]
                self.idx += 1
                if callable(item):
                    item()
                    continue
                return list(item)
            if time.monotonic() >= end:
                return []
            time.sleep(0.005)


snap = {}
vt = VT(80, 24)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode="pinned")
keys = [(0.1, [Event("char", "g", False), Event("char", "o", False)]), (0.15, [Event("enter", "", False)]), (0.9, lambda: snap.update(mid=list(vt.text()))),
        (3.0, lambda: snap.update(rows=list(vt.text()), back=list(vt.scrollback), attr=[list(a) for a in vt.attr], vt=vt)), (3.1, [Event("ctrl", "c", False)])]
chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr, inp=lambda: FakeInput(keys), smooth=1)
th = threading.Thread(target=chat.run, daemon=True)
th.start()
th.join(40)
kt_ui.state["anim"] = "off"
rows = snap["rows"]
full = snap["back"] + rows
check("pinned: the bar stays the last three rows while the code streams and when it is over", snap["mid"][-3].strip().startswith("──") and rows[-3].strip().startswith("──") and rows[-2].strip().startswith("❯")
      and rows[-1].rstrip().endswith("Ctrl+C quits"), repr(rows[-3:]))
check("pinned: the code, the block without a label, the closing text and the speed line are all there", all(any(k in l for l in full) for k in ("body { margin: 0; color: #333; }", "def add(a, b):", "return a + b", "Done.", "9.7 t/s")))
check("pinned: the answer scrolled above the bar inside its region", vt.scrolled > 0, f"{vt.scrolled} lines")
check("pinned: the block without a label is coloured after it is over, in place, the screen is still whole",
      style_of(snap["vt"], "def add") == TC("kw") and style_of(snap["vt"], "return a") == TC("kw"), "")
sys.exit(0 if ok else 1)
