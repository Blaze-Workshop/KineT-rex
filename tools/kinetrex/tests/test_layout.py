"""Layout regression test, in-process: the chat (pinned layout) writes into pyte, a fake server answers, a scripted keyboard types. After every case the last
three rows must be the bar and pyte's scroll region must be rows 1..H-3 (0-based: top 0, bottom H-4); at 120x30, 80x24 and 160x40.
The same cases against the real `kinetrex chat` in a Windows pseudo console: test_layout_conpty.py.   Run: python -m pytest tools/kinetrex/tests"""
import os
import queue
import sys
import threading
import time
from pathlib import Path

import pyte
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kt_chat  # noqa: E402
import kt_screen  # noqa: E402
import kt_ui  # noqa: E402
from fake_llama import FakeLlama  # noqa: E402
from kt_console import Event  # noqa: E402
from layout_cases import CODE, SIZES, SPEED, TM, bar_problems, long_answer  # noqa: E402


class Term:
    """a pyte screen that the chat writes into; the Screen reads its size from it"""

    def __init__(self, cols, rows):
        self.lock = threading.Lock()
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.Stream(self.screen)
        self.raw = []

    def write(self, s):
        with self.lock:
            self.raw.append(s)
            self.stream.feed(s)

    def size(self):
        with self.lock:
            return self.screen.columns, self.screen.lines

    def rows(self):
        with self.lock:
            return [line.rstrip() for line in self.screen.display]

    def margins(self):
        with self.lock:
            m = self.screen.margins
            return None if m is None else (m.top, m.bottom)

    def resize(self, cols, rows):
        with self.lock:
            self.screen.resize(rows, cols)


class Keys:
    """the keyboard: the test puts events in, the chat takes them out (ConsoleInput's interface)"""

    def __init__(self):
        self.q = queue.Queue()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def events(self, timeout):
        try:
            return self.q.get(timeout=timeout)
        except queue.Empty:
            return []

    def type(self, text, enter=True):
        for ch in text:  # one key per read, as typed
            self.q.put([Event("char", ch, False)])
        if enter:
            self.q.put([Event("enter", "", False)])

    def ctrl(self, ch):
        self.q.put([Event("ctrl", ch, False)])


def wait_for(term, pred, timeout=10.0, settle=0.25):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred(term.rows()):
            time.sleep(settle)
            return term.rows()
        time.sleep(0.02)
    raise AssertionError("the screen never got there:\n" + "\n".join(term.rows()))


def assert_layout(term, busy=False):
    cols, rows = term.size()
    probs = bar_problems(term.rows(), cols, busy)
    assert not probs, "\n".join(probs) + "\n" + "\n".join(term.rows())
    assert term.margins() == (0, rows - 4), f"scroll region {term.margins()}, expected rows 1..{rows - 3}"


@pytest.fixture(scope="module")
def fake():
    f = FakeLlama()
    yield f
    f.close()


