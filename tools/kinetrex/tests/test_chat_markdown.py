"""Step 3 of the chat UI: markdown (kt_md) drawn through the Screen into a VT emulator, no model, no GPU. The main property: the same text gives the same screen
(characters and styles) however it is cut into pieces. Then every construct: headings, bold/italic/code, lists, quotes, rules, code blocks with colour, tables.
usage: python test_chat_markdown.py"""
import os
import random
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
from vt_emu import VT  # noqa: E402

kt_ui.init({"mode": "full", "code_theme": "soft"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})  # soft tells every kind of token apart
ok = True
ACCENT, WARN, DIM, TITLE, BLUE, GREEN, RED = (111, 211, 130), (255, 196, 77), (128, 134, 144), (255, 255, 255), (110, 200, 255), (111, 231, 146), (255, 99, 99)


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))


def render(text, cols=80, rows=150, chunks=None, margin=2, mode="simple", live=False, line_numbers=False):
    """text -> VT; chunks: None = at once, an int = that many characters per piece, ("rand", seed) = random pieces of 1..9; live: the code line being written is redrawn
    as it grows (the animated terminal), else a code line appears when it is complete"""
    vt = VT(cols, rows)
    scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode=mode)
    scr.set_margin(margin)
    scr.blank()  # the chat starts an answer on an empty line
    md = kt_md.MarkdownStream(scr, line_numbers=line_numbers, live=live)
    if chunks is None:
        pieces = [text]
    elif isinstance(chunks, int):
        pieces = [text[i:i + chunks] for i in range(0, len(text), chunks)]
    else:
        rnd, pieces, i = random.Random(chunks[1]), [], 0
        while i < len(text):
            n = rnd.randint(1, 9)
            pieces.append(text[i:i + n])
            i += n
    for p in pieces:
        md.feed(p)
        scr.flush()
    md.finish()
    scr.flush()
    return vt


def rows_of(vt):
    return [l for l in vt.text()]


def lines(vt):
    t = rows_of(vt)
    while t and not t[-1].strip():
        t.pop()
    while t and not t[0].strip():
        t.pop(0)
    return t


def find(vt, needle, nth=0):
    """(row, col) of the nth occurrence of `needle` on the screen"""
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
    """(colour, bold, dim, italic, underline) of the first character of `needle`"""
    r, c = find(vt, needle, nth)
    nums = [int(x) for x in vt.attr[r][c].split(";") if x.isdigit()]
    color, bold, dim, ital, ul, i = None, False, False, False, False, 0
    while i < len(nums):
        n = nums[i]
        if n == 38 and i + 4 < len(nums) and nums[i + 1] == 2:
            color = tuple(nums[i + 2:i + 5])
            i += 4
        bold, dim, ital, ul = bold or n == 1, dim or n == 2, ital or n == 3, ul or n == 4
        i += 1
    return color, bold, dim, ital, ul


def grid(vt):
    return vt.text(strip=False), [list(r) for r in vt.attr]


# ------------------------------------------------------------------------------------------------------------------------ 1. the same screen however the text is cut
BIG = """# Title with **bold** and `code`

A paragraph with **bold**, *italic*, _also italic_, `inline code`, ***both***, a lone * star, 2 * 3 = 6, snake_case_name, a ** b and **kwargs that never closes.
The next line is plain again. \\*escaped\\* and C:\\Users\\name stay readable.

## Lists

- first **item**
- second item that is long enough to wrap around the end of the line so that the hanging indent can be seen at work
  - nested one
    - nested two
- back
1. one
2. two
10. ten

> a quote that is long enough to wrap around the end of the terminal so that the bar must be drawn on the wrapped line as well
> second quote line

---

| Name | Speed | Note |
|:-----|------:|:----:|
| Qwen3.8 | 10.0 t/s | **exact** |
| LFM2.5-8B | 70.7 t/s | `GPU` hybrid, a long note that has to wrap inside its column |

| not | a table
plain text after pipes

```python
def f(x):
    # comment
    s = "text" + str(x * 3)  # trailing
    return s
```

Text between.

  1. Install:
     ```bash
     pip install thing  # install
     ```
  2. Done

````md
```py
inner fence
```
````

~~~
tilde fence
~~~

```c
#include <stdio.h>
int main() { /* block */ return 0; }  // end
```

```diff
- old
+ new
```

| a | b |
|---|---|
| 1 | 2 |"""
reference = None
bad = []
for cols in (50, 80, 120):
    ref = grid(render(BIG, cols))
    for chunks in (1, 2, 3, 5, 7, 11, 64, ("rand", 1), ("rand", 2), ("rand", 3), ("rand", 4), ("rand", 5), ("rand", 6), ("rand", 7), ("rand", 8)):
        if grid(render(BIG, cols, chunks=chunks)) != ref:
            bad.append((cols, chunks))
