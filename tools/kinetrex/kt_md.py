"""kt_md - markdown for the chat, stdlib only. The text of the model comes in small pieces and is drawn on the kt_screen.Screen as it comes; nothing waits for a line or
a block, so the answer keeps its rhythm:

  line start  # headings, - * + bullets, 1. numbers, > quotes, --- rules, ``` code and | tables are told apart from the first characters of a line
  in a line   **bold**, *italic*, _italic_, `code` and \\ escapes, decided from the characters around the marker: 2 * 3, snake_case and a ** b stay as written; a span
              is drawn in its style from its first character (only the marker waits, one character); one that never closes is drawn again plain when its line ends
  code        a fenced block is drawn flush left, coloured by kt_code line by line: the line being written is shown live, a finished line is coloured once and kept; a
              long line wraps under itself (its indent + 2, a dim marker), only the last two rows of the line being written can change; a block without a label is
              plain until it is over, then guessed. /copy takes the lines as the model wrote them
  tables      the one thing that has to be complete (the column widths depend on every row): a quiet line counts the rows, the table is drawn when it ends
The same text gives the same screen however it is cut into pieces (tests/test_chat_markdown.py). In a pipe (plain mode) the markdown is passed on untouched.
"""

import re
import string

import kt_code
import kt_screen
import kt_ui

BOLD, ITAL, CODE = 1, 2, 4
ESCAPABLE = frozenset(string.punctuation)
BULLETS, BULLETS_ASCII = ("•", "◦", "▪"), ("-", "*", "+")
MIN_COL = 6  # a table column is not squeezed below this many cells
_STYLE = {}


def _uni():
    return kt_ui.state["glyphs"] != "ascii"


def style_for(base, fl):
    """the Screen style of text with the inline flags `fl` inside a block whose own style is `base` (None, "h1".."h3", "quote", "bold")"""
    key = (base, fl)
    s = _STYLE.get(key)
    if s is None:
        if fl & CODE:
            s = "code"
        else:
            parts = [base] if base else []
            if fl & BOLD and base not in ("h1", "h2", "h3", "bold"):
                parts.append("bold")
            if fl & ITAL:
                parts.append("italic")
            s = "+".join(parts)
        _STYLE[key] = s
    return s or None


# ----------------------------------------------------------------------------------------------- inside a line

