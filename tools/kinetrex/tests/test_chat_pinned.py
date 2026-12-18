"""Step 2 of the chat UI: the prompt bar is pinned at the bottom. The pinned layout runs into a VT emulator, the keyboard is scripted, the model is fake: no model, no GPU.
usage: python test_chat_pinned.py"""
import os
import sys
import threading
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kt_chat  # noqa: E402
import kt_screen  # noqa: E402
import kt_ui  # noqa: E402
from fake_llama import FakeLlama  # noqa: E402
from kt_console import Event  # noqa: E402
from vt_emu import VT  # noqa: E402

kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))


def typed(s):
    return [Event("char", c, False) for c in s]


ENTER = Event("enter", "", False)
SHIFT_ENTER = Event("enter", "", True)
CTRL_C = Event("ctrl", "c", False)


class FakeInput:
    """a scripted keyboard: [(seconds after the start, events or a function), ...]; it is a context manager like ConsoleInput"""

    def __init__(self, script):
        self.script, self.t0 = sorted(script, key=lambda x: x[0]), None
        self.idx = 0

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


fake = FakeLlama()
TM = {"prompt_n": 5, "prompt_per_second": 9.0, "predicted_n": 40, "predicted_per_second": 9.8}


def session(script, cols=100, rows=30, first_row=1, mode="pinned", **kw):
    """run a chat on a VT emulator with a scripted keyboard; returns (vt, raw output, chat)"""
    vt = VT(cols, rows)
    raw = []

    def write(s):
        raw.append(s)
        vt.feed(s)
    scr = kt_screen.Screen(write=write, size_fn=lambda: (vt.cols, vt.rows), mode=mode, first_row=first_row)
    chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr, inp=lambda: FakeInput(script(vt) if callable(script) else script), **kw)
    th = threading.Thread(target=chat.run, daemon=True)
    th.start()
    th.join(30)
    return vt, "".join(raw), chat, th


# 1. a question, a reply: the bar stays at the bottom, the text is above it
fake.script([("c", "Hello from the "), ("c", "fake model. "), ("c", "It has two sentences.")], timings=TM)
vt, raw, chat, th = session([(0.2, typed("hi there")), (0.3, [ENTER]), (1.5, [CTRL_C])])
t = vt.text()
check("the run ended on Ctrl+C at the prompt", not th.is_alive())
check("the reply is in the top part of the screen", any("Hello from the fake model." in l for l in t[:20]))
check("the question stays in the history", any(l.startswith("❯ hi there") for l in t[:20]))
check("the real speed is under the reply", any("9.8 t/s · 40 tokens" in l for l in t[:20]))
check("the bar is gone again after the run (the terminal is given back)", all(not l.strip() for l in t[-3:]) or "Alt+F feedback" not in "\n".join(t[-3:]))
check("the scroll region is reset at the end", vt.top == 0 and vt.bottom == vt.rows - 1)
check("the cursor is visible again", vt.cursor_visible)
check("after the exit the cursor is on the bottom row (one new line was written there)", vt.r == vt.rows - 1, f"row {vt.r + 1}")

# 2. while the chat runs: the border, the input row and the hint row are the last three rows
snap = {}
fake.script([("c", "Short reply.")], timings=TM)
vt, raw, chat, th = session(lambda vt: [(0.4, lambda: snap.update(rows=list(vt.text()), attr=vt.style_at(vt.rows - 2, 4))), (0.5, [CTRL_C])])
rows = snap["rows"]
check("last rows: border, input line, status line (keys at its right end)", rows[-3].strip().startswith("──") and rows[-2].strip().startswith("❯") and rows[-1].rstrip().endswith("/help · Alt+F feedback · Ctrl+C quits"), repr(rows[-3:]))
check("the border covers the width (98 of 100 columns)", len(rows[-3].strip()) == 98, str(len(rows[-3].strip())))
check("the space between the text and the bar is empty (the box is not right under the text)", all(not l.strip() for l in rows[8:-3]))

# 3. typing shows in the input row with a caret, backspace and arrows edit
snap = {}
vt, raw, chat, th = session(lambda vt: [(0.2, typed("abc")), (0.3, [Event("left", "", False), Event("backspace", "", False)]), (0.4, typed("X")),
                                         (0.5, lambda: snap.update(row=vt.text()[-2], attr=list(vt.attr[-2]))), (0.6, [CTRL_C])])