@pytest.mark.parametrize("cols,rows", SIZES)
def test_bar_stays_at_the_bottom(fake, cols, rows):
    kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
    term, keys = Term(cols, rows), Keys()
    for i in range(1, 9):  # a banner of 8 rows stands at the top, as in kinetrex chat
        term.write(f"banner row {i}\r\n")
    scr = kt_screen.Screen(write=term.write, size_fn=term.size, mode="pinned", first_row=9)
    chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr, inp=lambda: keys, kv="q8", ram=False)
    th = threading.Thread(target=chat.run, daemon=True)
    th.start()
    try:
        # startup: the bar at the bottom at once, the space between the text and the bar empty
        r = wait_for(term, lambda r: any("ready." in x for x in r))
        assert_layout(term)
        assert r[0].startswith("banner row 1") and all(not x for x in r[10:-3])

        # a short first reply
        fake.script([("c", "Hello from the fake model. "), ("c", "Two sentences.")], timings=TM)
        keys.type("hi there")
        wait_for(term, lambda r: any(SPEED.search(x) for x in r))
        assert_layout(term)

        # a long reply: the text region scrolls, the bar does not
        fake.script([("c", long_answer(rows))], timings=TM)
        keys.type("a long one")
        r = wait_for(term, lambda r: any(SPEED.search(x) for x in r))
        assert_layout(term)
        assert "the end." in "\n".join(r[-8:]) and not any("banner row 1" in x for x in r)

        # a code block with a line that wraps under itself
        fake.script([("c", CODE[i:i + 7]) for i in range(0, len(CODE), 7)], timings=TM)
        keys.type("code please")
        r = wait_for(term, lambda r: any("That is all." in x for x in r) and any(SPEED.search(x) for x in r))
        assert_layout(term)
        assert any("def area(w, h):" in x for x in r)

        # an error message from the server
        fake.script([("c", "x")], refuse="the request exceeds the available context size")
        keys.type("too long")
        wait_for(term, lambda r: any("the server refused the request" in x for x in r))
        assert_layout(term)

        # Ctrl+C stops an answer: the bar is the busy one while it streams, the idle one after
        fake.script([("c", "word ")] + [("c", "more ", 0.08)] * 60, timings=TM)
        keys.type("tell me a lot")
        wait_for(term, lambda r: any("more more" in x for x in r), settle=0.1)
        assert_layout(term, busy=True)
        keys.ctrl("c")
        wait_for(term, lambda r: any("stopped" in x for x in r))
        assert_layout(term)

        # /clear: a fresh screen, as at the start (the banner at the top, nothing of the conversation on it), the bar where it was
        keys.type("/clear")
        wait_for(term, lambda r: any("ready." in x for x in r) and not any("the end." in x for x in r))
        r = term.rows()
        assert any("KineT-rex" in x for x in r[:3]) and not any("code please" in x or "tell me a lot" in x or "stopped" in x for x in r), "\n".join(r)
        assert_layout(term)

        # the window gets smaller, then bigger: the region is set again, the bar goes to the new bottom
        for c2, r2 in ((cols - 20, rows - 6), (cols + 10, rows + 6)):
            term.resize(c2, r2)
            wait_for(term, lambda r: len(r) == r2 and not bar_problems(r, c2), settle=0.3)
            assert_layout(term)
        fake.script([("c", "after the resize")], timings=TM)
        keys.type("again")
        wait_for(term, lambda r: any("after the resize" in x for x in r) and any(SPEED.search(x) for x in r))
        assert_layout(term)

        # /exit gives the terminal back: no region, the bar erased, the cursor visible on the bottom row
        keys.type("/exit")
        th.join(10)
        assert not th.is_alive()
        with term.lock:
            m, cur = term.screen.margins, term.screen.cursor
            final = [line.rstrip() for line in term.screen.display]
            assert m is None or (m.top, m.bottom) == (0, term.screen.lines - 1)
            assert not cur.hidden and cur.y == term.screen.lines - 1
        assert not any("Alt+F feedback" in x or x.startswith(" ❯") for x in final)
    finally:
        keys.ctrl("c")
        th.join(5)


def test_a_crash_gives_the_terminal_back(fake):
    """an error the chat does not expect (here: the keyboard fails): the region is reset, the bar erased and the cursor visible before the error goes up"""
    kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
    term = Term(100, 24)

    class Broken(Keys):
        def events(self, timeout):
            raise RuntimeError("the keyboard broke")
    scr = kt_screen.Screen(write=term.write, size_fn=term.size, mode="pinned")
    chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr, inp=lambda: Broken(), ram=False)
    with pytest.raises(RuntimeError):
        chat.run()
    with term.lock:
        m, cur = term.screen.margins, term.screen.cursor
        assert m is None or (m.top, m.bottom) == (0, 23)
        assert not cur.hidden and cur.y == 23
    assert not any("Alt+F feedback" in x for x in term.rows())


