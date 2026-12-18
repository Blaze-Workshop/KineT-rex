"""A small VT100 emulator for the chat UI tests: feed it what the program writes, read back the screen as text and styles.
Handles printable characters (wide ones too), CR LF BS, CUU CUD CUF CUB CUP CHA VPA, ED, EL, DECSTBM (scroll region), SU SD, SGR (recorded per cell), DECSC/DECRC and
CSI s/u, and ignores private modes and OSC. Deferred autowrap like xterm. No dependencies besides kt_screen.char_width."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kt_screen import char_width  # noqa: E402

CSI = re.compile(r"\x1b\[([0-9;?<>]*)([A-Za-z@`])")


class VT:
    def __init__(self, cols=100, rows=30):
        self.cols, self.rows = cols, rows
        self.grid = [[" "] * cols for _ in range(rows)]
        self.attr = [[""] * cols for _ in range(rows)]
        self.r = self.c = 0
        self.top, self.bottom = 0, rows - 1
        self.pending = False
        self.sgr = ""
        self.saved = (0, 0, "")
        self.scrollback = []
        self.cursor_visible = True
        self.scrolled = 0  # lines scrolled out of the top of the scroll region

    # ------------------------------------------------------------------ output
    def text(self, strip=True):
        rows = ["".join(ch for ch in row) for row in self.grid]
        return [r.rstrip() if strip else r for r in rows]

    def style_at(self, r, c):
        return self.attr[r][c]

    def resize(self, cols, rows):
        g = [[" "] * cols for _ in range(rows)]
        a = [[""] * cols for _ in range(rows)]
        for r in range(min(rows, self.rows)):
            for c in range(min(cols, self.cols)):
                g[r][c], a[r][c] = self.grid[r][c], self.attr[r][c]
        self.cols, self.rows, self.grid, self.attr = cols, rows, g, a
        self.top, self.bottom = 0, rows - 1
        self.r, self.c = min(self.r, rows - 1), min(self.c, cols - 1)

    # ------------------------------------------------------------------ feeding
    def feed(self, s):
        i, n = 0, len(s)
        while i < n:
            ch = s[i]
            if ch == "\x1b":
                m = CSI.match(s, i)
                if m:
                    self._csi(m.group(1), m.group(2))
                    i = m.end()
                    continue
                if i + 1 < n and s[i + 1] in "78":
                    if s[i + 1] == "7":
                        self.saved = (self.r, self.c, self.sgr)
                    else:
                        self.r, self.c, self.sgr = self.saved
                    self.pending = False
                    i += 2
                    continue
                if i + 1 < n and s[i + 1] == "]":  # OSC: skip to BEL or ST
                    j = i + 2
                    while j < n and s[j] != "\x07" and not (s[j] == "\x1b" and j + 1 < n and s[j + 1] == "\\"):
                        j += 1
                    i = j + (1 if j < n and s[j] == "\x07" else 2)
                    continue
                i += 2
                continue
            if ch == "\r":
                self.c, self.pending = 0, False
            elif ch == "\n":
                self._lf()
            elif ch == "\b":
                self.c, self.pending = max(0, self.c - 1), False
            elif ch == "\t":
                self.c = min(self.cols - 1, (self.c // 8 + 1) * 8)
            elif ch == "\x07":
                pass
            else:
                self._put(ch)
            i += 1

    def _put(self, ch):
        w = char_width(ch)
        if w == 0:  # combining: attach to the previous cell (with the wrap pending, that is the cell under the cursor)
            c = self.c if self.pending else self.c - 1
            if c >= 0:
                self.grid[self.r][c] += ch
            return
        if self.pending or self.c + w > self.cols:
            self.c, self.pending = 0, False
            self._lf()
        self.grid[self.r][self.c] = ch
        self.attr[self.r][self.c] = self.sgr
        if w == 2 and self.c + 1 < self.cols:
            self.grid[self.r][self.c + 1] = ""
            self.attr[self.r][self.c + 1] = self.sgr
        self.c += w
        if self.c >= self.cols:
            self.c, self.pending = self.cols - 1, True

    def _lf(self):
        if self.r == self.bottom:
            self._scroll_up(1)
        elif self.r < self.rows - 1:
            self.r += 1

    def _scroll_up(self, n):
        for _ in range(n):
            if self.top == 0:
                self.scrollback.append("".join(self.grid[self.top]).rstrip())
            self.scrolled += 1
            del self.grid[self.top]
            del self.attr[self.top]
            self.grid.insert(self.bottom, [" "] * self.cols)
            self.attr.insert(self.bottom, [""] * self.cols)

    def _scroll_down(self, n):
        for _ in range(n):
            del self.grid[self.bottom]
            del self.attr[self.bottom]
            self.grid.insert(self.top, [" "] * self.cols)
            self.attr.insert(self.top, [""] * self.cols)

    def _csi(self, params, final):
        priv = params[:1] in ("?", "<", ">")
        nums = [int(p) if p.isdigit() else 0 for p in params.lstrip("?<>").split(";")] if params.lstrip("?<>") else []
        a = nums[0] if nums and nums[0] else 1
        self.pending = False if final in "ABCDHfGd" else self.pending
        if priv:
            if final in "hl" and params == "?25":
                self.cursor_visible = final == "h"
            return
        if final == "A":
            self.r = max(self.top if self.r >= self.top else 0, self.r - a)
        elif final == "B":
            self.r = min(self.bottom if self.r <= self.bottom else self.rows - 1, self.r + a)
        elif final == "C":
            self.c = min(self.cols - 1, self.c + a)
        elif final == "D":
            self.c = max(0, self.c - a)
        elif final in "Hf":
            self.r = min(self.rows - 1, max(0, (nums[0] if nums and nums[0] else 1) - 1))
            self.c = min(self.cols - 1, max(0, (nums[1] if len(nums) > 1 and nums[1] else 1) - 1))
        elif final == "G":
            self.c = min(self.cols - 1, a - 1)
        elif final == "d":
            self.r = min(self.rows - 1, a - 1)
        elif final == "J":
            mode = nums[0] if nums else 0
            if mode == 0:
                self._erase(self.r, self.c, self.cols)
                for r in range(self.r + 1, self.rows):
                    self._erase(r, 0, self.cols)
            elif mode == 1:
                for r in range(0, self.r):
                    self._erase(r, 0, self.cols)
                self._erase(self.r, 0, self.c + 1)
            else:
                for r in range(self.rows):
                    self._erase(r, 0, self.cols)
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
        elif final == "S":
            self._scroll_up(a)
        elif final == "T":
            self._scroll_down(a)
        elif final == "m":
            if not nums or nums == [0]:
                self.sgr = ""
            else:
                self.sgr = (self.sgr + ";" if self.sgr else "") + ";".join(str(x) for x in nums)
        elif final == "s":
            self.saved = (self.r, self.c, self.sgr)
        elif final == "u":
            self.r, self.c, self.sgr = self.saved

    def _erase(self, r, c0, c1):
        for c in range(c0, min(c1, self.cols)):
            self.grid[r][c] = " "
            self.attr[r][c] = ""