check("typing, Left and Backspace edit the input", snap["row"].strip().startswith("❯ aXc"), snap["row"].strip())
check("the caret is drawn in reverse video", any("7" in a.split(";") for a in snap["attr"]))

# 4. while the model answers the input is dim and the hint changes; Ctrl+C stops the answer, a second Ctrl+C quits
fake.script([("c", "word " * 4, 0.0)] + [("c", "more ", 0.25)] * 40, timings=TM)
snap = {}
vt, raw, chat, th = session(lambda vt: [(0.1, typed("tell me a lot")), (0.2, [ENTER]), (0.9, lambda: snap.update(rows=list(vt.text()), attr=list(vt.attr[-2]))),
                                         (1.0, [CTRL_C]), (1.8, lambda: snap.update(after=list(vt.text()))), (2.0, [CTRL_C])])
check("busy: the status line says Ctrl+C stops the answer", snap["rows"][-1].rstrip().endswith("Ctrl+C stops the answer"), snap["rows"][-1].strip())
check("busy: the input row is dim", any("38;2;128;134;144" in a for a in snap["attr"]))
text_after = "\n".join(snap["after"])
check("Ctrl+C stopped the answer (the speed line says stopped), the chat went on", "stopped" in text_after and snap["after"][-1].rstrip().endswith("Ctrl+C quits"))
check("the second Ctrl+C quit the chat", not th.is_alive())

# 5. multi-line: Shift+Enter and a paste insert a new line, the bar grows, the text above stays visible
fake.script([("c", "A line of reply text that must stay visible when the bar grows.")], timings=TM)
snap = {}
vt, raw, chat, th = session(lambda vt: [(0.1, typed("one")), (0.2, [SHIFT_ENTER]), (0.25, typed("two")), (0.3, [Event("char", "p", False), Event("char", "q", False), ENTER, Event("char", "r", False)]),
                                         (0.4, lambda: snap.update(rows=list(vt.text()))), (0.5, [CTRL_C])])
rows = snap["rows"]
inputs = [l.strip() for l in rows[-6:-1] if l.strip()]
check("Shift+Enter and a paste newline: three input lines, nothing was sent", len(chat.messages) == 0 and inputs[-3:] == ["❯ one", "twopq", "r"], repr(inputs))
check("the bar is taller now (border + 4 input rows + hint)", rows[-1].rstrip().endswith("Ctrl+C quits") and sum(1 for l in rows[-8:] if l.strip()) >= 5, repr(rows[-8:]))

# 6. the text region only scrolls: a long conversation keeps the bar in place and the lines go to the scrollback
fake.script([("c", "line of text\n" * 12)], timings=TM)
snap = {}
vt, raw, chat, th = session(lambda vt: [(0.1, typed("a")), (0.15, [ENTER]), (0.5, typed("b")), (0.55, [ENTER]), (0.9, typed("c")), (0.95, [ENTER]),
                                         (1.4, lambda: snap.update(rows=list(vt.text()), scrolled=vt.scrolled)), (1.5, [CTRL_C])], rows=24)
rows = snap["rows"]
check("after several replies the bar is still the last three rows", rows[-1].rstrip().endswith("Ctrl+C quits") and rows[-3].strip().startswith("──"))
check("the text scrolled inside its region", snap["scrolled"] > 10, f"{snap['scrolled']} lines")

# 7. a resize moves the bar to the new bottom
snap = {}
vt, raw, chat, th = session(lambda vt: [(0.3, lambda: vt.resize(80, 20)), (0.7, lambda: snap.update(rows=list(vt.text()), cols=vt.cols)), (0.9, [CTRL_C])])
rows = snap["rows"]
check("resize 100x30 -> 80x20: the bar is at the new bottom", rows[-1].rstrip().endswith("Ctrl+C quits") and rows[-2].strip().startswith("❯") and rows[-3].strip().startswith("──"), repr(rows[-3:]))
check("resize: the border follows the new width", len(rows[-3].strip()) == 78, str(len(rows[-3].strip())))