@pytest.mark.parametrize("cols,rows", SIZES)
def test_the_bar_grows_with_a_long_input_and_the_text_stays_intact(fake, cols, rows):
    """a question longer than the bar's width makes the bar one row taller (the text scrolls up one row), sending it makes the bar short again: nothing of the text
    above is overwritten, and the next reply comes under the earlier one (a v0.2 bug: the text cursor was put one row too high after the bar shrank)"""
    kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
    term, keys = Term(cols, rows), Keys()
    scr = kt_screen.Screen(write=term.write, size_fn=term.size, mode="pinned")
    chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr, inp=lambda: keys, ram=False)
    th = threading.Thread(target=chat.run, daemon=True)
    th.start()
    try:
        wait_for(term, lambda r: any("ready." in x for x in r))
        fake.script([("c", "reply one")], timings=TM)
        keys.type("first")
        wait_for(term, lambda r: any(SPEED.search(x) for x in r))
        keys.type("word " * (cols // 4), enter=False)  # about 1.25 rows of input
        r = wait_for(term, lambda r: r[-4].startswith(" " + "─" * 10) and r[-1].rstrip().endswith("Ctrl+C quits"))
        assert any("reply one" in x for x in r) and sum(bool(SPEED.search(x)) for x in r) == 1  # the text moved up by one row, intact
        assert r[-3].startswith(" ❯ word") and r[-2].startswith("   ") and r[-2].strip()  # the input wraps at the width, not at a word
        keys.ctrl("u")
        r = wait_for(term, lambda r: bar_problems(r, cols) == [])
        assert any("reply one" in x for x in r) and sum(bool(SPEED.search(x)) for x in r) == 1
        fake.script([("c", "reply two")], timings=TM)
        keys.type("second")
        r = wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 2)
        text = [x.strip() for x in r]
        assert text.index("reply one") < text.index("❯ second") < text.index("reply two"), "\n".join(r)
        assert sum(bool(SPEED.search(x)) for x in r) == 2 and not bar_problems(r, cols), "\n".join(r)
    finally:
        keys.ctrl("c")
        th.join(5)


def test_status_line_drops_items_from_the_right():
    kt_ui.init({"mode": "full"}, {"KT_COLOR": "off", "KT_GLYPHS": "braille"})
    bar = kt_screen.PromptBar()
    bar.items = [("ctx 1.2k/16k", "dim"), ("kv q8/q4", "dim"), ("ram 4.1G free", "warn")]
    wide = bar.status_line(120)
    assert wide.startswith(" ctx 1.2k/16k · kv q8/q4 · ram 4.1G free") and wide.endswith("/help · Alt+F feedback · Ctrl+C quits") and len(wide) <= 119
    mid = bar.status_line(60)
    assert mid.startswith(" ctx 1.2k/16k · kv q8/q4 · ram 4.1G free") and mid.rstrip().endswith("/help") and len(mid) <= 59
    narrow = bar.status_line(36)
    assert narrow.strip() == "ctx 1.2k/16k · kv q8/q4" or narrow.strip().startswith("ctx 1.2k/16k"), narrow
    assert len(narrow) <= 35
    bar.busy = True
    assert bar.status_line(120).endswith("Ctrl+C stops the answer")


def test_line_layout_moves_no_cursor(fake):
    """--no-anim / KT_LAYOUT=line: wrapped words and code, but not one cursor movement, erase or scroll region (only colours)"""
    kt_ui.init({"mode": "full", "animation": "off"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
    out = []
    scr = kt_screen.Screen(write=out.append, size_fn=lambda: (60, 20), mode="line")
    chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr)
    fake.script([("c", "A sentence that is long enough to wrap twice on a narrow screen of sixty columns, word by word. "), ("c", CODE)], timings=TM)
    chat.messages = [{"role": "user", "content": "x"}]
    chat._answer()
    chat._after(TM, 1.0, False)
    scr.flush()
    raw = "".join(out)
    moves = [m for m in kt_screen.ANSI_RE.findall(raw) if not m.endswith("m")]
    assert not moves, moves[:10]
    lines = kt_screen.ANSI_RE.sub("", raw).split("\n")
    assert all(kt_screen.str_width(x.rstrip("\r")) <= 59 for x in lines), max(lines, key=len)
    assert "word by word." in kt_screen.ANSI_RE.sub("", raw).replace("\r\n", " ")


def test_layout_detection(monkeypatch):
    """the pinned layout is chosen in a pseudo console without WT_SESSION (Windows Terminal as the default terminal): the bug of v0.1"""
    kt_ui.init({"mode": "full"}, {"KT_COLOR": "on"})
    kt_ui.state["vt"], kt_ui.state["anim"] = True, "on"
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    for k in ("WT_SESSION", "TERM_PROGRAM", "ConEmuANSI", "KT_LAYOUT"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(kt_screen, "console_kind", lambda: "conpty")
    assert kt_chat.default_layout() == "pinned"
    monkeypatch.setattr(kt_screen, "console_kind", lambda: "conhost")
    assert kt_chat.default_layout() == ("pinned" if os.name != "nt" else "simple")
    kt_ui.state["anim"] = "off"
    assert kt_chat.default_layout() == "line"
    monkeypatch.setattr(sys.stdout, "isatty", lambda: False, raising=False)
    assert kt_chat.default_layout() == "plain"