check("the same text gives the same screen, characters and styles, at 3 widths x 15 ways of cutting it", not bad, str(bad[:3]))
bad, differs = [], []
for cols in (50, 80, 120):
    ref = grid(render(BIG, cols, live=True))
    if grid(render(BIG, cols)) != ref:
        differs.append(cols)
    for chunks in (1, 2, 3, 5, 7, 11, 64, ("rand", 1), ("rand", 2), ("rand", 3), ("rand", 4), ("rand", 5), ("rand", 6), ("rand", 7), ("rand", 8)):
        if grid(render(BIG, cols, chunks=chunks, live=True)) != ref:
            bad.append((cols, chunks))
check("live code lines (redrawn as they grow): the same screen however the text is cut", not bad, str(bad[:3]))
check("live or not, the finished screen is the same (the sample has no block that is guessed afterwards)", not differs, str(differs))
vt = render(BIG, 100)
check("the big sample has no stale 'reading a table' line", "reading a table" not in "\n".join(rows_of(vt)))

# ------------------------------------------------------------------------------------------------------------------------ 2. headings, inline styles
vt = render("# One\n\n## Two\n\n### Three\n\n#### Four\n\n#hash not a heading\n\n####### seven\n\ntext")
t = lines(vt)
check("headings lose their #", "  One" in t and "  Two" in t and "  Three" in t and "  Four" in t and not any(l.strip() in ("# One", "## Two") for l in t))
check("# without a space and 7 #s stay text", "  #hash not a heading" in t and "  ####### seven" in t)
check("heading styles: h1/h2 accent bold, h3 white bold", style_of(vt, "One")[:2] == (ACCENT, True) and style_of(vt, "Two")[:2] == (ACCENT, True) and style_of(vt, "Three")[:2] == (TITLE, True))
check("a blank line before a heading", t[t.index("  Two") - 1] == "" and t[t.index("  Three") - 1] == "")

vt = render("a **bold** b *it* c _it2_ d `code` e ***both*** f **bold *nested* bold** g")
check("markers are gone from the text", lines(vt) == ["  a bold b it c it2 d code e both f bold nested bold g"], str(lines(vt)))
check("bold is bold", style_of(vt, "bold")[1] and not style_of(vt, "bold")[3])
check("italic is italic (both * and _)", style_of(vt, "it")[3] and style_of(vt, "it2")[3] and not style_of(vt, "it")[1])
check("inline code has the code colour", style_of(vt, "code")[0] == WARN)
check("***x*** is bold and italic", style_of(vt, "both")[1] and style_of(vt, "both")[3])
check("nesting: *nested* inside bold is both", style_of(vt, "nested")[1] and style_of(vt, "nested")[3] and style_of(vt, "bold", 1)[1] and not style_of(vt, "bold", 1)[3])

lit = "2 * 3 * 4 = 24; snake_case_name; a ** b; a * b; 5*3*2; file_name_here.py; use ~5 min; x_ y _z; end*"
vt = render(lit, 200)
check("operators, snake_case and lone markers stay as written", lines(vt) == ["  " + lit], str(lines(vt)))
vt = render("**kwargs is bold here\nnext line is plain and `code *x* stays` fine")
check("an unclosed marker stays as written, marker and text", lines(vt)[0] == "  **kwargs is bold here" and not style_of(vt, "kwargs")[1] and not style_of(vt, "next")[1], str(lines(vt)))
check("markers inside a code span are text", "code *x* stays" in "\n".join(rows_of(vt)) and not style_of(vt, "x*")[3] and style_of(vt, "x*")[0] == WARN)
glob = ["all *.py and *.txt files", "a `tick that never closes", "_private names", "a **b and *c", "**bold *nested but unclosed"]
vt = render("\n".join(glob), 200)
check("globs, a lone backtick, _private and other markers with no closer are text", lines(vt) == ["  " + l for l in glob], str(lines(vt)))
vt = render("**" + "long bold sentence " * 5 + "ends here** and *" + "it " * 20 + "done* ok", 200)
check("a long span is drawn as a span", "**" not in "\n".join(lines(vt)) and style_of(vt, "long bold")[1] and style_of(vt, "ends here")[1] and style_of(vt, "done")[3] and not style_of(vt, "ok")[1], str(lines(vt)))
vt = VT(80, 10)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode="simple")
scr.set_margin(2)
md = kt_md.MarkdownStream(scr)
md.feed("Hello **wor")
scr.flush()
t1 = lines(vt)
md.feed("ld** and more")
scr.flush()
check("a span is drawn in its style from its first character on, before it closes", t1 == ["  Hello wor"] and style_of(vt, "wor")[1], str(t1))
check("...and goes on in it until it closes", lines(vt) == ["  Hello world and more"] and style_of(vt, "world")[1] and not style_of(vt, "and")[1], str(lines(vt)))
md.feed(" **end")
md.finish()
scr.flush()
check("a cut-off answer shows its open span as written", lines(vt) == ["  Hello world and more **end"], str(lines(vt)))


