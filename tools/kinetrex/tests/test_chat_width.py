"""Step 1 of the chat UI: the whole width is used and the wrap is right. Runs the Screen into a VT emulator, no model, no GPU.
usage: python test_chat_width.py"""
import os
import sys
import textwrap

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kt_screen  # noqa: E402
import kt_ui  # noqa: E402
from vt_emu import VT  # noqa: E402

kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))


PROSE = ("A mixture of experts model routes every token to a few experts out of many, so only a small part of the weights is used for each token that it reads and writes. " * 8).strip()


def make(cols, rows=80, **kw):
    vt = VT(cols, rows)
    scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), **kw)
    return vt, scr


def lines(vt):
    return [l for l in vt.text() if l.strip()]


# 1. the whole width is used, at every width, with no cap
for cols in (60, 80, 100, 140, 200, 300):
    vt, scr = make(cols)
    scr.set_margin(2)
    scr.put(PROSE)
    scr.newline()
    scr.flush()
    ls = lines(vt)
    longest = max(kt_screen.str_width(l) for l in ls)
    check(f"{cols} columns: the reply reaches the right edge (longest line {longest})", cols - 12 <= longest <= cols - 1, f"{100 * longest / cols:.0f}% of the width")
    check(f"{cols} columns: no line is cut (every word survives)", " ".join(" ".join(ls).split()) == PROSE)

# 2. the border lines use the whole width too
vt, scr = make(150)
scr.rule()
scr.flush()
check("the border line covers the width (149 of 150 columns, one column free)", len(vt.text()[0]) == 149, str(len(vt.text()[0])))

# 3. wide characters count 2, colour codes count 0
cjk = "日本語のテキストは一文字が二つの桁を使います。" * 6
vt, scr = make(60)
scr.put(cjk)
scr.newline()
scr.flush()
ws = [kt_screen.str_width(l) for l in lines(vt)]
check("CJK text: no line is wider than the screen", max(ws) <= 59, f"{ws}")
vt1, s1 = make(80)
vt2, s2 = make(80)
plain = ("word " * 60).strip()
colored = " ".join(f"\x1b[1;31m{w}\x1b[0m" for w in plain.split())
s1.put(plain)
s1.newline()
s1.flush()
s2.put(colored)
s2.newline()
s2.flush()
check("ANSI colour codes do not count in the width (same wrap with and without)", vt1.text() == vt2.text())
check("the colour is really on the text", vt2.style_at(0, 0) != "")

# 4. a long URL is broken, a word that fits is moved whole
url = "https://example.com/" + "a-very-long-path-segment/" * 12
vt, scr = make(50)
scr.put("see " + url + " for details")
scr.newline()
scr.flush()
check("a URL longer than a line is broken at the edge", all(kt_screen.str_width(l) <= 49 for l in lines(vt)), f"{len(lines(vt))} lines")
check("the URL text is complete after the break", "".join(lines(vt)).replace(" ", "").endswith(url.replace(" ", "") + "fordetails"))
vt, scr = make(30)
scr.put("aaaa bbbb cccc dddd eeee ffff gggg hhhh")
scr.newline()
scr.flush()
check("words are never split when they fit", lines(vt) == textwrap.wrap("aaaa bbbb cccc dddd eeee ffff gggg hhhh", 29))

# 5. streaming: character by character gives the same screen as the whole text
text = PROSE[:400] + " https://example.com/" + "x" * 90 + " " + PROSE[400:600]
vtw, sw = make(72)
sw.set_margin(2)
sw.put(text)
sw.newline()
sw.flush()
vtc, sc = make(72)
sc.set_margin(2)
for ch in text:
    sc.put(ch)
    sc.flush()
sc.newline()
sc.flush()
check("streamed one character at a time = written at once", vtw.text() == vtc.text())

# 6. code is clipped, never wrapped
vt, scr = make(40)
code = "x" * 100 + "\nshort line\n    indented_line_" + "y" * 80 + "\n"
scr.put_code(code)
scr.flush()
t = vt.text()
check("a code line wider than the screen is clipped with an ellipsis, not wrapped", t[0].endswith("…") and len(t[0]) <= 39 and t[1] == "short line", repr(t[:3]))
check("the next code lines start where they should", t[2].startswith("    indented_line_") and t[2].endswith("…"))

# 7. a resize changes only the text that comes next
size = [100, 30]
vt = VT(100, 60)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: tuple(size))
scr.put(PROSE[:600])
scr.newline()
scr.flush()
before = [l for l in vt.text() if l.strip()]
size[0] = 60
import time  # noqa: E402
time.sleep(0.12)
scr.put(PROSE[:600])
scr.newline()
scr.flush()
after = [l for l in vt.text() if l.strip()]
check("after a resize the old lines are untouched", after[:len(before)] == before)
check("after a resize the new text uses the new width", all(kt_screen.str_width(l) <= 59 for l in after[len(before):]) and max(kt_screen.str_width(l) for l in before) > 70,
      f"old max {max(kt_screen.str_width(l) for l in before)}, new max {max(kt_screen.str_width(l) for l in after[len(before):])}")

# 8. --max-width is optional and off by default
vt, scr = make(200, max_width=100)
scr.put(PROSE)
scr.newline()
scr.flush()
check("max_width caps the width when asked for", max(kt_screen.str_width(l) for l in lines(vt)) <= 99)
vt, scr = make(200)
scr.put(PROSE)
scr.newline()
scr.flush()
check("without max_width there is no cap", max(kt_screen.str_width(l) for l in lines(vt)) > 150)

# 9. plain mode (a pipe): no wrapping, no escape codes
out = []
scr = kt_screen.Screen(write=out.append, size_fn=lambda: (40, 20), mode="plain")
scr.put(PROSE[:300], "bold")
scr.newline()
scr.flush()
s = "".join(out)
check("plain mode: no ANSI and no wrapping", "\x1b" not in s and s.count("\n") == 1)

sys.exit(0 if ok else 1)