# 8. the simple layout (other consoles): no scroll region, the prompt follows the text
fake.script([("c", "plain console reply")], timings=TM)
vt = VT(100, 30)
raw = []
scr = kt_screen.Screen(write=lambda s: (raw.append(s), vt.feed(s)), size_fn=lambda: (100, 30), mode="simple")
c = kt_chat.Chat(fake.port, Path("."), None, screen=scr)
c.messages = [{"role": "user", "content": "x"}]
c._answer()
c._after({"predicted_n": 3, "predicted_per_second": 7.0}, 1.0, False)
check("simple layout: no scroll region is set", "r" not in {s[2:].split(";")[-1][-1] for s in raw if s.startswith("\x1b[1;")} and not any("\x1b[1;" in s and s.endswith("r") for s in raw))
check("simple layout: the reply and its speed are there", any("plain console reply" in l for l in vt.text()) and any("7.0 t/s" in l for l in vt.text()))

# 9. Ctrl+C at the prompt of the real chat (quit_confirm): the first press warns, the second within 3 s quits; typed text is cleared first
WARN = "press Ctrl+C again to quit"
snap = {}
vt, raw, chat, th = session(lambda vt: [(0.2, [CTRL_C]), (0.4, lambda: snap.update(rows=list(vt.text()))), (0.6, [CTRL_C])], ram=False, quit_confirm=True)
check("quit_confirm: the first Ctrl+C at the prompt does not quit", "rows" in snap)
check("quit_confirm: the status line says to press it again", WARN in snap.get("rows", [""])[-1], snap.get("rows", [""])[-1].strip())
check("quit_confirm: the second Ctrl+C quits", not th.is_alive())

snap = {}
vt, raw, chat, th = session(lambda vt: [(0.1, typed("abc")), (0.2, [CTRL_C]), (0.3, lambda: snap.update(a=list(vt.text()))), (0.4, [CTRL_C]), (0.5, lambda: snap.update(b=list(vt.text()))),
                                         (0.6, [CTRL_C])], ram=False, quit_confirm=True)
check("quit_confirm: Ctrl+C with text in the input clears it, no warning yet", "a" in snap and "abc" not in snap["a"][-2] and WARN not in snap["a"][-1], repr(snap.get("a", ["", ""])[-2:]))
check("quit_confirm: the next Ctrl+C warns", "b" in snap and WARN in snap["b"][-1])
check("quit_confirm: and the one after quits", not th.is_alive())

kt_chat.Chat.QUIT_WINDOW = 0.4  # (a second press too late only warns again)
snap = {}
try:
    vt, raw, chat, th = session(lambda vt: [(0.1, [CTRL_C]), (0.8, lambda: snap.update(a=list(vt.text()))), (0.9, [CTRL_C]), (1.0, lambda: snap.update(b=list(vt.text()))),
                                             (1.1, [CTRL_C])], ram=False, quit_confirm=True)
finally:
    kt_chat.Chat.QUIT_WINDOW = 3.0
check("quit_confirm: the warning goes away by itself", "a" in snap and WARN not in snap["a"][-1])
check("quit_confirm: a second Ctrl+C after the time only warns again", "b" in snap and WARN in snap["b"][-1])
check("quit_confirm: and a third one in time quits", not th.is_alive())

fake.script([("c", "word " * 4, 0.0)] + [("c", "more ", 0.25)] * 40, timings=TM)  # Ctrl+C while it answers stops the answer; it does not count as the first press
snap = {}
vt, raw, chat, th = session(lambda vt: [(0.1, typed("tell me a lot")), (0.2, [ENTER]), (0.9, [CTRL_C]), (1.8, lambda: snap.update(a=list(vt.text()))), (1.9, [CTRL_C]),
                                         (2.0, lambda: snap.update(b=list(vt.text()))), (2.1, [CTRL_C])], ram=False, quit_confirm=True)
check("quit_confirm: Ctrl+C that stops an answer is not a first press", "a" in snap and "stopped" in "\n".join(snap["a"]) and WARN not in snap["a"][-1])
check("quit_confirm: the next one at the prompt warns, the one after quits", "b" in snap and WARN in snap["b"][-1] and not th.is_alive())

# the other layouts read the line with input(): KeyboardInterrupt is Ctrl+C
vt = VT(100, 30)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (100, 30), mode="simple")
c = kt_chat.Chat(fake.port, Path("."), None, screen=scr, ram=False, quit_confirm=True)
reads = []


def read_ctrl_c():
    reads.append(1)
    if len(reads) > 3:
        raise EOFError
    raise KeyboardInterrupt


c._read = read_ctrl_c
c._loop(False)
check("simple layout, quit_confirm: the second Ctrl+C quits, the first said so", len(reads) == 2 and any(WARN in l for l in vt.text()), f"{len(reads)} reads")
sys.exit(0 if ok else 1)