def stepwise(text, cols=80, rows=60):
    """text fed one character at a time -> (vt, steps, raw); a step = (character, the cells that appeared [(row, col, char, attr)], the screen before, after)"""
    vt = VT(cols, rows)
    raw = []
    scr = kt_screen.Screen(write=lambda s: (raw.append(s), vt.feed(s)), size_fn=lambda: (vt.cols, vt.rows), mode="simple")
    scr.set_margin(2)
    scr.blank()
    md = kt_md.MarkdownStream(scr)
    steps, prev = [], grid(vt)
    for ch in text:
        md.feed(ch)
        scr.flush()
        cur = grid(vt)
        new = [(r, c, cur[0][r][c], cur[1][r][c]) for r in range(len(cur[0])) if cur[0][r] != prev[0][r] for c in range(len(cur[0][r]))
               if cur[0][r][c] != " " and prev[0][r][c] == " "]
        steps.append((ch, new, prev, cur))
        prev = cur
    md.finish()
    scr.flush()
    return vt, steps, raw


def is_bold(attr):
    nums = [int(x) for x in attr.split(";") if x.isdigit()]
    i = 0
    while i < len(nums):
        if nums[i] == 38 and i + 4 < len(nums) and nums[i + 1] == 2:
            i += 5
            continue
        if nums[i] == 1:
            return True
        i += 1
    return False


# optimistic spans: styled text comes one character at a time, in its style from the first one; only the markers wait
REPLY = ("### Notes on the run\n\n"
         "The **engine speed** stays the same, the `--smooth 1` buffer only paces the screen, and *italic words* come in as they are written.\n"
         "- a bullet with **bold text inside** it\n"
         "- and one with `code here` too\n\n"
         "Plain text again, then **one more bold span** at the end, with `x = 1` and _under scores_ done.\n")
vt, st, raw = stepwise(REPLY, cols=90)
final = grid(vt)
line_start, bad_n, bad_style = 0, [], []
for i, (ch, new, before, after) in enumerate(st):
    if ch == "\n":
        line_start = i + 1
    elif ch.isalnum() and i - line_start > 3:
        gone = sum(1 for r in range(len(after[0])) if after[0][r] != before[0][r] for c in range(len(after[0][r])) if before[0][r][c] != " " and after[0][r][c] == " ")
        if len(new) - gone != 1:  # a word that moves to the next row as a whole (word wrap) leaves as many cells as it takes
            bad_n.append((i, ch, len(new), gone))
        bad_style += [(i, ch, a, final[1][r][c]) for r, c, g, a in new if final[0][r][c] == g and final[1][r][c] != a]
check("styled words come one character at a time, as plain ones do: every letter appears in the step it arrives, alone", not bad_n, str(bad_n[:5]))
check("every character appears in its final style (bold, italic, code, heading): nothing is drawn again when a span closes", not bad_style, str(bad_style[:3]))
check("... and nothing moves the cursor up: no line is drawn twice", not [s for s in raw if re.search(r"\x1b\[\d*A", s)])
t = lines(vt)
check("the reply looks as it should at the end", t[0] == "  Notes on the run" and style_of(vt, "Notes")[:2] == (TITLE, True) and style_of(vt, "engine speed")[1]
      and style_of(vt, "--smooth 1")[0] == WARN and style_of(vt, "italic words")[3] and style_of(vt, "bold text inside")[1] and style_of(vt, "code here")[0] == WARN
      and style_of(vt, "under scores")[3], str(t[:3]))
hd = [new for ch, new, *_ in st[:len("### N")]]
check("a heading is in its style from its first character (the ### and the blank wait, nothing else)", [len(n) for n in hd] == [0, 0, 0, 0, 1] and hd[4][0][2] == "N",
      str([len(n) for n in hd]))
k = REPLY.index("- a bullet")
bl = [new for ch, new, *_ in st[k:k + 3]]
check("a bullet is drawn when '- ' is complete, the item text from its first character", [len(n) for n in bl] == [0, 1, 1] and bl[1][0][2] == "•" and bl[2][0][2] == "a", str(bl))

UNC = "Intro line.\nuse **kwargs to pass the rest of the arguments along, a line long enough to wrap twice on a narrow screen\nNext line."
vt, st, raw = stepwise(UNC, cols=40)
k = UNC.index("**kw") + 2
came = st[k][1] + st[k + 1][1]
check("an opening marker that will never close: its text is drawn bold at once (it may still be a span)", [g for _, _, g, _ in came] == ["k", "w"] and all(is_bold(a) for *_, a in came), str(came))
t = lines(vt)
check("... when its line ends that line is drawn again, once, plain, the marker as written, its wrapped rows too", t[0] == "  Intro line." and t[1].startswith("  use **kwargs")
      and not style_of(vt, "kwargs")[1] and not style_of(vt, "narrow")[1] and t[-1] == "  Next line.", str(t))