class Inline:
    """**bold**, *italic*, _italic_, `code` and \\ escapes while the characters come. A marker opens when text follows it directly and closes when text comes before it
    (CommonMark's flanking rule); `*` and `_` inside a word are text (2*3, snake_case). Only a run of markers waits, for the one character after it (to tell * from **
    and an opening marker from a lone one); everything else is drawn at once, in the style of the spans that are open: a span is taken as meant from its opening marker
    on. A span that is still open when the line ends was not one (`*.py`, `**kwargs`, `_private`): mark() is taken where its marker stands, rewind(mark) goes back
    there, and the rest of the line is drawn again, once, plain, with the marker as written.
    emit(text, flags) receives pieces of one style (BOLD, ITAL, CODE; CODE comes with the flags of the text around it, which the code style ignores)."""

    BITS = {"bold": BOLD, "ital": ITAL, "tick": CODE}

    def __init__(self, emit, mark=None, rewind=None):
        self.emit, self.mark, self.rewind = emit, mark, rewind
        self.out, self.out_fl = [], 0   # text waiting for drain()
        self.log = []                   # [text, flags] drawn since the first span of the line that is still open
        self.at = None                  # mark() taken where that span's marker stands
        self.opens = []                 # the open spans: [kinds, marker run, index in log, flags before the marker]
        self.bold = self.ital = ""      # the character that opened the span ("*" or "_"), "" = not open
        self.tick = 0                   # length of the backtick run that opened the code span, 0 = not open
        self.run = ""                   # a run of one marker character, waiting for the character after it
        self.prev = " "                 # the character before the next one (the start of a line counts as a space)
        self.esc = False                # a backslash was seen

    # ------------------------------------------------------------------ text out
    def _put(self, text, fl):
        if self.opens:
            if self.log and self.log[-1][1] == fl:
                self.log[-1][0] += text
            else:
                self.log.append([text, fl])
        self._send(text, fl)

    def _send(self, text, fl):
        if fl != self.out_fl and self.out:
            self.drain()
        self.out_fl = fl
        self.out.append(text)

    def drain(self):
        if self.out:
            text, self.out = "".join(self.out), []
            self.emit(text, self.out_fl)

    def _revert(self):
        """the line is over: the spans that never closed were not spans. Their markers go back in, their style comes off, and what was drawn since the first of
        them is drawn again that way (when the screen can still go back there)"""
        if not self.opens:
            return
        log = self.log
        for kinds, run, idx, fl0 in reversed(self.opens):
            bits = 0
            for k in kinds:
                bits |= self.BITS[k]
            for item in log[idx:]:
                item[1] &= ~bits
            log.insert(idx, [run, fl0])
        self.drain()
        if self.rewind and self.rewind(self.at):
            for text, fl in log:
                self._send(text, fl)
        self.opens, self.log, self.at = [], [], None

    def _open(self, kinds, run):
        if not self.opens and self.mark:
            self.drain()
            self.at = self.mark()
        self.opens.append([list(kinds), run, len(self.log), self._flags()])

    def _closed(self, kinds):
        for k in kinds:
            for rec in self.opens:
                if k in rec[0]:
                    rec[0].remove(k)
                    break
        self.opens = [r for r in self.opens if r[0]]
        if not self.opens:
            self.log, self.at = [], None

    def _flags(self):
        return (BOLD if self.bold else 0) | (ITAL if self.ital else 0)

    def _plain(self, ch):
        self._put(ch, self._flags() | (CODE if self.tick else 0))
        self.prev = ch

    # ------------------------------------------------------------------ text in
    def feed(self, text):
        for ch in text:
            self.push(ch)
        self.drain()

    def push(self, ch):
        if self.run:
            if ch == self.run[0]:
                self.run += ch
                return
            self._resolve(ch)
        if self.esc:
            self.esc = False
            if ch in ESCAPABLE:
                self._plain(ch)
                return
            if ch != "\n":  # a backslash before a line break is a break, anywhere else it is a backslash
                self._plain("\\")
        if ch == "\n":
            self._revert()
            self._send("\n", 0)
            self.bold = self.ital = ""
            self.tick = 0
            self.prev = " "
        elif ch in "*_`":
            self.run = ch
        elif ch == "\\" and not self.tick:
            self.esc = True
        else:
            self._plain(ch)

    def _resolve(self, nxt):
        """a run of markers is complete, `nxt` is the character after it ("" at the end of the text)"""
        run, self.run = self.run, ""
        c, n = run[0], len(run)
        if c == "`":
            if not self.tick:
                self._open(("tick",), run)
                self.tick = n
            elif n == self.tick:
                self.tick = 0
                self._closed(("tick",))
            else:
                self._put(run, self._flags() | CODE)
        elif self.tick or n > 3:
            self._put(run, self._flags() | (CODE if self.tick else 0))
        else:
            can_open = nxt not in ("", " ", "\t", "\n") and not self.prev.isalnum()
            can_close = self.prev not in " \t\n" and (c == "*" or not nxt.isalnum())
            spans = ("ital",) if n == 1 else ("bold",) if n == 2 else ("bold", "ital")
            if can_close and all(getattr(self, s) == c for s in spans):
                for s in spans:
                    setattr(self, s, "")
                self._closed(spans)
            elif can_open and not any(getattr(self, s) for s in spans):
                self._open(spans, run)
                for s in spans:
                    setattr(self, s, c)
            else:
                self._put(run, self._flags())
        self.prev = c

    def finish(self):
        if self.run:
            self._resolve("")
        if self.esc:
            self.esc = False
            self._plain("\\")
        self._revert()
        self.drain()
        self.bold = self.ital = ""
        self.tick = 0
        self.prev = " "


# ----------------------------------------------------------------------------------------------- tables

_BR = re.compile(r"<br\s*/?>", re.I)


