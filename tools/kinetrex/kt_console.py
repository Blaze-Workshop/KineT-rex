"""kt_console - raw keyboard input for the chat (Windows console API, stdlib ctypes): key events with the Shift state, arrows, Home/End, Delete, Ctrl+letter, and
window size changes. Line input, echo, Ctrl+C processing and quick edit are switched off while it is open and put back when it closes (also at exit).

events(timeout) returns the events of one read as a list of Event(name, ch, shift):
  name "char" (ch = the character, surrogate pairs joined), "enter", "backspace", "delete", "left", "right", "up", "down", "home", "end", "esc", "tab",
  "ctrl" (ch = the lower-case letter: c, u, a, e, w ...), "alt" (ch = the lower-case letter: Alt+W, Alt+T, Alt+R; AltGr characters stay "char"), "resize",
  "scroll" (ch = "wheelup", "wheeldown" with the mouse on, "pageup", "pagedown", "top" for Ctrl+Up / Ctrl+Home, "bottom" for Ctrl+Down / Ctrl+End),
  "paste" (ch = the clipboard text: a right-click with the mouse on),
  "mouse" (ch = (what, x, y, clicks): the left button, what = press, drag, release; clicks = 1, 2, 3 for a press)
Everything that arrives in one read is one list, so a paste (many characters and newlines at once) can be told from typing.
"""

import atexit
import os
import sys
import time
from collections import namedtuple

Event = namedtuple("Event", "name ch shift")

VK_NAMES = {0x0D: "enter", 0x08: "backspace", 0x2E: "delete", 0x25: "left", 0x27: "right", 0x26: "up", 0x28: "down", 0x24: "home", 0x23: "end", 0x1B: "esc", 0x09: "tab"}


def clipboard_text():
    """the text on the Windows clipboard ('' when there is none or it cannot be read): what a right-click pastes while the chat reads the mouse"""
    try:
        import ctypes
        from ctypes import wintypes
        u, k = ctypes.windll.user32, ctypes.windll.kernel32
        u.OpenClipboard.argtypes = [wintypes.HWND]
        u.GetClipboardData.restype, u.GetClipboardData.argtypes = ctypes.c_void_p, [wintypes.UINT]
        k.GlobalLock.restype, k.GlobalLock.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
        k.GlobalUnlock.argtypes = [ctypes.c_void_p]
        if not u.OpenClipboard(None):
            return ""
        try:
            h = u.GetClipboardData(13)  # CF_UNICODETEXT
            p = k.GlobalLock(h) if h else None
            if not p:
                return ""
            try:
                return ctypes.wstring_at(p)[:200_000]
            finally:
                k.GlobalUnlock(h)
        finally:
            u.CloseClipboard()
    except Exception:  # noqa: BLE001  (no clipboard to read: nothing is pasted)
        return ""