up = [s for s in raw if re.search(r"\x1b\[\d*A", s)]
check("... going back happens once (one piece of output moves the cursor up)", len(up) == 1, str(len(up)))
ir = find(vt, "Intro line.")[0]
done = UNC.index("\n") + 1
check("... the rows above that line are never touched (characters and colours)", all(b[0][ir] == a[0][ir] and b[1][ir] == a[1][ir] for _, _, b, a in st[done:]))
vt = render("a `tick never closes here\nb", 60)
check("an unclosed backtick: drawn as code while it may be one, plain with the backtick when the line ends", lines(vt)[0] == "  a `tick never closes here" and style_of(vt, "tick")[0] != WARN)
vt = VT(30, 4)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode="simple")
scr.set_margin(2)
md = kt_md.MarkdownStream(scr)
md.feed("x **" + "word " * 40 + "\nafter")
md.finish()
scr.flush()
check("a span that never closes on a line taller than the screen cannot be reached any more: it stays as drawn, nothing breaks", lines(vt)[-1] == "  after", str(lines(vt)))
vt = VT(40, 14)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode="pinned")
scr.start_pinned()
scr.set_bar([" " + "─" * 30, " ❯", "  the hint"])
scr.set_margin(2)
md = kt_md.MarkdownStream(scr)
for ch in "Intro.\n" + "filler line\n" * 12 + "use **kwargs to pass the rest of the arguments along, it wraps\nNext.":
    md.feed(ch)
    scr.flush()
md.finish()
scr.flush()
rows = vt.text()
check("pinned (the text scrolled inside its region): an unclosed span is drawn again plain where it stands, the bar is untouched",
      rows[-3].strip().startswith("──") and rows[-2].strip() == "❯" and rows[-1].strip() == "the hint" and any(r.startswith("  use **kwargs") for r in rows)
      and not style_of(vt, "kwargs")[1] and rows[-4].strip() == "Next." and vt.scrolled > 0, str(rows[-6:]))

vt = render("\\*not italic\\* and \\_x\\_ and C:\\Users\\tk and back\\\\slash")
check("escapes: \\* \\_ drop the backslash, a path keeps it", lines(vt) == ["  *not italic* and _x_ and C:\\Users\\tk and back\\slash"], str(lines(vt)))
vt = render("a\n\n\n\nb\n\nc")
check("blank lines collapse to one", lines(vt) == ["  a", "", "  b", "", "  c"], str(lines(vt)))
vt = render("a\r\nb\r\n\r\nc\r\n")
check("CRLF text is drawn like LF text", lines(vt) == ["  a", "  b", "", "  c"], str(lines(vt)))

# ------------------------------------------------------------------------------------------------------------------------ 3. lists, quotes, rules
vt = render("- one\n  - two\n    - three\n- back\n\n1. first\n2. second\n10. tenth", 60)
check("bullets by level, indented under the text of the parent", lines(vt)[:4] == ["  • one", "    ◦ two", "      ▪ three", "  • back"], str(lines(vt)[:4]))
check("numbers stay as the model wrote them", lines(vt)[-3:] == ["  1. first", "  2. second", "  10. tenth"], str(lines(vt)[-3:]))
check("the bullet has the accent colour", style_of(vt, "•")[0] == ACCENT)
vt = render("- an item that is long enough to wrap around the end of the line, twice over, to show where the text column is\n10. a tenth item that is long enough to wrap around the end of the line too", 40)
t = lines(vt)
check("a wrapped item goes on under its text, not under its bullet", t[1].startswith("    ") and not t[1].startswith("     ") and t[0].startswith("  • an item"), str(t[:3]))
tenth = next(i for i, l in enumerate(t) if l.startswith("  10. a"))
check("a numbered item hangs under its text (after '10. ')", t[tenth + 1].startswith("      ") and not t[tenth + 1].startswith("       "), str(t[tenth:tenth + 2]))
vt = render("- a\n- b\n\n- c\n\ntext after")
check("a blank line inside a list is kept, the list continues", lines(vt) == ["  • a", "  • b", "", "  • c", "", "  text after"], str(lines(vt)))
vt = render("1. Install:\n   more words for the item\n2. Next")
check("an indented line goes on with its item", lines(vt) == ["  1. Install:", "     more words for the item", "  2. Next"], str(lines(vt)))

vt = render("> a quote that is long enough to wrap around the end of the terminal so the bar shows on the wrapped line\n> second", 40)
t = lines(vt)
check("a quote has its bar on every row, wrapped ones too", all(l.startswith("  │ ") for l in t) and len(t) >= 4, str(t))
check("the bar is dim, the quote text is dim", style_of(vt, "│")[0] == DIM and style_of(vt, "quote")[0] == DIM)
vt = render("before\n---\nafter\n***\n___", 40)
t = lines(vt)
check("--- *** ___ are rules over the width", t.count("─" * 39) == 3, str(t))
vt = render("***bold italic*** and ---- not a rule and -- also not", 80)
check("***text*** is not a rule", lines(vt) == ["  bold italic and ---- not a rule and -- also not"], str(lines(vt)))