def split_row(line):
    """the cells of a pipe row: the outer pipes are dropped, \\| is a pipe inside a cell"""
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|") and not s.endswith("\\|"):
        s = s[:-1]
    return [c.replace("\\|", "|").strip() for c in re.split(r"(?<!\\)\|", s)]


def is_delim(line):
    """the |---|:---:| row under the header"""
    cells = split_row(line)
    return all(re.fullmatch(r":?-+:?", c) for c in cells)


def cell_runs(text, base=None):
    """the inline markdown of one table cell -> [(text, style)]; <br> is a line break"""
    out = []
    il = Inline(lambda t, fl: out.append((t, style_for(base, fl))), mark=lambda: len(out), rewind=lambda m: (out.__delitem__(slice(m, None)), True)[1])
    il.feed(_BR.sub("\n", text))
    il.finish()
    return out


def cut(text, width):
    """text split after at most `width` cells -> (head, tail); the head has at least one character"""
    w = 0
    for i, ch in enumerate(text):
        cw = kt_screen.char_width(ch)
        if w + cw > width and i > 0:
            return text[:i], text[i:]
        w += cw
    return text, ""


def wrap_runs(runs, width):
    """[(text, style)] -> lines of [(text, style)] no wider than `width` cells: words move whole, a word wider than a line is broken, \\n is a break"""
    lines, cur, w, gap = [], [], 0, None
    for text, st in runs:
        for tok in re.findall(r"\n|[^\S\n]+|\S+", text):
            if tok == "\n":
                lines.append(cur)
                cur, w, gap = [], 0, None
            elif tok.isspace():
                if cur:
                    gap = (" ", st)
            else:
                tw = kt_screen.str_width(tok)
                if w + (1 if gap else 0) + tw <= width:
                    if gap:
                        cur.append(gap)
                        w += 1
                    cur.append((tok, st))
                    w += tw
                else:
                    if cur:
                        lines.append(cur)
                    while tw > width:
                        head, tok = cut(tok, width)
                        lines.append([(head, st)])
                        tw = kt_screen.str_width(tok)
                    cur, w = [(tok, st)], tw
                gap = None
    lines.append(cur)
    return lines


def table_ok(rows):
    return len(rows) >= 2 and is_delim(rows[1]) and len(split_row(rows[0])) == len(split_row(rows[1]))


def layout_table(rows, avail, uni):
    """a table as lines of [(text, style)] with box borders, columns squeezed (cells wrap) to fit `avail` cells; None when even the squeezed table does not fit"""
    head = split_row(rows[0])
    n = len(head)
    aligns = ["c" if c.startswith(":") and c.endswith(":") else "r" if c.endswith(":") else "l" for c in split_row(rows[1])]
    grid = [[cell_runs(c, "bold") for c in head]] + [[cell_runs(c) for c in (split_row(r) + [""] * n)[:n]] for r in rows[2:]]
    wid = [max(1, max(max(kt_screen.str_width(l) for l in "".join(t for t, _ in row[c]).split("\n")) for row in grid)) for c in range(n)]
    budget = avail - (3 * n + 1)
    while sum(wid) > budget:
        i = wid.index(max(wid))
        if wid[i] <= MIN_COL:
            return None
        wid[i] -= 1
    b = "┌┬┐├┼┤└┴┘─│" if uni else "+++++++++-|"

    def rule(l, m, r):
        return [(b[l] + b[m].join(b[9] * (w + 2) for w in wid) + b[r], "dim")]

    wrapped = [[wrap_runs(cell, wid[c]) for c, cell in enumerate(row)] for row in grid]
    tall = any(len(cl) > 1 for row in wrapped for cl in row)
    out = [rule(0, 1, 2)]
    for r, row in enumerate(wrapped):
        for k in range(max(len(cl) for cl in row)):
            segs = [(b[10], "dim")]
            for c, cl in enumerate(row):
                line = cl[k] if k < len(cl) else []
                pad = wid[c] - sum(kt_screen.str_width(t) for t, _ in line)
                left = pad if aligns[c] == "r" else pad // 2 if aligns[c] == "c" else 0
                segs.append((" " * (1 + left), None))
                segs.extend(line)
                segs.append((" " * (1 + pad - left), None))
                segs.append((b[10], "dim"))
            out.append(segs)
        if r < len(wrapped) - 1 and (r == 0 or tall):
            out.append(rule(3, 4, 5))
    out.append(rule(6, 7, 8))
    return out