class ConsoleInput:
    def __init__(self, mouse=False):
        if os.name != "nt" or not sys.stdin.isatty():
            raise OSError("no console input")
        import ctypes
        from ctypes import wintypes
        self.ct, self.wt = ctypes, wintypes
        self.k32 = ctypes.windll.kernel32
        self.k32.GetStdHandle.restype = ctypes.c_void_p
        self.hin = ctypes.c_void_p(self.k32.GetStdHandle(-10))
        self.saved = None
        self.open = False
        self.mouse = bool(mouse)  # the mouse is read (the fullscreen chat scrolls with the wheel and pastes on a right-click); the terminal's own selection then needs Shift
        self.right_down = False   # the right button is held (a paste is one press, not every report while it is held)
        self.left_down, self.left_at, self.last_click = False, None, (0.0, -9, -9, 0)  # the left button (selecting text), and the last press: when, where, how many in a row
        self.high = ""  # the first half of a surrogate pair

        class COORD(ctypes.Structure):
            _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]

        class KEY(ctypes.Structure):
            _fields_ = [("down", wintypes.BOOL), ("repeat", wintypes.WORD), ("vk", wintypes.WORD), ("scan", wintypes.WORD), ("ch", ctypes.c_wchar), ("ctrl", wintypes.DWORD)]

        class MOUSE(ctypes.Structure):
            _fields_ = [("pos", COORD), ("buttons", wintypes.DWORD), ("ctrl", wintypes.DWORD), ("flags", wintypes.DWORD)]

        class EVENT(ctypes.Union):
            _fields_ = [("key", KEY), ("mouse", MOUSE), ("size", COORD), ("pad", ctypes.c_byte * 16)]

        class RECORD(ctypes.Structure):
            _fields_ = [("kind", wintypes.WORD), ("ev", EVENT)]
        self.RECORD = RECORD

    def _mode(self, mode):
        """the console input mode the chat wants: window input (resize) and extended flags on; processed input (Ctrl+C), line input, echo, quick edit, VT input off; mouse
        input on only when the wheel is wanted (a pseudo console then asks the terminal for mouse reports by itself, and Windows Terminal needs Shift to select text)"""
        m = (mode | 0x0008 | 0x0080) & ~(0x0001 | 0x0002 | 0x0004 | 0x0040 | 0x0010 | 0x0200)
        return m | 0x0010 if self.mouse else m

    def set_mouse(self, on):
        """the wheel is read (or not) from now on: the terminal's own mouse (selecting, right-click paste) is back when it is off"""
        self.mouse = bool(on)
        if self.open:
            mode = self.wt.DWORD()
            if self.k32.GetConsoleMode(self.hin, self.ct.byref(mode)):
                self.k32.SetConsoleMode(self.hin, self._mode(mode.value))

    def __enter__(self):
        mode = self.wt.DWORD()
        if not self.k32.GetConsoleMode(self.hin, self.ct.byref(mode)):
            raise OSError("no console input")
        self.saved = mode.value
        self.k32.SetConsoleMode(self.hin, self._mode(mode.value))
        self.open = True
        atexit.register(self.close)
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def close(self):
        if self.open and self.saved is not None:
            self.open = False
            self.k32.SetConsoleMode(self.hin, self.saved)

    def events(self, timeout):
        """wait up to `timeout` seconds for input; returns the events of one read (possibly empty)"""
        out = []
        if self.k32.WaitForSingleObject(self.hin, int(timeout * 1000)) != 0:
            return out
        n = self.wt.DWORD()
        self.k32.GetNumberOfConsoleInputEvents(self.hin, self.ct.byref(n))
        if not n.value:
            return out
        recs = (self.RECORD * min(n.value, 256))()
        got = self.wt.DWORD()
        if not self.k32.ReadConsoleInputW(self.hin, recs, len(recs), self.ct.byref(got)):
            return out
        for r in recs[:got.value]:
            if r.kind == 4:
                out.append(Event("resize", "", False))
                continue
            if r.kind == 2:  # MOUSE_EVENT
                if self.mouse:
                    out.extend(self._mouse(r.ev.mouse.flags, r.ev.mouse.buttons, r.ev.mouse.pos.X, r.ev.mouse.pos.Y))
                continue
            if r.kind != 1 or not r.ev.key.down:
                continue
            k = r.ev.key
            shift = bool(k.ctrl & 0x0010)
            ctrl = bool(k.ctrl & (0x0004 | 0x0008))
            alt = bool(k.ctrl & (0x0001 | 0x0002))
            for _ in range(max(1, k.repeat)):
                ev = self._one(k.vk, k.ch, shift, ctrl, alt)
                if ev:
                    out.append(ev)
        return out

    def _mouse(self, flags, buttons, x=0, y=0):
        """what a mouse report means to the chat: the wheel scrolls (flag MOUSE_WHEELED; the sign of the high word of the button state is the direction), the left button
        selects text (press, drag, release at the cell x, y; the number of quick presses in the same place says one, two or three clicks: a place, a word, a line), a press of
        the right button pastes the clipboard (the terminal does neither while it hands the mouse to the program); nothing else is used"""
        if flags & 0x0004:
            delta = self.ct.c_short((buttons >> 16) & 0xFFFF).value
            return [Event("scroll", "wheelup" if delta > 0 else "wheeldown", False)]
        out = []
        left = bool(buttons & 0x0001)  # FROM_LEFT_1ST_BUTTON_PRESSED
        if left and not self.left_down:
            now = time.monotonic()
            t, cx, cy, n = self.last_click
            n = n + 1 if now - t < 0.45 and cy == y and abs(cx - x) <= 1 and n < 3 else 1
            self.last_click = (now, x, y, n)
            out.append(Event("mouse", ("press", x, y, n), False))
        elif left and (x, y) != self.left_at:
            out.append(Event("mouse", ("drag", x, y, 0), False))
        elif self.left_down and not left:
            out.append(Event("mouse", ("release", x, y, 0), False))
        self.left_down, self.left_at = left, (x, y)
        down = bool(buttons & 0x0002)  # RIGHTMOST_BUTTON_PRESSED
        fired, self.right_down = down and not self.right_down, down
        if fired:
            text = clipboard_text()
            if text:
                out.append(Event("paste", text, False))
        return out

    def _one(self, vk, ch, shift, ctrl, alt=False):
        if alt and not ctrl and ch and ch.isascii() and ch.isalpha():  # Alt+letter (Ctrl+Alt is AltGr: a character of the keyboard layout)
            return Event("alt", ch.lower(), shift)
        if vk in (0x21, 0x22) and not ctrl:  # PgUp, PgDn: scroll back through the conversation
            return Event("scroll", "pageup" if vk == 0x21 else "pagedown", shift)
        if vk in (0x23, 0x24, 0x26, 0x28) and ctrl:  # Ctrl+Down or Ctrl+End: to the bottom of the conversation; Ctrl+Up or Ctrl+Home: to its top
            return Event("scroll", "bottom" if vk in (0x23, 0x28) else "top", shift)
        if vk in VK_NAMES and not (ch and ch >= " " and vk not in (0x09, 0x1B, 0x0D, 0x08)):
            return Event(VK_NAMES[vk], "", shift)
        if not ch or ch == "\x00":
            return None
        if ctrl and "\x01" <= ch <= "\x1a":
            return Event("ctrl", chr(ord(ch) + 96), shift)
        if "\ud800" <= ch <= "\udbff":
            self.high = ch
            return None
        if "\udc00" <= ch <= "\udfff" and self.high:
            ch, self.high = (self.high + ch).encode("utf-16", "surrogatepass").decode("utf-16"), ""
        if ch < " " and ch not in "\t":
            return None
        return Event("char", ch, shift)