# ------------------------------------------------------------------------------------------------------------------------ 4. code blocks
vt = render("Look:\n```python\ndef f(x):\n    return x * 2\n```\nafter")
t = lines(vt)
check("a fence is a rule with the language, the code is flush left and exact", t[:2] == ["  Look:", ""] and t[2].startswith("─ python ─") and t[3:5] == ["def f(x):", "    return x * 2"], str(t[:6]))
check("the closing fence is a plain rule, the text after goes on", set(t[5]) == {"─"} and t[6] == "  after", str(t[5:7]))
check("no backtick is left on the screen", "`" not in "\n".join(t))
vt = render("```\nplain\n```", 40)
check("a block without a language has a plain rule", set(lines(vt)[0]) == {"─"} and lines(vt)[1] == "plain", str(lines(vt)))
vt = render("```python\n" + "x = '" + "a" * 100 + "'\nshort\n```", 40)
t = lines(vt)
check("a code line wider than the screen wraps under itself (no marker without live drawing), nothing is cut off", t[1] == "x = '" + "a" * 34 and t[2] == "  " + "a" * 37
      and t[3] == "  " + "a" * 29 + "'" and t[4] == "short", str(t[:5]))
vt = render("1. Install:\n   ```bash\n   pip install thing\n   ```\n2. Done")
t = lines(vt)
check("the indent of a fence inside a list is not part of the code", "pip install thing" in t and t.index("pip install thing") == 3 and t[-1] == "  2. Done", str(t))
vt = render("````md\n```py\ninner\n```\n````\nout")
t = lines(vt)
check("a longer fence keeps shorter fences as code", t[1:4] == ["```py", "inner", "```"] and t[-1] == "  out", str(t))
vt = render("~~~\ntilde\n~~~\nout")
check("~~~ fences work", lines(vt)[1] == "tilde" and lines(vt)[-1] == "  out", str(lines(vt)))
vt = render("```python\nx = 1\ny = 2")
t = lines(vt)
check("a block that is cut off shows its code and no closing rule", t[1:] == ["x = 1", "y = 2"], str(t))
vt = render("```py\nx\n```")
check("a closing fence at the very end of the answer, without a line break, is a rule", lines(vt)[-1] == "─" * 79 and lines(vt)[-2] == "x" and "`" not in "\n".join(lines(vt)), str(lines(vt)))
vt = render("```\n```\nx")
check("an empty block is two rules", lines(vt)[0] and set(lines(vt)[1]) == {"─"} and lines(vt)[2] == "  x", str(lines(vt)))
vt = render("```python\n```not a fence\n``\nfine\n```")
check("a line that only starts with backticks is code", lines(vt)[1:4] == ["```not a fence", "``", "fine"], str(lines(vt)))

# colour: the soft code theme, token by token (the lexers themselves are tested in test_code_lexers.py)
def TC(tok):
    return tuple(kt_ui.CODE_THEMES["soft"][tok][:3])


vt = render('```python\ndef f(x):  # c\n    s = "str"\n    n = 3.14 + 0x1F\n    return \'\'\'doc\nstring\'\'\' + s\n```', 60)
check("python: keyword, function name, string, numbers, comment each in their colour", style_of(vt, "def")[0] == TC("kw") and style_of(vt, "f(x)")[0] == TC("fn") and style_of(vt, '"str"')[0] == TC("str")
      and style_of(vt, "3.14")[0] == TC("num") and style_of(vt, "0x1F")[0] == TC("num") and style_of(vt, "# c")[0] == TC("com") and style_of(vt, "x):")[0] is None)
check("python: a triple-quoted string goes over lines, the code after it is plain again", style_of(vt, "string")[0] == TC("str") and style_of(vt, "return")[0] == TC("kw") and style_of(vt, "+ s")[0] is None)
vt = render('```js\nconst a = `t${1}`; // c\n/* b\nc */ let x = "q\\"q";\n```', 60)
check("js: template literal, // and /* */ comments, escaped quote", style_of(vt, "const")[0] == TC("kw") and style_of(vt, "`t")[0] == TC("str") and style_of(vt, "// c")[0] == TC("com")
      and style_of(vt, "c */")[0] == TC("com") and style_of(vt, "let")[0] == TC("kw") and style_of(vt, '"q')[0] == TC("str") and style_of(vt, "x =")[0] is None)
vt = render("```cuda\n#include <a.h>\n__global__ void k(int n) {}  // end\nint x = a / b;\n```", 60)
check("cuda/c: #include and __global__ are keywords, / alone is not a comment", style_of(vt, "#include")[0] == TC("kw") and style_of(vt, "__global__")[0] == TC("kw")
      and style_of(vt, "// end")[0] == TC("com") and style_of(vt, "/ b")[0] is None and style_of(vt, "int x")[0] == TC("type"))
vt = render("```bash\necho $# # comment\nif [ -f x ]; then echo 'it''s' ; fi\n```", 60)
check("bash: # is a comment only at the start of a word, $# is a variable", style_of(vt, "# comment")[0] == TC("com") and style_of(vt, "$#")[0] == TC("var") and style_of(vt, "if")[0] == TC("kw")
      and style_of(vt, "'it'")[0] == TC("str"))