def layout_cards(rows):
    """a table that does not fit as columns: every row as 'header: value' lines, the screen wraps them"""
    head = split_row(rows[0])
    n = len(head)
    out = []
    for r in rows[2:]:
        for h, c in zip(head, (split_row(r) + [""] * n)[:n]):
            out.append(cell_runs(h, "bold") + [(": ", "bold")] + cell_runs(c))
        out.append([])
    return out[:-1]


# ----------------------------------------------------------------------------------------------- the stream

class RawFormatter:
    """a pipe (plain mode): the markdown stays as the model wrote it; only code between ``` fences is kept off the wrapping"""

    def __init__(self, scr):
        self.scr = scr
        self.in_code = False
        self.line_start = True
        self.lead = ""          # backticks at the start of a line that may become a fence
        self.fence_line = False  # the rest of a fence line (the language label)

    def _out(self, text, style=None):
        (self.scr.put_code if self.in_code else self.scr.put)(text, style)

    def feed(self, text):
        for c in text:
            if self.fence_line:
                self.scr.put_code(c, "dim")
                if c == "\n":
                    self.fence_line, self.line_start = False, True
                continue
            if self.line_start and c == "`" and len(self.lead) < 3:
                self.lead += c
                if len(self.lead) == 3:
                    self.in_code = not self.in_code
                    self.scr.put_code(self.lead, "dim")
                    self.lead, self.fence_line, self.line_start = "", True, False
                continue
            if self.lead:
                self._out(self.lead)
                self.lead = ""
            self._out(c)
            self.line_start = c == "\n"

    def finish(self):
        if self.lead:
            self._out(self.lead)
            self.lead = ""


