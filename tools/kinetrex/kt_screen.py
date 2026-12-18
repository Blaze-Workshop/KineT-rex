"""kt_screen - the one place the chat draws to the terminal (stdlib only).

Everything the chat shows goes through a Screen: replies, hints, the speed line, errors, the prompt box. There is no other print path in the chat, so a fix here
(width, wrapping, styles, layout) is a fix everywhere.

  width    read from the terminal on every call (cached 50 ms, Windows sends no resize event), the whole width is used, one column stays free at the right;
           there is no cap (an optional max_width exists, off by default)
  wrap     by display width (wide characters count 2, combining ones 0), ANSI colour codes count 0, a word that does not fit moves to the next line as a
           whole, a word longer than a line is broken; the wrap column is tracked character by character while the text streams in, nothing waits for a full line
  code     code_line() wraps a long code line under itself (its own indent + 2, a dim marker), a row that is settled is never drawn again; put_code() (the rules
           around a block) clips; the text itself is untouched, /copy gives the real lines
  resize   text printed before a resize stays as it is, only new text uses the new width
  modes    "pinned": a scroll region (DECSTBM) rows 1..H-3 for the text and a bar drawn at the ABSOLUTE rows H-2..H (border, input, status), however short
           the text is; the bar is drawn with the text cursor saved and restored (ESC 7 / ESC 8) and only when a row of it changed;
           "simple": the prompt box follows the text (relative cursor movement; the classic console window); "line": no cursor movement at all, a word is held
           until it is complete and then written where it fits (--no-anim); "plain": no ANSI at all and no wrapping (pipes, files)
"""

import os
import re
import shutil
import sys
import textwrap
import threading
import time
import unicodedata

import kt_ui

SGR_RE = re.compile(r"\x1b\[[0-9;]*m")
ANSI_RE = re.compile(r"\x1b\[[0-9;?<>]*[A-Za-z@`]")


def char_width(ch):
    """display width of one character in terminal cells: 0 for combining and zero-width ones, 2 for wide (CJK, emoji presentation), else 1"""
    o = ord(ch)
    if o < 32 or 0x7F <= o < 0xA0:
        return 0
    if o < 0x300:
        return 1
    if o in (0x200B, 0x200C, 0x200D, 0x2060, 0xFE0E, 0xFE0F) or unicodedata.category(ch) in ("Mn", "Me", "Cf"):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def str_width(s):
    """display width of a string; ANSI escape sequences count 0"""
    return sum(char_width(c) for c in ANSI_RE.sub("", s))


def clip_ansi(s, width):
    """the string cut to `width` cells; escape sequences are kept whole and cost nothing"""
    out, w, i = [], 0, 0
    while i < len(s):
        m = ANSI_RE.match(s, i)
        if m:
            out.append(m.group(0))
            i = m.end()
            continue
        cw = char_width(s[i])
        if w + cw > width:
            break
        out.append(s[i])
        w += cw
        i += 1
    return "".join(out) + ("\x1b[0m" if "\x1b" in s else "")


# ----------------------------------------------------------------------------------------------- styles

STYLES = {  # name -> (kt_ui role, bold)
    "dim": ("dim", False), "bold": ("title", True), "accent": ("accent", False), "title": ("title", False), "user": ("title", True),
    "h1": ("accent", True), "h2": ("accent", True), "h3": ("title", True), "kw": ("b", False), "str": ("ok", False), "num": ("warn", False),
    "com": ("dim", False), "tag": ("b", False), "code": ("warn", False), "bullet": ("accent", False), "quote": ("dim", False), "think": ("dim", False),
    "warn": ("warn", False), "bad": ("bad", False), "ok": ("ok", False),
}
_SGR_CACHE = {}


def sgr(style):
    """the ANSI prefix of a style name ("dim", "bold", "kw+italic", ...); empty when colour is off or the style is unknown"""
    if not style or not kt_ui.state["color"]:
        return ""
    key = (style, kt_ui.state["theme"], kt_ui.state["code_theme"])
    if key not in _SGR_CACHE:
        out = ""
        for part in style.split("+"):
            if part == "italic":
                out += "\x1b[3m"
            elif part == "underline":
                out += "\x1b[4m"
            elif part.startswith("c."):  # a token of a code block: coloured by the code theme
                out += kt_ui.code_sgr(part[2:])
            elif part in STYLES:
                role, bold = STYLES[part]
                out += kt_ui.paint("\x00", role, bold).partition("\x00")[0]
        _SGR_CACHE[key] = out
    return _SGR_CACHE[key]


def clear_screen(write):
    """an empty screen with the cursor at the top (ESC[2J, ESC[H): what the shell had on the screen is not shown any more. The scrollback is kept (no ESC[3J)
    and the normal screen stays in use (no alternate screen), so copying text and scrolling back work as before"""
    write("\x1b[0m\x1b[2J\x1b[H")