vt = render('```json\n{"a": [1, 2.5, true, null]}\n```', 60)
check("json: a key, numbers, true / null", style_of(vt, '"a"')[0] == TC("prop") and style_of(vt, "2.5")[0] == TC("num") and style_of(vt, "true")[0] == TC("kw") and style_of(vt, "null")[0] == TC("kw"))
vt = render('```html\n<div class="a">text 12</div>\n<!-- c -->\n```', 60)
check("html: tags and attribute values, the text between is plain", style_of(vt, "<div")[0] == TC("tag") and style_of(vt, '"a"')[0] == TC("str") and style_of(vt, "text 12")[0] is None
      and style_of(vt, "</div>")[0] == TC("tag") and style_of(vt, "<!--")[0] == TC("com"))
vt = render("```diff\n- old\n+ new\n@@ -1 +1 @@\n context\n```", 60)
check("diff: - and + lines, @@ lines, context plain", style_of(vt, "- old")[0] == TC("del") and style_of(vt, "+ new")[0] == TC("ins") and style_of(vt, "@@")[0] == TC("kw") and style_of(vt, "context")[0] is None)
vt = render("```sql\nSELECT a FROM t WHERE x = 'v' -- c\n```", 60)
check("sql: keywords in any case, strings, -- comments", style_of(vt, "SELECT")[0] == TC("kw") and style_of(vt, "FROM")[0] == TC("kw") and style_of(vt, "'v'")[0] == TC("str") and style_of(vt, "-- c")[0] == TC("com"))
vt = render("```mystery\ndef x = 3 # not coloured\n```", 60)
check("an unknown language is not coloured at all", all(style_of(vt, w)[0] is None for w in ("def", "3", "# not")))
vt = render("```rust\nlet x: &'static str = \"s\"; // c\nfn f<'a>() {}\n```", 60)
check("rust: a lifetime does not start a string", style_of(vt, "let")[0] == TC("kw") and style_of(vt, '"s"')[0] == TC("str") and style_of(vt, "fn")[0] == TC("kw") and style_of(vt, "'a")[0] == TC("attr"))

# ------------------------------------------------------------------------------------------------------------------------ 5. tables
TBL = "| Name | Speed | Note |\n|:-----|------:|:----:|\n| Qwen3.8 | 10.0 t/s | **exact** |\n| LFM | 70.7 t/s | `GPU` hybrid |\n"
vt = render("before\n\n" + TBL + "\nafter", 80)
t = lines(vt)
check("a table is drawn with borders, the header is bold", t[2].startswith("  ┌") and t[2].endswith("┐") and t[-3].startswith("  └") and style_of(vt, "Name")[1])
check("every table row is as wide as the border", len({kt_screen.str_width(l) for l in t[2:-2]}) == 1, str({kt_screen.str_width(l) for l in t[2:-2]}))
check("alignment from the delimiter row: right and centre", t[5].endswith("│ 10.0 t/s │   exact    │") or "10.0 t/s │" in t[5], t[5])
rowtxt = [l for l in t if "LFM" in l][0]
check("cells keep their inline markdown: code colour, bold", style_of(vt, "GPU")[0] == WARN and style_of(vt, "exact")[1] and "`" not in "\n".join(t) and "**" not in "\n".join(t))
check("text before and after the table is intact", t[0] == "  before" and t[-1] == "  after")
vt = render(TBL, 34)
t = lines(vt)
check("a narrow screen: cells wrap inside their columns, the table still fits", max(kt_screen.str_width(l) for l in t) <= 33 and t[0].startswith("  ┌") and len(t) > 7, str(max(kt_screen.str_width(l) for l in t)))
check("a table that wraps gets a line between its rows", sum(1 for l in t if l.startswith("  ├")) >= 2)
vt = render("| a | b | c | d | e | f |\n|--|--|--|--|--|--|\n| one | two | three | four | five | six |\n| 1 | 2 | 3 | 4 | 5 | 6 |", 24)
t = lines(vt)
check("a table that cannot fit is shown as 'header: value' lines", "┌" not in "\n".join(t) and "  a: one" in t and "  f: 6" in t, str(t[:4]))
check("...and the quiet row counter (cut to a narrow screen) leaves nothing behind", not any("reading" in l for l in rows_of(vt)), str(t[:3]))
vt = render("| not a table\nplain text\n\n| also | not\n|---|\n\nx")
check("pipe lines that are no table stay text", lines(vt) == ["  | not a table", "  plain text", "", "  | also | not", "  |---|", "", "  x"], str(lines(vt)))
vt = render("a | b\n--|--\n1 | 2")
check("rows without outer pipes are not a table", lines(vt) == ["  a | b", "  --|--", "  1 | 2"], str(lines(vt)))
vt = render("| a | b |\n|---|---|\n| 1 | 2 |")
check("a table at the very end (no newline) is drawn", lines(vt)[0].startswith("  ┌") and lines(vt)[-1].startswith("  └"))
vt = render("| a | b |\n|---|---|\n| x \\| y | l1<br>l2 |\n| 日本語 | wide |\ntext right after")
t = lines(vt)
check("\\| is a pipe in a cell, <br> a line break, wide characters keep the columns", any("x | y" in l for l in t) and any("l1" in l for l in t) and any("l2" in l for l in t)
      and len({kt_screen.str_width(l) for l in t[:-1]}) == 1 and t[-1] == "  text right after", str(t))
