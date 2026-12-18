"""kt_vt - a small model of the terminal screen (stdlib only). The fullscreen chat feeds it exactly what it writes to the terminal, so it always knows what is on the
screen, keeps the rows that scroll off the top (the alternate screen has no scrollback of its own) and can draw any row again: to scroll back through the conversation, to
come back to the bottom, after a resize.

It understands what kt_screen writes: printable characters (wide and combining ones), CR LF BS, cursor moves (CUU CUD CUF CUB CUP HVP CHA VPA), erase (ED EL, with the
current background colour as a terminal does it), scroll regions (DECSTBM, the line feeds at their bottom, SU SD, IL DL), SGR (kept per cell in one canonical form),
DECSC / DECRC (ESC 7 / ESC 8, CSI s / u), deferred autowrap as in xterm. Private modes and OSC strings are skipped. A row is as long as what was written to it (it is not
padded to the width), so a row that was written wide comes back whole when the window grows again.

  sh = Shadow(cols, rows); sh.feed(text); sh.row_encoded(r, width) -> the row as text with colour codes, to draw it again; sh.hist -> the rows that scrolled off the top
  of a scroll region that starts at the first row, oldest first, already encoded (at most LIMIT of them)
"""

import re

from kt_screen import char_width

_CSI = re.compile(r"\x1b\[([0-9;?<>:=]*)([ -/]*)([@-~])")
_CSI_OPEN = re.compile(r"\x1b\[[0-9;?<>:=]*[ -/]*")  # a sequence that has not got its final byte yet
_CTRL = re.compile(r"[\x00-\x1f\x7f]")
_OSC_END = re.compile(r"\x07|\x1b\\")
_PLAIN = (False, False, False, False, False, False, False, "", "")  # bold dim italic underline blink reverse strike fg bg
_CODES = ("1", "2", "3", "4", "5", "7", "9")


def canon(st):
    """one canonical SGR string for an attribute state: the flags in a fixed order, then the foreground, then the background ('' = the terminal's defaults)"""
    parts = [code for flag, code in zip(st, _CODES) if flag]
    if st[7]:
        parts.append(st[7])
    if st[8]:
        parts.append(st[8])
    return ";".join(parts)