def _console():
    """(kernel32, handle of the console output) on Windows, else None"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.GetStdHandle.restype = ctypes.c_void_p
        h = k.GetStdHandle(-11)
        return (k, ctypes.c_void_p(h)) if h not in (None, 0, -1) else None
    except Exception:
        return None


def console_kind():
    """what hosts this console on Windows: "conpty" (a pseudo console: Windows Terminal, VS Code and any other terminal, also when Windows Terminal took the
    window over as the default terminal, which does NOT set WT_SESSION), "conhost" (the classic console window), None (not Windows, or no console)"""
    if os.name != "nt":
        return None
    try:
        import ctypes
        k, u = ctypes.windll.kernel32, ctypes.windll.user32
        k.GetConsoleWindow.restype = ctypes.c_void_p
        hwnd = k.GetConsoleWindow()
        if not hwnd:
            return None
        buf = ctypes.create_unicode_buffer(128)
        u.GetClassNameW(ctypes.c_void_p(hwnd), buf, 128)
        return {"PseudoConsoleWindow": "conpty", "ConsoleWindowClass": "conhost"}.get(buf.value, buf.value or None)
    except Exception:
        return None


def console_cursor():
    """(row, column) of the cursor in the visible window, 0-based column, 1-based row, read from the console itself (Windows); None elsewhere. A resize can move
    the text (the terminal re-wraps it), so after one the renderer takes the cursor from here instead of trusting its own count"""
    c = _console()
    if c is None:
        return None
    import ctypes
    from ctypes import wintypes

    class INFO(ctypes.Structure):
        _fields_ = [("size", wintypes._COORD), ("cursor", wintypes._COORD), ("attr", wintypes.WORD), ("window", wintypes.SMALL_RECT), ("max", wintypes._COORD)]
    info = INFO()
    k, h = c
    if not k.GetConsoleScreenBufferInfo(h, ctypes.byref(info)):
        return None
    return info.cursor.Y - info.window.Top + 1, info.cursor.X


# ----------------------------------------------------------------------------------------------- the screen

class Screen:
    """text output with wrapping that follows the terminal. write(str) receives the ANSI text (default: stdout), size_fn() returns (columns, rows)."""

    def __init__(self, write=None, size_fn=None, mode="simple", max_width=None, first_row=1, fullscreen=False):
        self.real_console = write is None  # writes to this process's console: its cursor can be read back (console_cursor)
        self._term = write or self._stdout_write  # the terminal
        self._size_fn = size_fn or (lambda: tuple(shutil.get_terminal_size((80, 24))))
        self.mode = mode
        self.max_width = max_width
        self._lock = threading.RLock()
        self._buf = []
        self._cols, self._rows = self._size_fn()
        self._t_poll = 0.0
        self.resized = False
        self.margin = 0
        self.gutter = None           # (column, char, style): drawn inside the margin at the start of every line, wrapped ones too (the bar of a quote)
        self.col = 0                 # cells printed on the current line, margin included
        self.word = []               # (char, sgr, width) of the word being written, to move it when it does not fit
        self.word_w = 0
        self.word_col = 0
        self.soft = False            # the current line continues a wrapped one: spaces at its start are dropped
        self.blank_lines = 0         # empty lines since the last text
        self.line_has_text = False
        self.cur_inline = ""         # colour codes that came inside the text itself
        self._emitted = ""           # attributes the terminal is in right now
        self.clipped = False
        self.status_on = False
        self.cl = None               # the code line being drawn (code_line), and the rows each finished line of the code block took
        self.code_log = []
        self.nl = 0                  # line breaks so far: how far back a mark() is
        self.held, self.held_w = [], 0  # line mode: the characters of the word being written, not on the screen yet
        # the pinned layout
        self.row = max(1, first_row)  # the row (1-based) of the output cursor
        self.bar_h = 3
        self.region_bottom = self._rows - self.bar_h
        self.pinned_on = False
        self._bar_drawn = None       # ((columns, rows), the bar's rows as drawn): only rows that change are drawn again
        # the fullscreen layout (pinned only): the alternate screen, with a model of it (kt_vt.Shadow) that gives the chat a scrollback of its own
        self.fullscreen = bool(fullscreen)
        self.shadow = None           # the model: what the terminal shows, and the rows that scrolled off the top
        self.back = 0                # how many rows the view is scrolled back from the live screen (0: the live screen)
        self._view_dirty = False     # the view that is scrolled back shows rows that new text changed
        self._t_view = 0.0
        self._alt = False            # the alternate screen is on
        self.sel = None              # the text selected with the mouse: {"a": (row number, column), "b": (row number, column), "drag": bool, "moved": bool}

    @staticmethod
    def _stdout_write(s):
        sys.stdout.write(s)
        sys.stdout.flush()

    # ------------------------------------------------------------------ size
    POLL_S = 0.1  # the size is read at most every 100 ms (a program that writes to the console gets no resize signal)

    def _poll(self):
        now = time.perf_counter()
        if now - self._t_poll < self.POLL_S:
            return
        self._t_poll = now
        try:
            cols, rows = self._size_fn()
        except Exception:
            return
        if (cols, rows) != (self._cols, self._rows):
            self._cols, self._rows = cols, rows
            self.resized = True

    def cols(self):
        with self._lock:
            self._poll()
            return min(self._cols, self.max_width) if self.max_width else self._cols

    def rows(self):
        with self._lock:
            self._poll()
            return self._rows

    def right(self):
        """the first column that may not be used: everything but one column at the right is available"""
        if self.mode == "plain":
            return 1 << 30
        return max(12, self.cols() - 1)

    def set_margin(self, n):
        with self._lock:
            self.margin = max(0, n)

    def set_gutter(self, col=None, char="│", style="dim"):
        """a character in the margin at column `col` on every line that is printed from now on; set_gutter() switches it off"""
        with self._lock:
            self.gutter = None if col is None else (col, char, style)

    # ------------------------------------------------------------------ raw output
    def raw(self, seq):
        """an escape sequence that is not text (cursor movement, erase); in plain and line mode nothing is written"""
        if self.mode not in ("plain", "line"):
            with self._lock:
                self._w(seq)

    def _w(self, s):
        self._buf.append(s)
        if len(self._buf) > 512:
            self.flush()

    def flush(self):
        with self._lock:
            if self._buf:
                s = "".join(self._buf)
                self._buf = []
                self._emit(s, text=True)

    def _emit(self, s, text=False):
        """what goes to the terminal passes here. Fullscreen: the model of the screen learns it first; while the view is scrolled back the text is only learnt (it is drawn
        when the view comes back to the bottom) and the rows that go into the history keep the view where it is; the bar and the layout still go through"""
        sh = self.shadow
        if sh is None:
            self._term(s)
            return
        sh.feed(s)
        added = sh.take_scrolled()
        if self.back:
            self.back = min(self.back + added, len(sh.hist))
            if text:
                self._view_dirty = self.back < self.region_bottom  # the view shows rows of the live text: they may have changed
                return
        self._term(s)

    def _set_attr(self, sg):
        if self.mode == "plain":
            return
        if sg != self._emitted:
            self._w("\x1b[0m" + sg if self._emitted else sg)
            self._emitted = sg

    def _reset_attr(self):
        if self._emitted and self.mode != "plain":
            self._w("\x1b[0m")
        self._emitted = ""

    # ------------------------------------------------------------------ text
    def put(self, text, style=None):
        """streaming text: wrapped to the current width, colour codes inside it allowed; a newline character starts a line"""
        base = sgr(style) if self.mode != "plain" else ""
        with self._lock:
            self._poll()
            self.clear_status()
            for tok in re.split(r"(\x1b\[[0-9;]*m)", text):
                if SGR_RE.fullmatch(tok):
                    self.cur_inline = "" if tok in ("\x1b[0m", "\x1b[m") else self.cur_inline + tok
                    continue
                for ch in tok:
                    self._cell(ch, base + self.cur_inline)

    def _pad_margin(self):
        if self.col < self.margin:
            self._set_attr("")
            g = self.gutter
            if g and self.mode != "plain" and self.col <= g[0] < self.margin:
                self._w(" " * (g[0] - self.col))
                self._set_attr(sgr(g[2]))
                self._w(g[1])
                self._set_attr("")
                self._w(" " * (self.margin - g[0] - 1))
            else:
                self._w(" " * (self.margin - self.col))
            self.col = self.margin

    def _print(self, ch, sg, w, word=True):
        self._pad_margin()
        if word and not self.word:
            self.word_col = self.col
        self._set_attr(sg)
        self._w(ch)
        self.col += w
        self.line_has_text = True
        self.blank_lines = 0
        if word:
            self.word.append((ch, sg, w))
            self.word_w += w

    def _end_word(self):
        self.word, self.word_w = [], 0

    def _cell(self, ch, sg):
        if ch == "\n":
            self._end_word()
            self._newline(soft=False)
            return
        if ch == "\r":
            return
        if ch == "\t":
            for _ in range(4 - (self.col % 4)):
                self._cell(" ", sg)
            return
        w = char_width(ch)
        if self.mode == "line":  # no cursor movement: the word waits until it is complete, then goes where it fits
            if ch == " ":
                self._release()
                if self.col == 0 and self.soft:
                    return
                if self.col + 1 > self.right():
                    self._newline(soft=True)
                    return
                self._print(ch, sg, 1, word=False)
            elif w == 0:
                if self.held:
                    self.held[-1] = (self.held[-1][0] + ch, self.held[-1][1], self.held[-1][2])
            else:
                self.held.append((ch, sg, w))
                self.held_w += w
            return
        if w == 0:  # combining or zero width: it belongs to the character before
            if self.col > 0:
                self._w(ch)
            return
        if ch == " ":
            self._end_word()
            if self.col == 0 and self.soft:
                return
            if self.col + 1 > self.right():
                self._newline(soft=True)
                return
            self._print(ch, sg, 1, word=False)
            return
        if self.col + w > self.right():
            self._overflow(w)
        self._print(ch, sg, w)

    def _release(self):
        """line mode: the word that was held back is written now, on this line when it fits, else on the next one (a word longer than a line breaks at the edge)"""
        if not self.held:
            return
        cells, w = self.held, self.held_w
        self.held, self.held_w = [], 0
        self._pad_margin()
        if self.col + w > self.right() and self.col > self.margin and w <= self.right() - self.margin:
            self._newline(soft=True)
        for ch, sg, cw in cells:
            if self.col + cw > self.right():
                self._newline(soft=True)
            self._print(ch, sg, cw, word=False)

    def _overflow(self, w):
        """a character does not fit: move the word that is being written to the next line when it fits there, else break the line here"""
        avail = self.right() - self.margin
        if self.word and self.word_col > self.margin and self.word_w + w <= avail:
            n, cells = self.word_w, self.word
            self._end_word()
            self._w(f"\x1b[{n}D\x1b[K")  # take the word back
            self.col -= n
            self._newline(soft=True)
            for ch, sg, cw in cells:
                self._print(ch, sg, cw)
        else:
            self._end_word()
            self._newline(soft=True)

    def _newline(self, soft):
        self._release()
        self._reset_attr()
        self._w("\r\n")
        self.nl += 1
        if self.pinned_on:
            self.row = min(self.row + 1, self.region_bottom)
        self.blank_lines = self.blank_lines + 1 if not self.line_has_text else 0
        self.line_has_text = False
        self.col = 0
        self.soft = soft
        self.clipped = False

    # ------------------------------------------------------------------ back in the line being written (a ** that turned out not to open anything)
    def mark(self):
        """a point in the text that rewind() can come back to: the start of the word being written (its characters so far go back with it)"""
        with self._lock:
            return {"nl": self.nl, "col": self.word_col if self.word else self.col, "word": list(self.word), "soft": self.soft, "has": self.line_has_text,
                    "blank": self.blank_lines}

    def rewind(self, m):
        """come back to a mark in the line being written: what was drawn after it is erased (the rows under it too, up to the cursor) and the text goes on from
        there, as if nothing had come after it. False when there is no screen (plain) or the mark has scrolled out of reach"""
        with self._lock:
            if self.mode in ("plain", "line") or m is None:
                return False
            d = self.nl - m["nl"]
            if d >= (self.row if self.pinned_on else self.rows()):
                return False
            self._poll()
            self.clear_status()
            self._reset_attr()
            if d:
                self._w("\r\x1b[2K" + "\x1b[A\x1b[2K" * (d - 1) + "\x1b[A")
                if self.pinned_on:
                    self.row -= d
            self._w("\r" + (f"\x1b[{m['col']}C" if m["col"] else "") + "\x1b[K")
            self.col, self.soft, self.line_has_text, self.blank_lines, self.nl = m["col"], m["soft"], m["has"], m["blank"], m["nl"]
            self.word, self.word_w, self.clipped = [], 0, False
            for ch, sg, w in m["word"]:
                self._print(ch, sg, w)
            return True

    def newline(self):
        """end the current line (a hard break)"""
        with self._lock:
            self.clear_status()
            self._end_word()
            self._newline(soft=False)

    def blank(self):
        """make sure the last thing on screen is exactly one empty line"""
        with self._lock:
            self.clear_status()
            self._release()
            if self.line_has_text or self.col > 0:
                self._end_word()
                self._newline(soft=False)
            if self.blank_lines == 0:
                self._newline(soft=False)

    def line(self, text="", style=None):
        """a whole line (wrapped if it is long), then the line break"""
        with self._lock:
            if text:
                self.put(text, style)
            self.newline()

    def rule(self, style="dim"):
        """a border line over the whole width"""
        with self._lock:
            self._release()
            if self.col > 0:
                self.newline()
            m, self.margin = self.margin, 0
            self.line(("─" if kt_ui.state["glyphs"] != "ascii" else "-") * (self.right() if self.mode != "plain" else 40), style)
            self.margin = m

    def box(self, text, role="warn", margin=2):
        """a notice in a box: dark ink on the colour of `role` (the warning colour is yellow), a space of padding at each end. Only a notice that fits on one row is a box; a
        longer one, and any notice without colour (or in a theme that has none for the role), is a plain line of that colour"""
        c = (kt_ui.THEMES.get(kt_ui.state["theme"]) or {}).get(role)
        if not c or not kt_ui.state["color"] or self.mode == "plain":
            with self._lock:
                self.set_margin(margin)
                self.line(text, role)
            return
        with self._lock:
            self._poll()
            rows = [r for part in text.split("\n") for r in (textwrap.wrap(part, max(8, self.right() - margin - 2)) or [""])]
            if len(rows) > 1:  # a long notice in a box is heavy: it stays yellow text
                self.set_margin(margin)
                self.line(text, role)
                return
            w = max(str_width(r) for r in rows)
            paint = "\x1b[38;2;12;12;12m\x1b[48;2;%d;%d;%dm" % tuple(int(v) for v in c)
            self.set_margin(margin)
            for r in rows:
                self.put(f"{paint} {r}{' ' * (w - str_width(r))} \x1b[0m")
                self.newline()

    def hint(self, text, indent=None):
        """a dim advice line with an arrow; wrapped under itself"""
        arrow = "→ " if kt_ui.state["glyphs"] != "ascii" else "-> "
        with self._lock:
            m = self.margin
            self.margin = m if indent is None else indent
            self.line(arrow + text, "dim")
            self.margin = m

    def put_code(self, text, style=None):
        """text that is not wrapped (the rules and the label of a code block, code in a pipe): a line wider than the screen is clipped at the right edge with an
        ellipsis; tabs become spaces"""
        base = sgr(style) if self.mode != "plain" else ""
        with self._lock:
            self._poll()
            self.clear_status()
            self._release()
            margin, self.margin = self.margin, 0  # code starts at the left edge, exactly as written (copying it from the screen must give a working program)
            try:
                self._code_chars(text, base)
            finally:
                self.margin = margin

    def _code_chars(self, text, base):
        for ch in text:
            if ch == "\n":
                self._end_word()
                self._newline(soft=False)
                continue
            if ch == "\r":
                continue
            for c in (" " * (4 - self.col % 4) if ch == "\t" else ch):
                w = char_width(c)
                if w == 0:
                    if not self.clipped and self.col > 0:
                        self._w(c)
                    continue
                if self.clipped:
                    continue
                if self.col + w > self.right():
                    self.clipped = True
                    if self.mode != "plain":
                        self._w("\x1b[D")
                        self._set_attr(sgr("dim"))
                        self._w("…")
                    continue
                self._print(c, base, w, word=False)

    def text_rows(self):
        """the number of rows the text can use: the scroll region of the pinned layout, else the whole window"""
        return self.region_bottom if self.pinned_on else self.rows()

    # ------------------------------------------------------------------ code lines: wrapped under themselves; a row that is settled is never drawn again
    BREAK_AT = ";, {("  # a full row breaks after the last of these in its last BREAK_WINDOW cells, else at the exact column
    BREAK_WINDOW = 20

    @classmethod
    def code_rows(cls, text, start, w, wc):
        """the rows of a code line from the row that starts at `start` on, as [(start, end)]; the last one ends with the text. w is the room of the row at `start`,
        wc that of the rows after it. A blank that does not fit is where the row breaks (it is not drawn, as in any soft wrap). Where a row breaks depends only on
        the characters up to the one after the break, so a row does not move once the line is two characters past it"""
        out, a, n = [], start, len(text)
        while True:
            used, i, brk, brk_w = 0, a, -1, 0
            while i < n:
                cw = char_width(text[i])
                if used + cw > w:
                    break
                used += cw
                if text[i] in cls.BREAK_AT:
                    brk, brk_w = i, used
                i += 1
            if i >= n:
                out.append((a, n))
                return out
            if text[i] == " " and i + 1 < n:
                out.append((a, i))
                a, w = i + 1, wc
                continue
            b = brk + 1 if brk >= a and brk_w >= w - cls.BREAK_WINDOW else max(i, a + 1)
            out.append((a, b))
            a, w = b, wc

    @staticmethod
    def _hang(text, w0):
        """the indent of the rows that continue a code line: the line's own indent + 2, at most half of the row"""
        return min(len(text) - len(text.lstrip(" ")) + 2, max(2, w0 // 2))

    def code_reset(self):
        """a code block starts: no line is being drawn, no rows are logged"""
        with self._lock:
            self.cl, self.code_log = None, []

    def code_end(self):
        """the line being drawn stays as it is (the answer was cut off in the middle of it)"""
        with self._lock:
            self.cl = None

    def code_need(self):
        """the character of the line being drawn from which code_line() needs its colours: the start of the first row that may still be drawn again"""
        cl = self.cl
        return 0 if cl is None else cl["rows"][max(0, len(cl["rows"]) - 2)][0]

    def _code_prefix(self, cl, r):
        """what stands before the text of row r of a code line: its number on the first row (a blank as wide on the others), on the rows that continue it the hanging
        indent with the dim marker"""
        out = []
        if cl["number"] is not None:
            out.append((f"{cl['number']:>3} ", sgr("dim")) if r == 0 else ("    ", ""))
        if r > 0:
            h = cl["hang"]
            out += [(" " * (h - 2), ""), (cl["mark"], sgr("dim")), (" ", "")] if cl["marker"] else [(" " * h, "")]
        return out

    def _code_paint(self, cl, r, cells, c, tidy=True):
        """draw row r of a code line (the cursor is on that row) from its cell c on, and erase what stood after it; cells = [(char, sgr, width)]. Without `tidy` the
        row is new and the cursor at its start: no carriage return, nothing to erase (--no-anim writes only text and line breaks)"""
        pre = self._code_prefix(cl, r)
        col = sum(str_width(t) for t, _ in pre)
        self._reset_attr()
        if c == 0:
            if tidy:
                self._w("\r")
            for t, s in pre:
                self._set_attr(s)
                self._w(t)
        else:
            col += sum(cw for _, _, cw in cells[:c])
            self._w("\r" + (f"\x1b[{col}C" if col else ""))
        for ch, s, cw in cells[c:]:
            self._set_attr(s)
            self._w(ch)
            col += cw
        self._reset_attr()
        if tidy:
            self._w("\x1b[K")
        self.col = col
        self.line_has_text = True
        self.blank_lines = 0

    def code_line(self, text, runs, final, number=None, live=True, marker=True, start=0):
        """one line of a code block. text: the line as far as it has come (tabs already spaces); runs = [(text, style)]: its colours from character `start` on.
        The line wraps under itself: a full row breaks after the last ; , space { ( in its last 20 cells (else at the edge), the rows that continue it are indented by
        the line's own indent + 2 and start with a dim marker (none without `marker`, as with --no-anim). number: a dim line number on its first row only.
        live: the line is drawn as it grows (call again with more of it, `start` = code_need()); only its last two rows are ever drawn again, to move a word that no
        longer fits or to fix a colour, the rows above them are settled. Without live the line is drawn once. final ends the line."""
        with self._lock:
            self._poll()
            self.clear_status()
            self._release()
            if self.mode == "line":  # no cursor movement: the line is drawn once it is complete, its rows only go down
                live = marker = False
            margin, self.margin = self.margin, 0
            try:
                if self.mode == "plain":  # a pipe: the line as it is, once
                    if final or not live:
                        self._w((f"{number:>3} " if number is not None else "") + text)
                        self.line_has_text = self.line_has_text or bool(text)
                        if final:
                            self._newline(soft=False)
                    return
                cl = self.cl if live else None
                if cl is None:
                    w0 = max(8, self.right() - (4 if number is not None else 0))
                    cl = {"rows": [(0, 0)], "drawn": [], "on": 1, "cur": 0, "number": number, "w0": w0, "hang": None, "marker": marker,
                          "mark": kt_ui.state.get("wrap_marker") or ">"}
                    if live:
                        self.cl = cl
                sg = []
                for t, s in runs:
                    sg.extend([sgr(s)] * len(t))
                rows, w0 = cl["rows"], cl["w0"]
                hang = cl["hang"] if cl["hang"] is not None else self._hang(text, w0)
                wc = max(4, w0 - hang)
                k0 = max(0, len(rows) - 2)  # the rows before this one are settled: they are not laid out or drawn again
                new = rows[:k0] + self.code_rows(text, rows[k0][0], w0 if k0 == 0 else wc, wc)
                if len(new) > 1:
                    cl["hang"] = hang
                last = len(new) - 1
                for r in range(k0, len(new)):
                    a, b = new[r]
                    cells = [(text[i], sg[i - start] if 0 <= i - start < len(sg) else "", char_width(text[i])) for i in range(a, b)]
                    old = cl["drawn"][r] if r < len(cl["drawn"]) else None
                    if old == cells:
                        continue
                    c = 0
                    if old is not None:
                        while c < len(old) and c < len(cells) and old[c] == cells[c]:
                            c += 1
                        while 0 < c < len(cells) and cells[c][2] == 0:  # a combining mark goes with the character before it
                            c -= 1
                    if r < cl["cur"]:
                        d = cl["cur"] - r
                        if self.pinned_on and self.row - d < 1:  # that row has scrolled out of the region: it stays as it is
                            continue
                        self._reset_attr()
                        self._w(f"\x1b[{d}A")
                        if self.pinned_on:
                            self.row -= d
                        cl["cur"] = r
                    while cl["cur"] < r:
                        if cl["cur"] + 1 < cl["on"]:
                            self._reset_attr()
                            self._w("\x1b[B")
                            if self.pinned_on:
                                self.row += 1
                        else:
                            self._newline(soft=True)
                            cl["on"] += 1
                        cl["cur"] += 1
                    self._code_paint(cl, r, cells, c if old is not None else 0, tidy=live)
                    if r < len(cl["drawn"]):
                        cl["drawn"][r] = cells
                    else:
                        cl["drawn"].append(cells)
                if cl["cur"] < last:  # a row above changed, the last one did not: back to the end of the line
                    d = last - cl["cur"]
                    self._reset_attr()
                    self._w(f"\x1b[{d}B")
                    if self.pinned_on:
                        self.row += d
                    cl["cur"] = last
                    self.col = sum(str_width(t) for t, _ in self._code_prefix(cl, last)) + sum(cw for _, _, cw in cl["drawn"][last])
                    self._w("\r" + (f"\x1b[{self.col}C" if self.col else ""))
                cl["rows"] = new
                if final:
                    self._newline(soft=False)
                    self.code_log.append((len(new), w0, cl["hang"], marker))
                    self.cl = None
            finally:
                self.margin = margin

    def rewrite_lines(self, lines, numbered=False):
        """draw the finished lines of the code block again, e.g. now with colour (the text is the same): lines = [(text, runs)], the last ones drawn, the cursor at the
        start of the row below them; it ends there again. Only when all their rows are still on the screen and the width is the one they were drawn with: True when done"""
        with self._lock:
            if self.mode in ("plain", "line") or not lines or self.cl is not None or len(self.code_log) < len(lines):
                return False
            log = self.code_log[-len(lines):]
            w0 = max(8, self.right() - (4 if numbered else 0))
            plans = []
            for i, ((text, runs), (n_rows, w_then, hang, marker)) in enumerate(zip(lines, log)):
                if w_then != w0:
                    return False
                h = hang if hang is not None else self._hang(text, w0)
                rows = self.code_rows(text, 0, w0, max(4, w0 - h))
                if len(rows) != n_rows:
                    return False
                cl = {"number": i + 1 if numbered else None, "hang": h, "marker": marker, "mark": kt_ui.state.get("wrap_marker") or ">"}
                plans.append((text, runs, rows, cl))
            total = sum(len(p[2]) for p in plans)
            if total > self.text_rows() - 3:
                return False
            self._poll()
            self.clear_status()
            self._reset_attr()
            self._w(f"\x1b[{total}A")
            if self.pinned_on:
                self.row = max(1, self.row - total)
            for text, runs, rows, cl in plans:
                sg = []
                for t, s in runs:
                    sg.extend([sgr(s)] * len(t))
                for k, (a, b) in enumerate(rows):
                    self._code_paint(cl, k, [(text[i], sg[i] if i < len(sg) else "", char_width(text[i])) for i in range(a, b)], 0)
                    self._newline(soft=k < len(rows) - 1)
            return True

    # ------------------------------------------------------------------ a transient line (the quiet spinner)
    def status(self, text):
        """a line that is replaced by the next output: only on an empty line, cut to the width (a wrapped one could not be erased); plain and line mode print
        nothing"""
        if self.mode in ("plain", "line"):
            return
        with self._lock:
            if self.col != 0:
                return
            self._set_attr("")
            self._w("\r" + sgr("dim") + clip_ansi(text, self.right()) + "\x1b[0m\x1b[K")
            self._emitted = ""
            self.status_on = True
            self.flush()

    def clear_status(self):
        if self.status_on:
            self.status_on = False
            self._w("\r\x1b[K")

    # ------------------------------------------------------------------ the pinned layout: text above, the bar at the bottom rows of the screen
    def start_pinned(self):
        """the scroll region for the text (rows 1..H-3 at first) and the bar under it at fixed rows; the output goes on at self.row (under the banner) and the
        rows below it are cleared, so the bar stands at the bottom however little text there is. Call set_bar() next."""
        with self._lock:
            self.flush()
            self.pinned_on = True
            self.mode = "pinned"
            self._poll()
            self.region_bottom = max(1, self._rows - self.bar_h)
            if self.fullscreen:  # the alternate screen: nothing of the shell shows, the shell comes back when the chat ends; the text starts at the top
                from kt_vt import Shadow
                self.shadow, self._alt, self.back = Shadow(self._cols, self._rows), True, 0
                self.row, self.col = 1, 0
                self._term("\x1b[?1049h\x1b[0m\x1b[2J\x1b[H")
            self.row = max(1, min(self.row, self.region_bottom))
            self._bar_drawn = None
            # cursor hidden (the input draws its own caret); setting the region homes the cursor, so it is put back where the text goes on
            self._emit(f"\x1b[?25l\x1b[1;{self.region_bottom}r\x1b[{self.row};{self.col + 1}H\x1b[J")

    def set_bar(self, lines):
        """draw the bar: `lines` (styled) are the last rows of the screen, absolute rows H-n+1..H, the last one at the bottom. The text cursor is saved and restored
        around the drawing (ESC 7 / ESC 8): a reply that is being written never moves. Only rows that changed are drawn again, all of them after a resize.
        A different height moves the bottom of the text region: when the bar grows the text is scrolled up so that its last lines stay visible, when it shrinks
        the rows it gives back are cleared"""
        with self._lock:
            self.flush()
            self._poll()
            rows, cols = self._rows, self._cols
            n = len(lines)
            new_r = max(1, rows - n)
            if self.back and (n != self.bar_h or new_r != self.region_bottom or self._bar_drawn is None or self._bar_drawn[0] != (cols, rows)):
                self._snap()  # the text region changes (the list opens, a longer input): the view comes back to the bottom first
            drawn = [clip_ansi(line, max(1, cols - 1)) for line in lines]
            out = ["\x1b7"]
            if self._bar_drawn is None or self._bar_drawn[0] != (cols, rows) or n != self.bar_h or new_r != self.region_bottom:
                old_r = self.region_bottom
                up = 0
                if new_r < old_r:  # the bar grows: it takes the empty rows under the text first, the text moves up only by what is still missing
                    up = max(0, self.row - new_r)
                    if up:
                        # scroll the old region up by line feeds at its bottom margin (every terminal does this; ESC[nS is not understood everywhere)
                        out.append(f"\x1b[1;{old_r}r\x1b[{old_r};1H" + "\n" * up)
                        self.row = max(1, self.row - up)
                out.append(f"\x1b[1;{new_r}r")
                for r in range(min(old_r, new_r) + 1, rows + 1):  # the rows of the bar, and the rows it gave back to the text
                    out.append(f"\x1b[{r};1H\x1b[2K" + (drawn[r - new_r - 1] if r > new_r else ""))
                out.append("\x1b8")
                if up:
                    out.append(f"\x1b[{up}A")  # the text the cursor stood at moved up
                self.region_bottom, self.bar_h = new_r, n
                self.row = min(self.row, new_r)
            else:
                old = self._bar_drawn[1]
                changed = [i for i in range(n) if drawn[i] != old[i]]
                if not changed:
                    return
                for i in changed:
                    out.append(f"\x1b[{new_r + 1 + i};1H\x1b[2K" + drawn[i])
                out.append("\x1b8")
            self._bar_drawn = ((cols, rows), drawn)
            self._emit("".join(out))

    def take_resized(self):
        """True once after the terminal size changed (the pinned layout then needs relayout() and a new bar)"""
        with self._lock:
            self._poll()
            r, self.resized = self.resized, False
            return r

    def relayout(self):
        """after a resize: the region is set again for the new height and the bar goes to the new bottom (the caller draws it: set_bar). Text already on the
        screen is left as the terminal shows it, it is not wrapped again. The terminal may have moved the text while it resized, so the cursor is read from the
        console where that is possible; when it is now under the new region, the text is scrolled up to end at the region's last row. Everything under the text
        cursor is cleared: the bar of the old size may stand there"""
        with self._lock:
            self.flush()
            self._poll()
            if self.shadow is not None:
                self._relayout_fullscreen()
                return
            rows, cols = self._rows, self._cols
            rb = max(1, rows - self.bar_h)
            old_row = self.row
            old_bar = self._bar_drawn
            pos = console_cursor() if self.real_console else None
            if pos is not None and 1 <= pos[0] <= rows:
                self.row, self.col = pos
            out = ["\x1b[0m"]
            self._emitted = ""
            if old_bar is not None and self.row > rb:
                old_cols, old_rows = old_bar[0]
                if old_row < max(1, old_rows - self.bar_h):
                    # Empty rows stood below old_row, so ConPTY clamped cursor to bottom when old_row scrolled off; avoid scrolling wrapped bar into text area.
                    self.row = max(1, min(rb, old_row - max(0, old_rows - rows)))
                    self.col = 0
                elif cols < old_cols:
                    wrapped = sum(max(1, (str_width(line) + cols - 1) // cols) for line in old_bar[1])
                    bar_start = max(1, rows - wrapped + 1)
                    if bar_start < self.row:
                        out.append(f"\x1b[{bar_start};1H\x1b[J")
                        self.row, self.col = min(self.row, bar_start), 0
            if self.row > rb:  # the text ended under the new region: scroll it up (line feeds at the bottom margin of a region that ends at the cursor row)
                out.append(f"\x1b[1;{self.row}r\x1b[{self.row};1H" + "\n" * (self.row - rb))
                self.row = rb
            out.append(f"\x1b[1;{rb}r\x1b[{self.row};{self.col + 1}H\x1b[J")
            self.region_bottom = rb
            self._bar_drawn = None
            self._term("".join(out))

    def stop_pinned(self):
        """give the terminal back, after /exit, Ctrl+C or an error alike: no scroll region (ESC[r), the bar erased, the cursor on the bottom row after one new
        line and visible again, so the shell's prompt comes on a clean line. Fullscreen: the alternate screen is left (the mouse back to the terminal first), the shell's
        own screen is as it was"""
        with self._lock:
            self.flush()
            if not self.pinned_on:
                return
            self.pinned_on = False
            rows = self._rows
            if self._alt:
                self._alt, self.shadow, self.back = False, None, 0
                self._term("\x1b[0m\x1b[r\x1b[?25h\x1b[?1006l\x1b[?1015l\x1b[?1005l\x1b[?1003l\x1b[?1002l\x1b[?1000l\x1b[?1049l")
            else:
                self._term(f"\x1b[0m\x1b[r\x1b[{max(1, rows - self.bar_h + 1)};1H\x1b[J\x1b[{rows};1H\r\n\x1b[?25h")
            self._emitted = ""
            self.mode = "simple"

    # ------------------------------------------------------------------ the fullscreen layout: the model of the screen, scrolling back through the text
    def _relayout_fullscreen(self):
        """after a resize: the text stays as the model has it (it is not wrapped again), the region and the bar go to the new size and everything is drawn again from the
        model, so nothing depends on what the terminal did with its rows while it resized"""
        sh = self.shadow
        rows, cols = self._rows, self._cols
        rb = max(1, rows - self.bar_h)
        self.back, self._view_dirty, self.sel = 0, False, None
        row, col = sh.r + 1, sh.c  # where the text goes on
        attr = (sh.st, sh.sgr)  # the colour the text is in goes back at the end: the layout work below is done in the plain state
        sh.feed("\x1b[0m")
        if row > rb:  # the text ends under the new region: it scrolls up, the rows that leave go into the history
            sh.feed(f"\x1b[1;{row}r\x1b[{row};1H" + "\n" * (row - rb))
            row = rb
        sh.take_scrolled()
        sh.resize(cols, rows)
        sh.feed(f"\x1b[1;{rb}r")
        k = min(rb - row, len(sh.hist)) if row < rb else 0
        if k:  # the window grew: the last rows of the history come back above the text and fill the room under it (the text stays anchored at the bottom, as in a terminal)
            back = sh.hist[-k:]
            del sh.hist[-k:]
            sh.feed(f"\x1b[1;1H\x1b[{k}L" + "".join(f"\x1b[{i + 1};1H{text}" for i, text in enumerate(back)))
            row += k
        sh.feed((f"\x1b[{row + 1};1H\x1b[J" if row < rows else "") + f"\x1b[{row};{col + 1}H")  # what stands under the text (the old bar) goes
        sh.st, sh.sgr = attr
        self.region_bottom, self.row, self.col = rb, row, col
        self._bar_drawn = None  # (the colour the text is in is the model's, which the redraw puts back: _emitted stays true)
        self._paint_live(clear=True)

    def _paint_live(self, clear=False):
        """the text region drawn from the model: every row, then the cursor where the text goes on and the colour it goes on in"""
        sh, rb, cols = self.shadow, self.region_bottom, self._cols
        out = ["\x1b[0m" + ("\x1b[2J" if clear else ""), f"\x1b[1;{rb}r"]
        h = len(sh.hist)
        for r in range(rb):
            out.append(f"\x1b[{r + 1};1H{self._doc_row(h + r, cols - 1)}\x1b[K")
        out.append(f"\x1b[{sh.r + 1};{sh.c + 1}H")
        if sh.sgr:
            out.append(f"\x1b[0;{sh.sgr}m")
        self._term("".join(out))

    def _doc_row(self, i, width):
        """row i of the text (the history, then the screen's rows) as it is drawn: with the colours it was written in, cut to the width, the selected cells in reverse video"""
        sh = self.shadow
        h = len(sh.hist)
        hl = self._sel_cols(sh.dropped + i)
        if i < h:
            if hl is None:
                return clip_ansi(sh.hist[i], width)
            chars, ats = sh._decode(sh.hist[i])
            return sh.encode(chars, ats, width, hl)
        return sh.row_encoded(i - h, width, hl)

    def _pill(self):
        """the 'Jump to bottom' pill over the last row of the text: where the view is when it is not at the bottom"""
        uni = kt_ui.state["glyphs"] != "ascii"
        label = f" Jump to bottom (Ctrl+Down) {'↓' if uni else 'v'} "
        x = max(1, (self._cols - str_width(label)) // 2 + 1)
        th = kt_ui.THEMES.get(kt_ui.state["theme"]) or {}
        style = ("\x1b[48;2;58;62;68m\x1b[38;2;%d;%d;%dm" % tuple(int(v) for v in th.get("fill", (235, 238, 242)))) if kt_ui.state["color"] else "\x1b[7m"
        return f"\x1b[{self.region_bottom};{x}H{style}{label}\x1b[0m"

    def _paint_view(self):
        """the text region as it was `back` rows ago: the rows of the history and of the live text, the pill over the last row"""
        sh, rb, cols = self.shadow, self.region_bottom, self._cols
        h = len(sh.hist)
        out = ["\x1b[0m"]
        for k in range(rb):
            out.append(f"\x1b[{k + 1};1H{self._doc_row(h - self.back + k, cols - 1)}\x1b[K")
        out.append(self._pill())
        self._term("".join(out))
        self._t_view, self._view_dirty = time.perf_counter(), False

    def scroll(self, kind, n=1):
        """scroll back through the conversation (fullscreen): kind "rows" (n > 0 goes up, n < 0 down), "page" (a page less two rows), "top", "bottom"; at the bottom the live text
        is drawn again. False when the view did not move (not fullscreen, nothing above, already at the end)"""
        with self._lock:
            if self.shadow is None or not self.pinned_on:
                return False
            self.flush()
            h = len(self.shadow.hist)
            d = {"rows": n, "page": n * max(1, self.region_bottom - 2), "top": h}.get(kind, -self.back)
            new = max(0, min(h, self.back + d))
            if new == self.back:
                return False
            self.back = new
            if new:
                self._paint_view()
            else:
                self._view_dirty = False
                self._paint_live()
            return True

    def _snap(self):
        """the view goes back to the bottom (the text region is drawn from the model)"""
        self.back, self._view_dirty = 0, False
        self._paint_live()

    def snap(self):
        """back to the bottom: what is sent, what changes the layout"""
        with self._lock:
            if self.back:
                self.flush()
                self._snap()

    def tick(self):
        """called often by the chat loop: a view scrolled back is drawn again, at most every 60 ms, when new text changed rows it shows"""
        if not self._view_dirty:
            return
        with self._lock:
            if self.back and self._view_dirty and time.perf_counter() - self._t_view >= 0.06:
                self._paint_view()

    # ------------------------------------------------------------------ selecting text with the mouse (fullscreen)
    def _sel_range(self):
        """the selection from its first cell to its last, (row, column) each, or None"""
        sel = self.sel
        if not sel or not sel["moved"]:
            return None
        a, b = sel["a"], sel["b"]
        return (a, b) if a <= b else (b, a)

    def _sel_cols(self, row):
        """the cells (first, end) of the row numbered `row` that are selected, or None"""
        rng = self._sel_range()
        if rng is None or not rng[0][0] <= row <= rng[1][0]:
            return None
        (r0, c0), (r1, c1) = rng
        return (c0 if row == r0 else 0, c1 + 1 if row == r1 else 1 << 20)

    def _row_cells(self, row):
        """the characters of the row numbered `row` (one per cell, '' for the second cell of a wide character), None when it is not in the model"""
        sh = self.shadow
        i, h = row - sh.dropped, len(sh.hist)
        if i < 0 or i >= h + self.region_bottom:
            return None
        return sh._decode(sh.hist[i])[0] if i < h else list(sh.ch[i - h])

    def selection_text(self):
        """the selected text: the rows from the first cell to the last, each without the blanks at its end, '' when nothing is selected"""
        with self._lock:
            rng = self._sel_range()
            if rng is None or self.shadow is None:
                return ""
            (r0, c0), (r1, c1) = rng
            lines = []
            for row in range(r0, r1 + 1):
                cells = self._row_cells(row) or []
                a, b = (c0 if row == r0 else 0), (c1 + 1 if row == r1 else len(cells))
                lines.append("".join(cells[a:b]).rstrip())
            return "\n".join(lines).strip("\n")

    def clear_selection(self):
        with self._lock:
            if self.sel is not None:
                moved, self.sel = self.sel["moved"], None
                if moved and self.shadow is not None and self.pinned_on:
                    self._repaint()

    def _repaint(self):
        if self.back:
            self._paint_view()
        else:
            self._paint_live()

    def select(self, kind, x, y, clicks=1):
        """the left button of the mouse at the cell (x, y) of the window (fullscreen): "press" starts a selection (two quick presses select the word, three the row), "drag" widens
        it (at the first or last row of the text the view goes on that way), "release" ends it; the selected cells are in reverse video until the next press. selection_text()
        is what to copy"""
        with self._lock:
            sh = self.shadow
            if sh is None or not self.pinned_on:
                return
            self.flush()
            rb = self.region_bottom
            if kind == "press":
                if y >= rb:  # the bar
                    return
                had = self.sel is not None and self.sel["moved"]
                row = sh.dropped + len(sh.hist) - self.back + y
                self.sel = {"a": (row, x), "b": (row, x), "drag": True, "moved": False}
                if clicks >= 2:
                    cells = self._row_cells(row) or []
                    text = "".join(cells).rstrip()
                    if clicks >= 3 or not text:
                        c0, c1 = 0, max(0, len(text) - 1)
                    else:
                        i = min(x, len(cells) - 1)
                        blank = cells[i] in (" ", "")
                        c0 = c1 = i
                        while c0 > 0 and (cells[c0 - 1] in (" ", "")) == blank:
                            c0 -= 1
                        while c1 + 1 < len(text) and (cells[c1 + 1] in (" ", "")) == blank:
                            c1 += 1
                    self.sel.update(a=(row, c0), b=(row, c1), moved=True)
                if had or self.sel["moved"]:
                    self._repaint()
                return
            sel = self.sel
            if sel is None or not sel["drag"]:
                return
            if kind == "drag":
                if y <= 0 and len(sh.hist) - self.back > 0:  # at the top of the text: the view goes up as the mouse stays there
                    self.scroll("rows", 1)
                elif y >= rb - 1 and self.back:
                    self.scroll("rows", -1)
                y = max(0, min(rb - 1, y))
                row = sh.dropped + len(sh.hist) - self.back + y
                if (row, x) != sel["b"]:
                    sel["b"] = (row, x)
                    sel["moved"] = sel["moved"] or sel["a"] != sel["b"]
                    self._repaint()
            elif kind == "release":
                sel["drag"] = False
                if not sel["moved"]:
                    self.sel = None

    # ------------------------------------------------------------------ editing the text in the middle (fullscreen): a block that opens and closes where it stands
    def atomic(self):
        """the lock of the screen: what is done under it (take a row number, write what belongs to it) cannot be split by another thread that edits rows"""
        return self._lock

    def row_mark(self):
        """the number of the row the text goes on at, counting the history from its first row: it stays the number of that row while the text scrolls. None without the model"""
        with self._lock:
            if self.shadow is None or not self.pinned_on:
                return None
            self.flush()
            return self.shadow.row_number()

    def render_rows(self, fn):
        """the rows that fn(screen) writes, as encoded rows (text with colour codes), wrapped as this screen wraps it: fn gets a scratch Screen of the same width"""
        from kt_vt import Shadow
        cols = self._cols
        sh = Shadow(cols, 4000)
        scratch = Screen(write=sh.feed, size_fn=lambda: (cols, 4000), mode="simple", max_width=self.max_width)
        fn(scratch)
        scratch.flush()
        return [sh.row_encoded(i) for i in range(sh.r + (1 if sh.c else 0))]

    def edit_rows(self, at, remove, rows):
        """replace `remove` rows, from the row numbered `at` (row_mark) on, by `rows` (render_rows): the text below moves with them and a view that is scrolled back keeps the
        text it shows. Nothing is drawn: show_edits() does it, after one edit or several. Returns the rows added, None when those rows cannot be edited (not fullscreen, not
        above the row the text goes on, or dropped from the history)"""
        with self._lock:
            sh = self.shadow
            if sh is None or not self.pinned_on:
                return None
            self.flush()
            k, top_before = at - sh.dropped, len(sh.hist) - self.back
            res = sh.splice(at, remove, rows)
            if res is None:
                return None
            self.sel = None  # (the rows it was made of have moved)
            delta, kept = res
            if self.back:  # the first row of the view stays the same row of the text (or the row where the edit starts when it was inside the rows taken out)
                top = top_before if top_before <= k else (top_before + delta if top_before >= k + remove else k)
                self.back = max(0, min(kept, kept - top))
            self.row = sh.r + 1
            return delta

    def show_edits(self, reveal=None):
        """draw the text again after edit_rows. With `reveal` (a row number) the view goes back to show that row when it is out of sight: it stands at the top then"""
        with self._lock:
            sh = self.shadow
            if sh is None or not self.pinned_on:
                return
            if reveal is not None:
                kept, k = len(sh.hist), reveal - sh.dropped
                top = kept - self.back
                if not top <= k < top + self.region_bottom:
                    self.back = max(0, min(kept, kept - k))
            if self.back:
                self._paint_view()
            else:
                self._view_dirty = False
                self._paint_live()

    def clear_all(self):
        """a fresh screen: nothing of what was said stays (fullscreen: not in the scrollback either), the text goes on from the top; the bar is drawn again by the next set_bar"""
        with self._lock:
            self.flush()
            self._reset_attr()
            self.flush()
            self.back, self._view_dirty, self.sel = 0, False, None
            rb = self.region_bottom if self.pinned_on else self._rows
            if self.shadow is not None:
                self.shadow.clear()
                self.shadow.feed(f"\x1b[1;{rb}r")
            self._term("\x1b[0m\x1b[2J" + (f"\x1b[1;{rb}r" if self.pinned_on else "") + "\x1b[H")
            self.row, self.col = 1, 0
            self.word, self.word_w, self.word_col, self.held, self.held_w = [], 0, 0, [], 0
            self.soft = self.line_has_text = self.clipped = self.status_on = False
            self.blank_lines, self.nl, self.cur_inline, self._emitted = 0, 0, "", ""
            self.cl, self.code_log = None, []
            self._bar_drawn = None

    def play(self, frames, delay=0.085):
        """rows drawn in place, frame after frame (the dino's banner walks); the last frame stays and the text goes on under it. frames = [[row, ...], ...], all of one height"""
        with self._lock:
            self._poll()
            self.clear_status()
            self._release()
            self._reset_attr()
            n, right = len(frames[0]), self.right()
            for i, fr in enumerate(frames):
                self._w((f"\x1b[{n}A" if i else "") + "".join("\r" + clip_ansi(line, right) + "\x1b[K\r\n" for line in fr))
                self.flush()
                if delay and i < len(frames) - 1:
                    time.sleep(delay)
            self.nl += n
            if self.pinned_on:
                self.row = min(self.row + n, self.region_bottom)
            self.col, self.line_has_text, self.blank_lines, self.soft = 0, False, 0, False


# ----------------------------------------------------------------------------------------------- the prompt bar (input line(s) + hints), pinned at the bottom

class PromptBar:
    """The input of the pinned layout: what is typed, the caret, history, and the lines of the bar: a border line, the input row(s), the status line. It knows
    nothing about the terminal: events come from kt_console.ConsoleInput (or a test), the lines go to Screen.set_bar().

      Enter sends, Shift+Enter or a paste inserts a new line, Left/Right/Home/End/Delete/Backspace edit, Up/Down walk the history (or the lines of a
      multi-line input), Ctrl+U clears, Ctrl+A / Ctrl+E home / end, Ctrl+W deletes a word, Ctrl+C is an interrupt (the chat decides what it means).
      While the model answers (busy) the input is dim and only Esc / Ctrl+C (stop the answer) are taken.
      Typing "/" opens the list of commands under the input (`commands`: [(name, args, description)]): it narrows as you type, Up/Down choose, Tab completes,
      Enter completes and runs a command that takes no argument, Esc closes it. `panel` ([(label, text)], the help) stands under the input in the same place
      until Esc. Alt+letter and Ctrl+O are shortcuts for the chat (also while it answers).
    The status line: the state on the left (`items`: [(text, kind)], kind "dim", "on" for a switch that is on, "warn" for what needs attention), the keys on
    the right, dim. When the row is too narrow the right part goes first (a shorter form, then nothing), then the items from the right end."""

    HINTS = ("/help · Alt+F feedback · Ctrl+C quits", "/help · Ctrl+C quits", "/help")
    HINTS_BUSY = ("Alt+F feedback · Esc or Ctrl+C stops the answer", "Alt+F feedback · Esc or Ctrl+C stops", "Esc or Ctrl+C stops", "Esc stops")
    HINTS_MENU = ("Up/Down choose · Tab completes · Enter runs · Esc closes", "Tab · Enter · Esc", "Esc")
    HINTS_PANEL = ("Esc closes the help", "Esc closes")
    HINTS_CHOICE = ("Up/Down choose · Enter opens · Ctrl+D deletes · Esc closes", "Up/Down · Enter · Ctrl+D · Esc", "Esc")
    HINTS_CONFIRM = ("Enter deletes it · Esc keeps it", "Enter: delete · Esc: keep", "Esc keeps it")
    KINDS = {"dim": "dim", "on": "accent", "warn": "warn"}
    SCROLL = {"wheelup": ("rows", 3), "wheeldown": ("rows", -3), "pageup": ("page", 1), "pagedown": ("page", -1), "top": ("top", 1), "bottom": ("bottom", 1)}
    MENU_ROWS = 7       # at most this many commands are listed at once
    KEEP_TEXT_ROWS = 7  # the text area keeps at least this many rows while the list or the help is open

    def __init__(self):
        self.buf = ""
        self.cur = 0
        self.history = []
        self.hist_i = None
        self.draft = ""
        self.busy = False
        self.status = None  # while busy: the working line (kt_ui.Working, styled) in the place of the input
        self.items = []     # the state at the left of the status line
        self.hints = None   # keys shown instead of the usual ones (while the model loads: Ctrl+C quits)
        self.commands = []  # [(name, args, description)]: the list that "/" opens
        self.menu_sel = 0   # the chosen row of that list
        self.menu_off = False  # Esc closed the list; the next edit opens it again
        self.panel = None   # [(label, text)] under the input until Esc (the help)
        self.choice = None  # {"cmd": "resume", "sel": 0, "items": [(label, value)], "armed": None, "deletable": True, "hints": (...)}: a list to pick from (/resume, /model): Up/Down
        #                     choose, Enter opens the chosen one; a "deletable" list: Ctrl+D asks to delete it (a warning shows under the list: Enter deletes, Esc keeps it); Esc closes
        self._last_cols = 80

    # ------------------------------------------------------------------ editing
    def _insert(self, text):
        self.buf = self.buf[:self.cur] + text + self.buf[self.cur:]
        self.cur += len(text)
        self.hist_i = None

    def _line_bounds(self):
        a = self.buf.rfind("\n", 0, self.cur) + 1
        b = self.buf.find("\n", self.cur)
        return a, (len(self.buf) if b < 0 else b)

    def _move_line(self, d):
        """Up/Down inside a multi-line input: the same column on the line above / below; False when there is no such line"""
        a, b = self._line_bounds()
        col = self.cur - a
        if d < 0:
            if a == 0:
                return False
            pa = self.buf.rfind("\n", 0, a - 1) + 1
            self.cur = pa + min(col, a - 1 - pa)
        else:
            if b >= len(self.buf):
                return False
            nb = self.buf.find("\n", b + 1)
            nb = len(self.buf) if nb < 0 else nb
            self.cur = b + 1 + min(col, nb - b - 1)
        return True

    def _history(self, d):
        if not self.history:
            return
        if self.hist_i is None:
            if d > 0:
                return
            self.draft, self.hist_i = self.buf, len(self.history)
        i = self.hist_i + d
        if i < 0:
            return
        if i >= len(self.history):
            self.buf, self.hist_i = self.draft, None
        else:
            self.buf, self.hist_i = self.history[i], i
        self.cur = len(self.buf)

    # ------------------------------------------------------------------ the list of commands that "/" opens
    def menu_items(self):
        """the commands that fit what is typed: while the input starts with "/" and no trailing argument is being typed (the names that start with it first, then the ones that contain it;
        subcommands like "/copy code" appear once the root command + space is typed).
        Empty when the list is not open: nothing to list, Esc closed it, the model is answering, or a free-form argument is being typed"""
        b = self.buf
        if self.busy or self.menu_off or not self.commands or not b.startswith("/") or "\n" in b:
            return []
        word = b[1:].lower()
        if " " in word:
            return [c for c in self.commands if " " in c[0] and c[0].startswith(word)]
        roots = {c[0] for c in self.commands if " " not in c[0]}
        pool = [c for c in self.commands if not (" " in c[0] and c[0].split()[0] in roots)]
        first = [c for c in pool if c[0].startswith(word)]
        return first + [c for c in pool if word in c[0] and not c[0].startswith(word)]

    def _complete(self, cmd, send=False):
        """the input becomes the command (with a space after it when it takes an argument, a needed one or an optional one); with send=True it is sent at once: returns that action"""
        self.buf = "/" + cmd[0] + (" " if cmd[1] else "")
        self.cur = len(self.buf)
        self.hist_i = None
        if not send:
            return None
        text = self.buf.strip()
        self.history.append(text)
        self.buf, self.cur = "", 0
        return ("send", text)

    def apply(self, events):
        """feed the events of one read; returns the actions: ("send", text), ("interrupt",) for Ctrl+C, ("stop",) for Esc while the model answers,
        ("key", "alt+w") / ("key", "ctrl+o") for a shortcut, ("scroll", "rows" | "page" | "top" | "bottom", n) to scroll back through the conversation,
        ("mouse", "press" | "drag" | "release", x, y, clicks) for the left button (selecting text)"""
        acts, n = [], len(events)
        for i, ev in enumerate(events):
            if ev.name == "alt":  # a shortcut (Alt+W, Alt+T, Alt+V): the chat decides what it means, also while it answers
                acts.append(("key", "alt+" + ev.ch))
                continue
            if ev.name == "ctrl" and ev.ch == "o":  # Ctrl+O: the thinking of the answer in full
                acts.append(("key", "ctrl+o"))
                continue
            if ev.name == "scroll":  # the wheel, PgUp / PgDn, Ctrl+Up / Ctrl+Down (or Ctrl+Home / Ctrl+End): back through the conversation, also while it answers
                kind, k = self.SCROLL[ev.ch]
                if kind == "rows" and acts and acts[-1][:2] == ("scroll", "rows"):  # a turn of the wheel brings several events: one move
                    acts[-1] = ("scroll", "rows", acts[-1][2] + k)
                else:
                    acts.append(("scroll", kind, k))
                continue
            if ev.name == "mouse":  # the left button, to select text: ("mouse", "press" | "drag" | "release", x, y, clicks); the moves of a drag come as one
                act = ("mouse",) + tuple(ev.ch)
                if act[1] == "drag" and acts and acts[-1][:2] == ("mouse", "drag"):
                    acts[-1] = act
                else:
                    acts.append(act)
                continue
            if ev.name == "paste":  # a right-click with the mouse on: the clipboard goes into the input at the caret (not while it answers or a list is open)
                if not self.busy and self.choice is None:
                    self._insert(ev.ch.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n"))
                    self.menu_sel, self.menu_off = 0, False
                continue
            if self.busy:
                if ev.name == "ctrl" and ev.ch == "c":
                    acts.append(("interrupt",))
                elif ev.name == "esc":
                    acts.append(("stop",))
                continue
            name = ev.name
            if self.choice is not None:  # a list to pick from takes the keys until Enter or Esc (Ctrl+C still quits)
                ch = self.choice
                n_items = len(ch["items"])
                armed = ch.get("armed") == ch["sel"]  # Ctrl+D was pressed on the chosen row: the warning is showing; Enter deletes it, Esc keeps it
                if (name == "delete" or (name == "ctrl" and ev.ch == "d")) and ch.get("deletable"):  # Ctrl+D (Delete is the same): ask; asking again changes nothing, only Enter deletes
                    ch["armed"] = ch["sel"]
                elif name == "enter":
                    if armed:
                        acts.append(("delete", ch["cmd"], ch["items"][ch["sel"]][1]))
                        ch["armed"] = None
                    else:
                        acts.append(("choose", ch["cmd"], ch["items"][ch["sel"]][1]))
                        self.choice = None
                elif name == "esc":
                    if ch.get("armed") is not None:
                        ch["armed"] = None
                    else:
                        self.choice = None
                elif name == "ctrl" and ev.ch == "c":
                    acts.append(("interrupt",))
                else:
                    moved = True
                    grid = ch.get("grid")
                    if grid and self._last_cols >= 52 and name in ("up", "down", "left", "right"):
                        grows = grid["rows"]
                        sr, sc = self._grid_pos(grid, ch["sel"])
                        if name in ("left", "right"):
                            row_cells = [cell["idx"] for cell in grows[sr] if cell is not None]
                            if row_cells:
                                pos = row_cells.index(ch["sel"]) if ch["sel"] in row_cells else 0
                                ch["sel"] = row_cells[(pos + (-1 if name == "left" else 1)) % len(row_cells)]
                            else:
                                moved = False
                        else:
                            step = -1 if name == "up" else 1
                            nr = sr
                            picked = None
                            for _ in range(len(grows)):
                                nr = (nr + step) % len(grows)
                                if grows[nr][sc] is not None:
                                    picked = grows[nr][sc]["idx"]
                                    break
                            if picked is not None:
                                ch["sel"] = picked
                            else:
                                moved = False
                    elif name == "up":
                        ch["sel"] = (ch["sel"] - 1) % n_items
                    elif name == "down":
                        ch["sel"] = (ch["sel"] + 1) % n_items
                    elif name == "home":
                        ch["sel"] = 0
                    elif name == "end":
                        ch["sel"] = n_items - 1
                    elif name == "char" and ev.ch.isdigit():  # 1..9 jump to that row, 0 to the tenth
                        k = 10 if ev.ch == "0" else int(ev.ch)
                        if 1 <= k <= n_items:
                            ch["sel"] = k - 1
                    else:
                        moved = False
                    if moved:
                        ch["armed"] = None
                continue
            before = self.buf
            items = self.menu_items()
            if items:
                cmd = items[min(self.menu_sel, len(items) - 1)]
                typed = sum(1 for e in events[:i] if e.name == "char")
                handled = True
                if name == "up":
                    self.menu_sel = (self.menu_sel - 1) % len(items)
                elif name == "down":
                    self.menu_sel = (self.menu_sel + 1) % len(items)
                elif name == "esc":
                    self.menu_off = True
                elif name == "tab":
                    self._complete(cmd)
                elif name == "enter" and not ev.shift and n - i - 1 == 0 and typed < 8 and self.buf.strip() != "/" + cmd[0]:
                    act = self._complete(cmd, send=not cmd[1] or cmd[1].startswith("["))  # a command without an argument, or with an optional one ([N]), runs; one that needs it waits
                    if act:
                        acts.append(act)
                else:
                    handled = False
                if handled:
                    if self.buf != before:
                        self.menu_sel, self.menu_off = 0, False
                    continue
            if name == "char":
                self._insert(ev.ch)
            elif name == "enter":
                typed = sum(1 for e in events[:i] if e.name == "char")
                if ev.shift or n - i - 1 > 0 or typed >= 8:  # Shift+Enter, or a paste: a new line, not a send
                    self._insert("\n")
                elif self.buf.strip():
                    acts.append(("send", self.buf))
                    self.history.append(self.buf)
                    self.buf, self.cur, self.hist_i = "", 0, None
            elif name == "backspace":
                if self.cur:
                    self.buf = self.buf[:self.cur - 1] + self.buf[self.cur:]
                    self.cur -= 1
            elif name == "delete":
                self.buf = self.buf[:self.cur] + self.buf[self.cur + 1:]
            elif name == "left":
                self.cur = max(0, self.cur - 1)
            elif name == "right":
                self.cur = min(len(self.buf), self.cur + 1)
            elif name == "home":
                self.cur = self._line_bounds()[0]
            elif name == "end":
                self.cur = self._line_bounds()[1]
            elif name == "up":
                if not (("\n" in self.buf) and self._move_line(-1)):
                    self._history(-1)
            elif name == "down":
                if not (("\n" in self.buf) and self._move_line(1)):
                    self._history(1)
            elif name == "esc":  # closes the help
                self.panel = None
            elif name == "ctrl":
                if ev.ch == "c":
                    acts.append(("interrupt",))
                elif ev.ch == "u":
                    self.buf, self.cur = "", 0
                elif ev.ch == "a":
                    self.cur = self._line_bounds()[0]
                elif ev.ch == "e":
                    self.cur = self._line_bounds()[1]
                elif ev.ch == "w":
                    j = self.cur
                    while j > 0 and self.buf[j - 1].isspace():
                        j -= 1
                    while j > 0 and not self.buf[j - 1].isspace():
                        j -= 1
                    self.buf, self.cur = self.buf[:j] + self.buf[self.cur:], j
            if self.buf != before:  # an edit: the list starts again from the top, and opens again if Esc had closed it
                self.menu_sel, self.menu_off = 0, False
        return acts

    # ------------------------------------------------------------------ drawing
    def lines(self, cols, rows):
        """the bar as styled lines: the border, the input rows (more of them when the text is longer or has several lines), the hint"""
        self._last_cols = cols
        uni = kt_ui.state["glyphs"] != "ascii"
        arrow = kt_ui.arrow()
        width_in = max(8, cols - 1 - 2)
        vrows, cur_row, cur_col = [], 0, 0  # each row: list of (char, index)
        row, w = [], 0
        for idx, ch in enumerate(self.buf):
            if idx == self.cur:
                cur_row, cur_col = len(vrows), w
            if ch == "\n":
                vrows.append(row)
                row, w = [], 0
                continue
            cw = char_width(ch)
            if w + cw > width_in:
                vrows.append(row)
                row, w = [], 0
                if idx == self.cur:
                    cur_row, cur_col = len(vrows), 0
            row.append((ch, idx))
            w += cw
        if self.cur >= len(self.buf):
            if w >= width_in:
                vrows.append(row)
                row, w = [], 0
            cur_row, cur_col = len(vrows), w
        vrows.append(row)
        max_in = max(1, min(8, (rows - 4) // 3))
        start = max(0, cur_row - max_in + 1) if cur_row >= max_in else 0
        shown = vrows[start:start + max_in]
        colour = kt_ui.state["color"]
        border = ("─" if uni else "-") * max(1, cols - 2)
        out = [" " + (sgr("dim") + border + "\x1b[0m" if colour else border)]
        for r, cells in enumerate(shown):
            gi = start + r
            chars = [ch for ch, _ in cells]
            prefix = ((sgr("accent+bold") + arrow + "\x1b[0m ") if colour else arrow + " ") if gi == 0 else "  "
            if self.busy:
                if gi == 0 and self.status:
                    out.append(" " + self.status)
                    continue
                quiet = ((sgr("dim") + arrow + "\x1b[0m ") if colour else arrow + " ") if gi == 0 else "  "  # the arrow is dim too: nothing can be typed now
                out.append(" " + quiet + sgr("dim") + "".join(chars) + ("\x1b[0m" if colour else ""))
                continue
            if self.choice is not None:  # a list is open: nothing is typed into the input now, it says what the list is (no caret, no second arrow next to the list's own)
                what = self.choice.get("title") or "choose with the arrow keys"
                quiet = ((sgr("dim") + arrow + " " + what + "\x1b[0m") if colour else arrow + " " + what) if gi == 0 else ""
                out.append(" " + quiet)
                continue
            if gi == cur_row:  # the caret is the character under it in reverse video (a space at the end of the text)
                wsum, pos = 0, len(chars)
                for k, ch in enumerate(chars):
                    if wsum >= cur_col:
                        pos = k
                        break
                    wsum += char_width(ch)
                under = chars[pos] if pos < len(chars) else " "
                body = "".join(chars[:pos]) + "\x1b[7m" + under + "\x1b[27m" + "".join(chars[pos + 1:])
            else:
                body = "".join(chars)
            out.append(" " + prefix + body)
        extra, hints = self._extra(cols, rows, len(shown))
        out.extend(extra)
        out.append(self.status_line(cols, hints))
        return out

    # ------------------------------------------------------------------ the rows under the input: the list of commands, or the help
    def _extra(self, cols, rows, n_in):
        """(rows, hints) for what stands between the input and the status line: the commands that fit what is typed, or the help panel; ([], None) when there is
        nothing or no room (the text area keeps KEEP_TEXT_ROWS rows)"""
        budget = rows - self.KEEP_TEXT_ROWS - 2 - n_in
        if budget < 1:
            return [], None
        if self.choice is not None and not self.busy:
            ch = self.choice
            base = ch.get("hints") or self.HINTS_CHOICE  # (a list brings its own words: the list of /model does not delete)
            hints = self.HINTS_CONFIRM if ch.get("armed") is not None else (base[0] + f" ({ch['sel'] + 1}/{len(ch['items'])})",) + base[1:]
            return self._choice_rows(cols, budget), hints
        items = self.menu_items()
        if items:
            sel = min(self.menu_sel, len(items) - 1)
            hints = (self.HINTS_MENU[0] + f" ({sel + 1}/{len(items)})",) + self.HINTS_MENU[1:]
            return self._menu_rows(items, sel, cols, budget), hints
        if self.panel and not self.busy:
            return self._panel_rows(cols, budget), self.HINTS_PANEL
        return [], None

    # the look of the lists: the dino's green (the theme's accent) on a dark band for the chosen row, quiet grey for the rest
    @staticmethod
    def _look(tone="accent"):
        """the colours of a list as SGR strings: the theme's accent for the chosen row and a dark tint of it as the band behind that row, the theme's grey for the rest;
        tone="warn" is the same in the warning colour (a row that asks to be deleted). None when colour is off; the mono theme has no colours of its own: reverse video
        for the band"""
        if not kt_ui.state["color"]:
            return None
        th = kt_ui.THEMES.get(kt_ui.state["theme"]) or {}
        c = th.get(tone)
        if not c:
            return {"band": "\x1b[7m", "mark": "", "name": "\x1b[1m", "off": "", "bright": "", "dim": "\x1b[2m"}

        def fg(t):
            return "\x1b[38;2;%d;%d;%dm" % tuple(int(x) for x in t)
        fill = th.get("fill", (235, 238, 242))
        light_bg = (0.2126 * fill[0] + 0.7152 * fill[1] + 0.0722 * fill[2]) < 128
        band_rgb = tuple(int(x * 0.16 + 235 * 0.84) for x in c) if light_bg else tuple(int(x * 0.2 + 10 * 0.8) for x in c)
        return {"band": "\x1b[48;2;%d;%d;%dm" % band_rgb, "mark": fg(c), "name": fg(c) + "\x1b[1m", "off": fg([x * 0.8 for x in c]),
                "bright": fg(fill), "dim": fg(th.get("dim", (128, 134, 144)))}

    @staticmethod
    def _label(cmd):
        """what the list shows for a command: /name and the argument it needs (FILE, NAME); an optional argument is not shown, the description says what it does"""
        args = cmd[1]
        return "/" + cmd[0] + (" " + args if args and not args.startswith("[") else "")

    def _menu_rows(self, items, sel, cols, budget):
        uni = kt_ui.state["glyphs"] != "ascii"
        look = self._look()
        arrow = kt_ui.arrow()
        mark = "▌" if uni else ">"
        n = min(len(items), self.MENU_ROWS, budget)
        start = max(0, min(sel - n // 2, len(items) - n))
        w = min(max(len(self._label(c)) for c in self.commands) + 2, max(12, (cols - 6) // 2))
        room = max(0, cols - 3 - 2 - w)
        out = []
        for k in range(start, start + n):
            name, args, desc = items[k]
            label = self._label(items[k])[:w].ljust(w)
            if str_width(desc) > room:
                desc = desc[:max(0, room - 1)] + ("…" if uni else ".")
            if look is None:
                out.append((" " + arrow + " " if k == sel else "   ") + label + " " + desc)
            elif k == sel:  # the chosen row: a dark-green band across the width, the bar and the name in the dino's green, the description bright
                body = f"{look['mark']}{mark} {look['name']}{label}\x1b[22m  {look['bright']}{desc}"
                out.append(" " + look["band"] + body + " " * max(0, cols - 3 - (2 + w + 2 + str_width(desc))) + "\x1b[0m")
            else:
                out.append("   " + look["off"] + label + "\x1b[0m  " + look["dim"] + desc + "\x1b[0m")
        return out

    @staticmethod
    def _grid_pos(grid, sel):
        for r, row in enumerate(grid["rows"]):
            for c, cell in enumerate(row):
                if cell is not None and cell["idx"] == sel:
                    return r, c
        for r, row in enumerate(grid["rows"]):
            for c, cell in enumerate(row):
                if cell is not None:
                    return r, c
        return 0, 0

    def _choice_grid_rows(self, cols, budget):
        """side-by-side multi-column picker (e.g. /kv: f16 | q8 | lowloss | q4 columns, context sizes as rows)"""
        uni = kt_ui.state["glyphs"] != "ascii"
        mark = "▌" if uni else ">"
        ch = self.choice
        grid = ch["grid"]
        grows = grid["rows"]
        ncols = len(grid["cols"])
        sel, armed = ch["sel"], ch.get("armed")
        sel_r, sel_c = self._grid_pos(grid, sel)
        col_w = max(12, (cols - 4) // ncols)
        inner_w = max(8, col_w - 2)
        headers = grid["headers"] if inner_w >= 16 else grid.get("short_headers", grid["cols"])
        quiet = self._look()

        def fit_cell(s):
            if str_width(s) > inner_w:
                return s[:max(1, inner_w - 1)] + ("…" if uni else ".")
            return s + " " * max(0, inner_w - str_width(s))

        hdr_parts = []
        for ci, htxt in enumerate(headers):
            ht = fit_cell(htxt)
            if quiet is None:
                hdr_parts.append("  " + ht)
            else:
                st = quiet["off"] if ci == sel_c else quiet["dim"]
                hdr_parts.append("  " + st + ht + "\x1b[0m")
        out = [" " + "".join(hdr_parts)]

        n = max(1, min(len(grows), 10, budget - 1 - (1 if armed is not None else 0)))
        start = max(0, min(sel_r - n // 2, len(grows) - n))
        dash = "—" if uni else "-"
        for ri in range(start, start + n):
            parts = []
            for cell in grows[ri]:
                if cell is None:
                    blank = fit_cell(dash)
                    parts.append(("  " + quiet["dim"] + blank + "\x1b[0m") if quiet else ("  " + blank))
                    continue
                txt = fit_cell(cell["text"])
                if cell["idx"] == sel:
                    look = self._look("warn" if armed == sel else "accent")
                    if look is None:
                        parts.append("> " + txt)
                    else:
                        parts.append(f"{look['band']}{look['mark']}{mark} {look['bright']}{txt}\x1b[0m")
                elif quiet is None:
                    parts.append("  " + txt)
                elif cell.get("now"):
                    parts.append("  " + quiet["off"] + txt + "\x1b[0m")
                else:
                    parts.append("  " + quiet["bright"] + txt + "\x1b[0m")
            out.append(" " + "".join(parts))
        return out

    def _choice_rows(self, cols, budget):
        """the rows of the list to pick from (a window of at most 10 rows around the chosen one): the same look as the list of commands; the row that asks to be deleted is
        in the warning colour, and the warning itself, with the warning sign, stands under the list"""
        if self.choice.get("grid") and cols >= 52 and budget >= 2:
            return self._choice_grid_rows(cols, budget)
        uni = kt_ui.state["glyphs"] != "ascii"
        arrow = kt_ui.arrow()
        mark = "▌" if uni else ">"
        items, sel, armed = self.choice["items"], self.choice["sel"], self.choice.get("armed")
        n = max(1, min(len(items), 10, budget - (1 if armed is not None else 0)))
        start = max(0, min(sel - n // 2, len(items) - n))
        room = max(8, cols - 6)
        quiet = self._look()
        out = []
        for k in range(start, start + n):
            label = items[k][0]
            if str_width(label) > room:
                label = label[:room - 1] + ("…" if uni else ".")
            if quiet is None:
                out.append((" " + arrow + " " if k == sel else "   ") + label + ("   <- delete?" if armed == k and k == sel else ""))
            elif k == sel:
                look = self._look("warn" if armed == k else "accent")
                body = f"{look['mark']}{mark} {look['name']}{label[:2]}\x1b[22m{look['bright']}{label[2:]}"
                out.append(" " + look["band"] + body + " " * max(0, cols - 3 - (2 + str_width(label))) + "\x1b[0m")
            else:
                out.append("   " + quiet["off"] + label[:2] + quiet["dim"] + label[2:] + "\x1b[0m")
        if armed is not None:  # the warning, under the list, with the warning sign
            sign, dot = ("[!]", " · ") if uni else ("!!", ", ")
            for text in (f" {sign}  Delete the chosen conversation for good?  Enter = delete{dot}Esc = keep", f" {sign}  Delete it for good?  Enter = yes{dot}Esc = no", f" {sign} Delete it?  Enter / Esc"):
                if str_width(text) <= cols - 2:
                    break
            warn = self._look("warn")  # (the style "warn+bold" would be white: bold is white in this theme)
            out.append((warn["name"] + text + "\x1b[0m") if warn else text)
        return out

    def _panel_rows(self, cols, budget):
        colour = kt_ui.state["color"]
        lw = max(len(label) for label, _ in self.panel) + 2
        width = max(20, cols - 3 - lw)
        out = []
        for label, text in self.panel:
            for j, part in enumerate(textwrap.wrap(text, width) or [""]):
                lab = label.ljust(lw) if j == 0 else " " * lw
                out.append(" " + ((sgr("accent+bold") + lab + "\x1b[0m" + sgr("dim") + part + "\x1b[0m") if colour else lab + part))
        if len(out) > budget:
            out = out[:budget - 1] + [" " + " " * lw + ((sgr("dim") + ("…" if kt_ui.state["glyphs"] != "ascii" else "...") + "\x1b[0m") if colour else "...")]
        return out

    def status_line(self, cols, hints=None):
        """the bottom row: ' state · state · state        keys ' within cols - 1 cells (one column on each side stays free)"""
        uni = kt_ui.state["glyphs"] != "ascii"
        sep = " · " if uni else ", "
        colour = kt_ui.state["color"]
        room = max(0, cols - 3)
        hints = [h if uni else h.replace(" · ", ", ") for h in (hints or self.hints or (self.HINTS_BUSY if self.busy else self.HINTS))] + [""]
        items = [(t, k) for t, k in self.items if t]
        for k in range(len(items), -1, -1):
            left = sep.join(t for t, _ in items[:k])
            for h in hints:
                gap = room - str_width(left) - len(h)
                if gap >= (2 if left and h else 0):
                    if not colour:
                        return " " + left + " " * gap + h
                    parts = [sgr(self.KINDS.get(kind, "dim")) + t + "\x1b[0m" for t, kind in items[:k]]
                    return " " + (sgr("dim") + sep + "\x1b[0m").join(parts) + " " * gap + (sgr("dim") + h + "\x1b[0m" if h else "")
        return ""