vt = render("x\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\ny", 80)
check("blank lines around a table stay single", lines(vt)[1] == "" and lines(vt)[-2] == "" and lines(vt)[-1] == "  y")
# the quiet status line while a table is read
vt = VT(80, 30)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode="simple")
scr.set_margin(2)
md = kt_md.MarkdownStream(scr)
md.feed("Intro\n\n| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n")
scr.flush()
check("while a table is read a quiet line counts its rows", any("reading a table: 2 rows" in l for l in rows_of(vt)))
md.feed("\nDone\n")
md.finish()
scr.flush()
check("...and is gone when the table is drawn", not any("reading a table" in l for l in rows_of(vt)) and any(l.startswith("  ┌") for l in rows_of(vt)))

# ------------------------------------------------------------------------------------------------------------------------ 6. glyph levels, plain, no colour
kt_ui.state["glyphs"] = "ascii"
vt = render("- a\n  - b\n> q\n---\n| a |\n|---|\n| 1 |\n```py\nx\n```", 40)
t = "\n".join(lines(vt))
check("ascii glyphs: - * bullets, | bar, - rules, +-| tables, no unicode box", "  - a" in t and "    * b" in t and "  | q" in t and "+---+" in t and "| 1 |" in t and not any(ord(ch) > 127 for ch in t))
kt_ui.state["glyphs"] = "braille"
kt_ui.state["color"] = 0
vt = render("# T\n**b** and `c`\n- x", 40)
raw_out = []
check("no colour: the structure stays and no style is drawn", lines(vt) == ["  T", "  b and c", "  • x"] and all(a == "" for row in vt.attr for a in row), str(lines(vt)))
kt_ui.state["color"] = 3
PLAIN = "# T\n**b** and `c`\n```py\nx = 1\n```\n| a |\n|---|\n"
out = []
scr = kt_screen.Screen(write=out.append, size_fn=lambda: (80, 24), mode="plain")
scr.set_margin(2)
md = kt_md.MarkdownStream(scr)
md.feed(PLAIN)
md.finish()
scr.flush()
s = "".join(out)
check("a pipe gets the markdown as written, no escape codes", "\x1b" not in s and "# T" in s and "**b**" in s and "`c`" in s and "| a |" in s, repr(s[:80]))

# ------------------------------------------------------------------------------------------------------------------------ 7. in the chat, against the fake server
fake = FakeLlama()
ANSWER = "# Hello\n\nSome **bold** text, a list:\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```python\nprint('hi')  # c\n```\n\nBye."
TM = {"prompt_n": 5, "prompt_per_second": 9.0, "predicted_n": 40, "predicted_per_second": 9.8}
fake.script([("c", ANSWER[i:i + 5]) for i in range(0, len(ANSWER), 5)], timings=TM)
vt = VT(80, 60)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows))
c = kt_chat.Chat(fake.port, Path("."), None, screen=scr)
c.messages = [{"role": "user", "content": "hi"}]
text, timings, stopped = c._answer()
c._after(timings, 4.1, stopped)
t = lines(vt)
check("the chat draws the markdown answer", "  Hello" in t and "  • one" in t and any(l.startswith("  ┌") for l in t) and "print('hi')  # c" in t and "  Bye." in t, str(t[:6]))
check("the raw answer is kept for /code and /copy", text == ANSWER and kt_chat.code_blocks(text)[0][1].startswith("print('hi')"))
check("the real speed is still under the answer", any("9.8 t/s" in l for l in t))
check("the heading is styled in the chat", style_of(vt, "Hello")[:2] == (ACCENT, True))
fake.script([("c", "| a | b |\n|---|---|\n| 1 | 2 |\n"), ("c", "| 3 | 4 |\n")], timings=TM)
vt = VT(80, 40)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows))
c = kt_chat.Chat(fake.port, Path("."), None, screen=scr)
c.messages = [{"role": "user", "content": "hi"}]
c._answer()
check("a table that is still open when the answer ends is drawn", any(l.startswith("  ┌") for l in lines(vt)) and sum(1 for l in lines(vt) if l.startswith("  │")) == 3)

# pinned layout: a long markdown answer scrolls inside its region, the bar stays at the bottom, nothing stale is left behind
from kt_console import Event  # noqa: E402


class FakeInput:
    """a scripted keyboard: [(seconds after the start, events or a function), ...]"""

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


LONG = ("# Plan\n\nIntro with **bold**.\n\n" + "".join(f"- item {i} with `code`\n" for i in range(6)) + "\n| a | b |\n|---|---|\n| 1 | 2 |\n| 3 | 4 |\n\n"
        "```python\nx = 1\ny = 2\n```\n\nEnd of the answer.")