class Shadow:
    LIMIT = 5000  # rows of history

    def __init__(self, cols=80, rows=24, limit=None):
        self.limit = limit or self.LIMIT
        self.carry = ""            # the start of an escape sequence that the last feed() ended in the middle of
        self._cache = {}           # (state, SGR parameters) -> new state
        self.cols, self.rows = cols, rows
        self.clear()

    def clear(self):
        """an empty screen, the cursor at the top left, no scroll region, no history"""
        self.ch = [[] for _ in range(self.rows)]  # the characters of each row ("" = the second cell of a wide character)
        self.at = [[] for _ in range(self.rows)]  # the canonical SGR string of each cell
        self.r = self.c = 0
        self.top, self.bottom = 0, self.rows - 1
        self.pending = False       # the cursor is at the last column and the next character wraps (deferred autowrap)
        self.st, self.sgr = _PLAIN, ""
        self.saved = (0, 0, _PLAIN, False)
        self.cursor_visible = True
        self.hist = []
        self.dropped = 0           # rows that were dropped from the front of the history (it is limited): a row of the text is numbered dropped + its place in hist + the screen
        self.scrolled = 0          # rows that went into the history since take_scrolled()

    def take_scrolled(self):
        n, self.scrolled = self.scrolled, 0
        return n

    # ------------------------------------------------------------------ reading
    def row_text(self, r):
        return "".join(self.ch[r]).rstrip()

    def display(self):
        """the text of every row (what a screenshot would read)"""
        return [self.row_text(r) for r in range(self.rows)]

    @staticmethod
    def encode(chars, ats, width=None, hl=None):
        """a row as text with colour codes (the trailing blanks are left out: the caller erases the rest of the row); cut to `width` cells; the cells hl = (first, end) in reverse
        video (the selection)"""
        n = len(chars)
        while n and chars[n - 1] == " " and not ats[n - 1]:
            n -= 1
        out, cur = [], ""
        for i in range(n):
            ch = chars[i]
            if ch == "":  # the second cell of a wide character
                continue
            if width is not None and i + char_width(ch[0]) > width:
                break
            a = ats[i]
            if hl and hl[0] <= i < hl[1]:
                a = a + ";7" if a else "7"
            if a != cur:
                out.append(f"\x1b[0;{a}m" if a else "\x1b[0m")
                cur = a
            out.append(ch)
        if cur:
            out.append("\x1b[0m")
        return "".join(out)

    def row_encoded(self, r, width=None, hl=None):
        return self.encode(self.ch[r], self.at[r], width, hl)

    # ------------------------------------------------------------------ feeding
    def feed(self, s):
        if self.carry:
            s, self.carry = (self.carry + s if len(self.carry) < 4096 else s), ""  # (a string that never ends is not kept for ever)
        i, n = 0, len(s)
        while i < n:
            m = _CTRL.search(s, i)
            j = m.start() if m else n
            if j > i:
                for ch in s[i:j]:
                    self._put(ch)
                i = j
                if i >= n:
                    break
            ch = s[i]
            if ch == "\x1b":
                if i + 1 >= n:
                    self.carry = s[i:]
                    break
                nx = s[i + 1]
                if nx == "[":
                    m = _CSI.match(s, i)
                    if m:
                        self._csi(m.group(1), m.group(3))
                        i = m.end()
                        continue
                    o = _CSI_OPEN.match(s, i)
                    if o and o.end() >= n:
                        self.carry = s[i:]
                        break
                    i += 2  # not a sequence: the two characters go
                elif nx == "]":  # OSC: up to BEL or ST
                    e = _OSC_END.search(s, i + 2)
                    if not e:
                        self.carry = s[i:]
                        break
                    i = e.end()
                elif nx == "7":
                    self.saved = (self.r, self.c, self.st, self.pending)
                    i += 2
                elif nx == "8":
                    self.r, self.c, self.st, self.pending = self.saved
                    self.sgr = canon(self.st)
                    i += 2
                elif nx == "M":  # reverse index
                    if self.r == self.top:
                        self._scroll_down(1)
                    elif self.r > 0:
                        self.r -= 1
                    i += 2
                elif nx == "D":
                    self._lf()
                    i += 2
                elif nx == "E":
                    self.c, self.pending = 0, False
                    self._lf()
                    i += 2
                elif nx == "c":  # full reset
                    self.clear()
                    i += 2
                elif nx in "()*+#%":  # a character set or a line attribute: one more character
                    i += 3
                else:
                    i += 2
                continue
            if ch == "\r":
                self.c, self.pending = 0, False
            elif ch in "\n\x0b\x0c":
                self._lf()
            elif ch == "\b":
                self.c, self.pending = max(0, self.c - 1), False
            elif ch == "\t":
                self.c, self.pending = min(self.cols - 1, (self.c // 8 + 1) * 8), False
            i += 1

    # ------------------------------------------------------------------ characters
    def _pad(self, r, n):
        row = self.ch[r]
        if len(row) < n:
            k = n - len(row)
            row.extend([" "] * k)
            self.at[r].extend([""] * k)

    def _unsplit(self, r, a, b):
        """cells a..b-1 of row r are about to be written over: a wide character that is cut by either edge loses its other half"""
        row = self.ch[r]
        if a > 0 and a < len(row) and row[a] == "":
            row[a - 1] = " "
        if b < len(row) and row[b] == "":
            row[b] = " "

    def _put(self, ch):
        w = char_width(ch)
        if w == 0:  # combining or zero width: it belongs to the character before
            c = self.c if self.pending else self.c - 1
            row = self.ch[self.r]
            if 0 <= c < len(row):
                while c > 0 and row[c] == "":
                    c -= 1
                row[c] += ch
            return
        if self.pending or self.c + w > self.cols:
            self.c, self.pending = 0, False
            self._lf()
        r, c = self.r, self.c
        self._pad(r, c + w)
        self._unsplit(r, c, c + w)
        self.ch[r][c], self.at[r][c] = ch, self.sgr
        if w == 2:
            self.ch[r][c + 1], self.at[r][c + 1] = "", self.sgr
        self.c = c + w
        if self.c >= self.cols:
            self.c, self.pending = self.cols - 1, True

    # ------------------------------------------------------------------ scrolling
    def _lf(self):
        if self.r == self.bottom:
            self._scroll_up(1)
        elif self.r < self.rows - 1:
            self.r += 1

    def _scroll_up(self, n):
        for _ in range(min(n, self.bottom - self.top + 1)):
            if self.top == 0:  # a region that starts at the first row: the row goes to the history
                self.hist.append(self.encode(self.ch[0], self.at[0]))
                self.scrolled += 1
                if len(self.hist) > self.limit + 500:
                    del self.hist[:500]
                    self.dropped += 500
            del self.ch[self.top]
            del self.at[self.top]
            self.ch.insert(self.bottom, [])
            self.at.insert(self.bottom, [])

    def _scroll_down(self, n):
        for _ in range(min(n, self.bottom - self.top + 1)):
            del self.ch[self.bottom]
            del self.at[self.bottom]
            self.ch.insert(self.top, [])
            self.at.insert(self.top, [])

    # ------------------------------------------------------------------ erase
    def _erase(self, r, c0, c1):
        """cells c0..c1-1 of row r become blanks, in the background colour that is set (a terminal erases with it)"""
        row, at = self.ch[r], self.at[r]
        c1 = min(c1, max(self.cols, len(row)))
        if c0 >= c1:
            return
        bg = self.st[8]
        if not bg:
            if c0 >= len(row):
                return
            self._unsplit(r, c0, min(c1, len(row)))
            if c1 >= len(row):
                del row[c0:]
                del at[c0:]
            else:
                row[c0:c1] = [" "] * (c1 - c0)
                at[c0:c1] = [""] * (c1 - c0)
            return
        self._pad(r, c1)
        self._unsplit(r, c0, c1)
        row[c0:c1] = [" "] * (c1 - c0)
        at[c0:c1] = [bg] * (c1 - c0)

    # ------------------------------------------------------------------ sequences
    def _csi(self, params, final):
        priv = params[:1] in ("?", "<", ">", "=")
        if priv:
            if final in "hl" and params == "?25":
                self.cursor_visible = final == "h"
            return
        if final == "m":
            self._sgr(params)
            return
        nums = [int(p) if p.isdigit() else 0 for p in params.split(";")] if params else []
        a = nums[0] if nums and nums[0] else 1
        if final in "ABCDHfGd":
            self.pending = False
        if final == "A":
            self.r = max(self.top if self.r >= self.top else 0, self.r - a)
        elif final == "B":
            self.r = min(self.bottom if self.r <= self.bottom else self.rows - 1, self.r + a)
        elif final == "C":
            self.c = min(self.cols - 1, self.c + a)
        elif final == "D":
            self.c = max(0, self.c - a)
        elif final in "Hf":
            self.r = min(self.rows - 1, max(0, a - 1))
            self.c = min(self.cols - 1, max(0, (nums[1] if len(nums) > 1 and nums[1] else 1) - 1))
        elif final == "G":
            self.c = min(self.cols - 1, a - 1)
        elif final == "d":
            self.r = min(self.rows - 1, a - 1)
        elif final == "J":
            mode = nums[0] if nums else 0
            if mode == 0:
                self._erase(self.r, self.c, self.cols)
                for k in range(self.r + 1, self.rows):
                    self._erase(k, 0, self.cols)
            elif mode == 1:
                for k in range(self.r):
                    self._erase(k, 0, self.cols)
                self._erase(self.r, 0, self.c + 1)
            elif mode == 2:
                for k in range(self.rows):
                    self._erase(k, 0, self.cols)
        elif final == "K":
            mode = nums[0] if nums else 0
            if mode == 0:
                self._erase(self.r, self.c, self.cols)
            elif mode == 1:
                self._erase(self.r, 0, self.c + 1)
            else:
                self._erase(self.r, 0, self.cols)
        elif final == "r":
            t = (nums[0] if nums and nums[0] else 1) - 1
            b = (nums[1] if len(nums) > 1 and nums[1] else self.rows) - 1
            self.top, self.bottom = (t, b) if 0 <= t < b < self.rows else (0, self.rows - 1)
            self.r = self.c = 0
            self.pending = False
        elif final == "S":
            self._scroll_up(a)
        elif final == "T":
            self._scroll_down(a)
        elif final == "L" and self.top <= self.r <= self.bottom:  # insert lines at the cursor row
            for _ in range(min(a, self.bottom - self.r + 1)):
                del self.ch[self.bottom]
                del self.at[self.bottom]
                self.ch.insert(self.r, [])
                self.at.insert(self.r, [])
        elif final == "M" and self.top <= self.r <= self.bottom:  # delete lines at the cursor row
            for _ in range(min(a, self.bottom - self.r + 1)):
                del self.ch[self.r]
                del self.at[self.r]
                self.ch.insert(self.bottom, [])
                self.at.insert(self.bottom, [])
        elif final == "s":
            self.saved = (self.r, self.c, self.st, self.pending)
        elif final == "u":
            self.r, self.c, self.st, self.pending = self.saved
            self.sgr = canon(self.st)

    def _sgr(self, params):
        key = (self.st, params)
        st = self._cache.get(key)
        if st is None:
            st = self._cache[key] = self._apply(self.st, params)
        if st is not self.st:
            self.st, self.sgr = st, canon(st)

    @staticmethod
    def _apply(st, params):
        bold, dim, ital, ul, blink, rev, strike, fg, bg = st
        p = [int(x) if x.isdigit() else 0 for x in params.split(";")] if params else [0]
        i = 0
        while i < len(p):
            v = p[i]
            i += 1
            if v == 0:
                bold, dim, ital, ul, blink, rev, strike, fg, bg = _PLAIN
            elif v == 1:
                bold = True
            elif v == 2:
                dim = True
            elif v == 3:
                ital = True
            elif v in (4, 21):
                ul = True
            elif v in (5, 6):
                blink = True
            elif v == 7:
                rev = True
            elif v == 9:
                strike = True
            elif v == 22:
                bold = dim = False
            elif v == 23:
                ital = False
            elif v == 24:
                ul = False
            elif v == 25:
                blink = False
            elif v == 27:
                rev = False
            elif v == 29:
                strike = False
            elif 30 <= v <= 37 or 90 <= v <= 97:
                fg = str(v)
            elif v == 39:
                fg = ""
            elif 40 <= v <= 47 or 100 <= v <= 107:
                bg = str(v)
            elif v == 49:
                bg = ""
            elif v in (38, 48):
                kind = p[i] if i < len(p) else 0
                if kind == 5 and i + 1 < len(p):
                    col, i = f"{v};5;{p[i + 1]}", i + 2
                elif kind == 2 and i + 3 < len(p):
                    col, i = f"{v};2;{p[i + 1]};{p[i + 2]};{p[i + 3]}", i + 4
                else:
                    break
                if v == 38:
                    fg = col
                else:
                    bg = col
        return (bold, dim, ital, ul, blink, rev, strike, fg, bg)

    # ------------------------------------------------------------------ editing the text in the middle
    def row_number(self):
        """the number of the row the cursor is on, counting the history from its first row: it stays the number of that row while the text scrolls"""
        return self.dropped + len(self.hist) + self.r

    @staticmethod
    def _decode(text):
        """an encoded row (the text with its colour codes) as the cells of a row"""
        t = Shadow(8192, 1)
        t.feed(text)
        return t.ch[0], t.at[0]

    def splice(self, at, remove, rows):
        """replace `remove` rows of the text, from the row numbered `at` on, by `rows` (encoded rows): the text below them moves down or up with them. Only rows above the one
        the cursor is on can be edited (and nothing may stand under it). The history and the rows of the text region are made again from the whole text: when it is longer than the
        region its end stays at the bottom of the region (the cursor on the last row), else it starts at the top. Returns (rows added, rows in the history now), None when the rows
        are not in the model (they were dropped from the history) or are not above the cursor"""
        rb = self.bottom + 1
        k, c = at - self.dropped, len(self.hist) + self.r
        if k < 0 or remove < 0 or k + remove > c or any(self.row_text(i) for i in range(self.r + 1, rb)):
            return None
        doc = self.hist + [self.row_encoded(i) for i in range(self.r + 1)]
        doc[k:k + remove] = rows
        keep = max(0, len(doc) - rb)
        self.hist, rest = doc[:keep], doc[keep:]
        for i in range(rb):
            self.ch[i], self.at[i] = self._decode(rest[i]) if i < len(rest) else ([], [])
        self.r, self.pending = len(rest) - 1, False
        return len(rows) - remove, keep

    # ------------------------------------------------------------------ size
    def resize(self, cols, rows):
        """the screen has another size: the rows keep what they hold (a row is not cut or wrapped), rows are added or dropped at the bottom, the scroll region is the
        whole screen again. The caller has scrolled the text up first when its cursor would be below the new last row"""
        self.cols = cols
        if rows > self.rows:
            for _ in range(rows - self.rows):
                self.ch.append([])
                self.at.append([])
        elif rows < self.rows:
            del self.ch[rows:]
            del self.at[rows:]
        self.rows = rows
        self.top, self.bottom = 0, rows - 1
        self.r, self.c, self.pending = min(self.r, rows - 1), min(self.c, cols - 1), False