class MarkdownStream:
    """feed(text) with whatever pieces arrive, finish() when the reply is over; everything is drawn through the Screen"""

    def __init__(self, scr, line_numbers=False, live=None):
        self.scr = scr
        self.raw_fmt = RawFormatter(scr) if scr.mode == "plain" else None
        self.line_numbers = line_numbers
        # live: the code line being written is shown as it comes (the cursor goes back to redraw it); without it (--no-anim) a code line appears when it is complete
        self.live = (kt_ui.state["anim"] == "on") if live is None else live
        self.il = Inline(self._emit, scr.mark, scr.rewind)
        self.base = None         # the left margin of the reply, read when the first piece comes (the caller sets it after creating this)
        self.st = "S"            # S line start (deciding), T text, F fence line, C code, B table row, R table line start
        self.pre = ""            # the first characters of the line while S decides
        self.style = None        # the style of the block being drawn (heading, quote)
        self.skip_sp = False     # the blank after a > is not drawn
        self.items = []          # the list items that are open: (indent, bullet column, text column), the innermost last
        self.no_table = False    # pipe lines that turned out not to be a table
        self.rows, self.tline = [], ""
        self.fence = ("`", 3, 0)  # the opening fence: its character, its length, its indent
        self.info = ""
        self.hl, self.cpre, self.c_bol = None, "", True
        self.cline, self.ccol, self.shown = "", 0, 0  # the code line being written (tabs made spaces), its width, how much of it the screen shows
        self.block, self.guess = [], False  # the finished lines of the block; its language still has to be guessed
        self.rx_close = self.rx_hold = None

    # ------------------------------------------------------------------ output
    def _emit(self, text, fl):
        self.scr.put(text, style_for(self.style, fl))

    def _sync(self):
        """draw what the inline layer holds for this piece, and the code line that is being written"""
        self.il.drain()
        if self.st == "C" and self.live:
            self._live()

    # ------------------------------------------------------------------ input
    def feed(self, text):
        if self.raw_fmt:
            self.raw_fmt.feed(text)
            return
        if self.base is None:
            self.base = self.scr.margin
        for ch in text.replace("\r", ""):
            self._ch(ch)
        self._sync()

    def _ch(self, ch):
        st = self.st
        if st == "T":
            if ch == "\n":
                self.il.push("\n")
                self.il.drain()
                self.st, self.pre, self.skip_sp = "S", "", False
            elif self.skip_sp and ch == " ":
                self.skip_sp = False
            else:
                self.skip_sp = False
                self.il.push(ch)
        elif st == "S":
            self._start(ch)
        elif st == "C":
            self._code(ch)
        elif st == "B":
            if ch == "\n":
                self.rows.append(self.tline)
                self.tline = ""
                self.st, self.pre = "R", ""
                self._row_done()
            else:
                self.tline += ch
        elif st == "R":
            if ch == " ":
                self.pre += ch
            elif ch == "|":
                self.tline, self.pre, self.st = self.pre + ch, "", "B"
            else:
                lead = self.pre
                self._table_end()
                self.pre = lead
                self._ch(ch)
        else:  # F: the rest of the opening fence line
            if ch == "\n":
                self._open_code()
            else:
                self.info += ch

    # ------------------------------------------------------------------ the start of a line
    def _classify(self, pre, eol):
        """what the line is, from its first characters: ("blank",) ("text", indent, content) ("head", level, content) ("item", indent, marker, content) ("quote", content)
        ("hr",) ("fence", char, length, info, indent) ("table", pre), or None while it is not clear yet (`eol`: the line is over, so it is clear)"""
        body = pre.lstrip(" ")
        ind = len(pre) - len(body)
        if not body:
            return ("blank",) if eol else None
        c = body[0]
        if c != "|":
            self.no_table = False
        if c == "#":
            n = len(body) - len(body.lstrip("#"))
            if n == len(body):
                return ("text", ind, body) if (eol or n > 6) else None
            return ("head", n, body[n + 1:]) if n <= 6 and body[n] == " " else ("text", ind, body)
        if c in "`~":
            n = len(body) - len(body.lstrip(c))
            if n == len(body):
                if not eol:
                    return None
                return ("fence", c, n, "", ind) if n >= 3 else ("text", ind, body)
            return ("fence", c, n, body[n:], ind) if n >= 3 else ("text", ind, body)
        if c in "-*+" and len(body) >= 2 and body[1] == " ":
            return ("item", ind, c, body[2:])
        if c in "-*_":
            s = body.rstrip(" ")
            if s == c * len(s):  # a rule, or the start of **bold** / _italic_: clear at the end of the line or at the next character
                if not eol:
                    return None
                return ("hr",) if len(s) >= 3 else ("text", ind, body)
            return ("text", ind, body)
        if c.isdigit():
            n = len(body) - len(body.lstrip("0123456789"))
            if n == len(body):
                return ("text", ind, body) if (eol or n > 9) else None
            if n <= 9 and body[n] in ".)":
                if len(body) == n + 1:
                    return ("text", ind, body) if eol else None
                if body[n + 1] == " ":
                    return ("item", ind, body[:n + 1], body[n + 2:])
            return ("text", ind, body)
        if c == ">":
            return ("quote", body[1:])
        if c == "|" and not self.no_table:
            return ("table", pre)
        return ("text", ind, body)

    def _start(self, ch):
        final = ch == ""
        eol = final or ch == "\n"
        pre = self.pre if eol else self.pre + ch
        d = self._classify(pre, eol)
        if d is None:
            self.pre = pre
            return
        self.pre = ""
        self._begin(d, eol, final)

    def _block(self, margin, style=None, gutter=None):
        """text of one kind starts: its margin, its style, its bar"""
        self.scr.set_margin(margin)
        if gutter:
            self.scr.set_gutter(*gutter)
        else:
            self.scr.set_gutter()
        self.style, self.st = style, "T"

    def _begin(self, d, eol, final):
        scr, base, kind = self.scr, self.base, d[0]
        if kind == "blank":
            if not final:
                scr.blank()
            return
        if kind == "item":
            self._item(d[1], d[2])
            content = d[3]
        elif kind == "text" and d[1] and self.items:  # an indented line under a list item goes on with the item
            self._block(self.items[-1][2])
            content = d[2]
        else:
            self.items = []
            if kind == "text":
                self._block(base)
                content = d[2]
            elif kind == "head":
                scr.set_gutter()
                scr.set_margin(base)
                scr.blank()
                self._block(base, "h%d" % min(d[1], 3))
                content = d[2]
            elif kind == "quote":
                self._block(base + 2, "quote", (base, "│" if _uni() else "|", "dim"))
                self.skip_sp = True
                content = d[1]
            elif kind == "hr":
                scr.set_gutter()
                scr.set_margin(base)
                scr.blank()
                scr.rule()
                return
            elif kind == "fence":
                self.fence, self.info, self.st = (d[1], d[2], d[4]), d[3], "F"
                if eol:
                    self._open_code()
                return
            else:  # a table may start: its lines are kept until it ends
                self.rows, self.tline, self.st = [], "", "B"
                content = d[1]
        for c in content:
            self._ch(c)
        if eol and not final:
            self._ch("\n")

    # ------------------------------------------------------------------ lists
    def _item(self, ind, marker):
        scr = self.scr
        while self.items and self.items[-1][0] > ind:
            self.items.pop()
        if self.items and self.items[-1][0] == ind:
            self.items.pop()
        bm = self.items[-1][2] if self.items else self.base
        glyph = marker if marker[0].isdigit() else (BULLETS if _uni() else BULLETS_ASCII)[len(self.items) % 3]
        tm = bm + kt_screen.str_width(glyph) + 1
        self.items.append((ind, bm, tm))
        self._block(tm)
        scr.set_margin(bm)
        scr.put(glyph, "bullet")
        scr.set_margin(tm)  # the blank after the bullet is the padding up to the text column

    # ------------------------------------------------------------------ code blocks
    def _open_code(self):
        scr = self.scr
        info = " ".join(self.info.split())  # the whole info string is shown (a file name or a title is worth keeping), its first word names the language
        lang = info.split(" ", 1)[0].strip("{}.").lower()
        self.info = ""
        scr.set_gutter()
        scr.set_margin(self.base)
        scr.blank()
        line = "─" if _uni() else "-"
        label = f"{line} {info} " if info else ""
        scr.put_code(label + line * max(0, scr.right() - len(label)), "dim")
        scr.newline()
        scr.code_reset()
        fc, fn, fi = self.fence
        e = re.escape(fc)
        self.rx_close = re.compile(" {0,%d}%s{%d,}[ \t]*" % (fi + 3, e, fn))
        self.rx_hold = re.compile(" {0,%d}%s*[ \t]*" % (fi + 3, e))
        # a label names the language; without one the block is plain while it streams and is looked at when it is over
        self.hl = kt_code.LineHighlighter(lang) if lang else None
        self.guess = not lang
        self.cline, self.ccol, self.shown = "", 0, 0
        self.block = []
        self.st, self.cpre, self.c_bol = "C", "", True

    def _strip(self, text):
        """the indent of the opening fence is not part of the code"""
        n = min(self.fence[2], len(text) - len(text.lstrip(" ")))
        return text[n:]

    def _num(self):
        return len(self.block) + 1 if self.line_numbers else None

    def _runs(self, text, keep):
        """the coloured pieces of a code line; keep: the line is finished, its state goes on to the next one (else it is only looked at)"""
        if not text:
            return []
        if self.hl is None:
            return [(text, None)]
        return self.hl.line(text) if keep else self.hl.peek(text)

    def _cput(self, text):
        """code text of the block: the characters collect in the line being written (a tab becomes the spaces up to the next stop of 4), a line break finishes it:
        coloured once, drawn, kept"""
        for ch in text:
            if ch == "\n":
                self.scr.code_line(self.cline, self._runs(self.cline, True), True, self._num(), live=self.live, marker=self.live)
                self.block.append(self.cline)
                self.cline, self.ccol, self.shown = "", 0, 0
            elif ch == "\t":
                n = 4 - self.ccol % 4
                self.cline += " " * n
                self.ccol += n
            else:
                self.cline += ch
                self.ccol += kt_screen.char_width(ch)

    def _live(self):
        """the line being written is drawn as it is, coloured as far as it goes. Only its last two rows can still change; the rows above them and the lines before it
        are settled, and their colours are not worked out again (kt_code keeps them), so a very long line costs no more per piece than a short one"""
        if not self.cline or len(self.cline) == self.shown:
            return
        start = self.scr.code_need()
        runs = self.hl.live(self.cline, start) if self.hl else [(self.cline[start:], None)]
        self.scr.code_line(self.cline, runs, False, self._num(), live=True, marker=True, start=start)
        self.shown = len(self.cline)

    def _code(self, ch):
        if not self.c_bol:
            self._cput(ch)
            self.c_bol = ch == "\n"
            return
        if ch == "\n":
            if self.rx_close.fullmatch(self.cpre):
                self._close_code()
                return
            self._cput(self._strip(self.cpre) + "\n")
            self.cpre = ""
            return
        pre = self.cpre + ch
        if self.rx_hold.fullmatch(pre):  # this line may be the closing fence: wait
            self.cpre = pre
            return
        self.cpre, self.c_bol = "", False
        self._cput(self._strip(pre))

    def _rehighlight(self):
        """a block without a label is looked at now that it is complete: when it is clearly one language its lines are drawn again with colour, in place (only when all of
        them are still on the screen)"""
        lang = kt_code.guess_language("\n".join(self.block))
        if lang:
            hl = kt_code.LineHighlighter(lang)
            self.scr.rewrite_lines([(t, hl.line(t)) for t in self.block], self.line_numbers)

    def _close_code(self):
        if self.guess and self.block and self.live:
            self._rehighlight()
        self.hl, self.guess = None, False
        self.scr.put_code(("─" if _uni() else "-") * self.scr.right(), "dim")
        self.scr.newline()
        self.st, self.cpre, self.pre = "S", "", ""

    # ------------------------------------------------------------------ tables
    def _row_done(self):
        n = len(self.rows)
        if n == 2 and not table_ok(self.rows):
            self._replay(self.rows)
        elif n >= 2:
            self.scr.status(" " * self.base + f"reading a table: {n - 2} rows")

    def _replay(self, rows):
        """pipe lines that are not a table: back through the normal path as text"""
        self.rows, self.tline = [], ""
        self.no_table, self.st, self.pre = True, "S", ""
        for r in rows:
            for c in r + "\n":
                self._ch(c)

    def _table_end(self):
        rows, self.rows, self.tline = self.rows, [], ""
        self.st = "S"
        if not table_ok(rows):
            self._replay(rows)
            return
        scr = self.scr
        lines = layout_table(rows, scr.right() - self.base, _uni()) or layout_cards(rows)
        scr.set_gutter()
        scr.set_margin(self.base)
        scr.blank()
        for segs in lines:
            for text, style in segs:
                scr.put(text, style)
            scr.newline()

    # ------------------------------------------------------------------ the end
    def finish(self):
        if self.raw_fmt:
            self.raw_fmt.finish()
            return
        st = self.st
        if st == "S":
            if self.pre:
                self._start("")
        elif st == "F":
            self._open_code()
        elif st == "C":
            if self.cpre and self.c_bol and self.rx_close.fullmatch(self.cpre):  # the answer ends right after the closing fence, no line break
                self._close_code()
            else:
                if self.cpre:
                    self._cput(self._strip(self.cpre))
                    self.cpre = ""
                if self.cline:  # the block was cut off in the middle of a line: it is shown as it is
                    self.scr.code_line(self.cline, self._runs(self.cline, True), False, self._num(), live=self.live, marker=self.live)
                    self.scr.code_end()
                    self.cline, self.ccol, self.shown = "", 0, 0
        elif st == "B":
            if self.tline.strip():
                self.rows.append(self.tline)
            self._table_end()
        elif st == "R":
            self._table_end()
        self._sync()
        self.il.finish()
        self.hl = None
        self.scr.set_gutter()
        self.scr.set_margin(self.base or 0)
        self.st, self.pre = "S", ""