fake.script([("c", LONG[i:i + 6]) for i in range(0, len(LONG), 6)], timings=TM)
snap = {}
vt = VT(80, 24)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode="pinned")
keys = [(0.1, [Event("char", "g", False), Event("char", "o", False)]), (0.15, [Event("enter", "", False)]),
        (1.6, lambda: snap.update(rows=list(vt.text()), back=list(vt.scrollback))), (1.7, [Event("ctrl", "c", False)])]
chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr, inp=lambda: FakeInput(keys))
th = threading.Thread(target=chat.run, daemon=True)
th.start()
th.join(30)
rows = snap["rows"]
full = snap["back"] + rows
check("pinned: the bar is still the last three rows after a long markdown answer", rows[-3].strip().startswith("──") and rows[-2].strip().startswith("❯") and rows[-1].rstrip().endswith("Ctrl+C quits"), repr(rows[-3:]))
check("pinned: heading, list, table, code and the closing text all arrived (some in the scrollback)", all(any(k in l for l in full) for k in ("Plan", "• item 5 with code", "┌", "└", "x = 1", "End of the answer.")))
check("pinned: the speed line is the last text above the bar, nothing stale", any("9.8 t/s" in l for l in rows[:-3]) and not any("reading a table" in l for l in full))
check("pinned: the answer scrolled inside its region", vt.scrolled > 0, f"{vt.scrolled} lines")

# ------------------------------------------------------------------------------------------------------------------------ 8. the gutter of the Screen, speed
vt = VT(30, 10)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode="simple")
scr.set_margin(4)
scr.set_gutter(1, "│")
scr.put("word " * 12)
scr.set_gutter()
scr.newline()
scr.put("plain")
scr.flush()
t = lines(vt)
check("Screen.set_gutter draws its bar in the margin of every row, wrapped ones too, until it is switched off", all(l.startswith(" │  ") for l in t[:-1]) and t[-1] == "    plain", str(t))
# random markdown-like text: never raises, the same screen however it is cut, no letter or digit is lost
TOK = ["*", "**", "***", "_", "__", "`", "``", "```", "~~~", "#", "##", "# ", "## ", "- ", "* ", "+ ", "1. ", "10) ", "> ", "|", "| a |", "---", "___", "\n", "\n", "\n\n", "  ", "    ",
       " ", "\t", "\\", "\\*", "<", ">", ":", ".", "word", "snake_case", "2*3", "x", "日本", "def f():", "// c", "# c", "/* b */", "'s'", '"d"', "0x1F", "3.14", "\r\n"]
TABLE_TOK = ["|---|", "|:--:|", "| b | c |", "<br>"]
bad_cut, bad_lost, raised, bad_live = [], [], [], []
for k in range(300):
    rnd = random.Random(k)
    toks = TOK + (TABLE_TOK if k % 3 == 0 else [])
    text = "".join(rnd.choice(toks) for _ in range(rnd.randint(1, 100)))
    try:
        cols = rnd.choice([30, 60])
        ref = grid(render(text, cols))
        for chunks in (1, ("rand", k)):
            if grid(render(text, cols, chunks=chunks)) != ref:
                bad_cut.append((k, cols, chunks, text))
        lref = grid(render(text, cols, live=True))
        if [r.replace(kt_ui.state["wrap_marker"], " ") for r in lref[0]] != ref[0]:  # live drawing marks the rows that go on a long code line, the rest is the same  # a block without a label may be guessed once it is over (live only): its colours change, never its characters or places
            bad_live.append((k, cols, "text", text))
        for chunks in (1, ("rand", k)):
            if grid(render(text, cols, chunks=chunks, live=True)) != lref:
                bad_live.append((k, cols, chunks, text))
        if k % 3:  # tables may drop cells that have no header, <br> is not text: the letters are only compared without them
            wide = "\n".join(render(text, 300, rows=400).text())
            lost = {}
            for ch in set(c for c in text if c.isalnum()):
                if text.count(ch) > wide.count(ch):
                    lost[ch] = (text.count(ch), wide.count(ch))
            if lost:
                bad_lost.append((k, lost, text))
    except Exception as e:  # noqa: BLE001
        raised.append((k, repr(e), text))
check("300 random markdown-like texts: no exception, the same screen however they are cut", not bad_cut and not raised, str((bad_cut[:1], raised[:1])))
check("300 random markdown-like texts, live code lines: the same characters as without (but the wrap marker), the same screen however they are cut", not bad_live,
      str(bad_live[:1]))
check("300 random markdown-like texts: no letter or digit is ever lost", not bad_lost, str(bad_lost[:1]))
sample = BIG * 25
t0 = time.time()
render(sample, 120, rows=3000, chunks=3)
dt = time.time() - t0
check(f"speed: {len(sample) // 1000}k characters in pieces of 3 are drawn in {dt:.1f} s", dt < 20, f"{len(sample) / dt / 1000:.0f}k chars/s")
sys.exit(0 if ok else 1)
