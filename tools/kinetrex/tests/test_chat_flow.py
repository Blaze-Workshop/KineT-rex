"""The chat against a fake llama-server, drawn into a VT emulator: the answer, the real speed under it, a cut-off by the context, a refused request, code that is
never touched (real model code from the Flappy Bird attempt), /code to a file and to the clipboard. No model, no GPU.
usage: python test_chat_flow.py"""
import contextlib
import ctypes
import io
import os
import re
import sys
import tempfile
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kt_chat  # noqa: E402
import kt_screen  # noqa: E402
import kt_ui  # noqa: E402
from fake_llama import FakeLlama  # noqa: E402
from vt_emu import VT  # noqa: E402

kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))


fake = FakeLlama()


def chat_on(cols=120, rows=60):
    vt = VT(cols, rows)
    scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows))
    c = kt_chat.Chat(fake.port, Path("."), None, screen=scr)
    return c, vt


def turn(c, question="write something"):
    c.messages = [{"role": "user", "content": question}]
    text, timings, stopped = c._answer()
    if text is not None:
        c._after(timings, 434.1, stopped)
    return text, timings


TM = {"prompt_n": 12, "prompt_per_second": 9.0, "predicted_n": 4068, "predicted_per_second": 9.4}

# 1. a normal answer: the engine's own speed under it
fake.script([("c", "Here is "), ("c", "the first part "), ("c", "of a long answer")], timings=TM)
c, vt = chat_on()
text, tm = turn(c)
screen = "\n".join(vt.text())
check("the answer is on the screen", "Here is the first part of a long answer" in screen)
check("under it the real speed of the engine (from its timings)", "9.4 t/s · 4068 tokens · 434.1 s" in screen)
check("no cut-off notice for a normal end", "cut off" not in screen)

# 2. cut by the context
fake.script([("c", "a long answer that did not end")], finish="length", timings=TM)
c, vt = chat_on()
turn(c)
screen = "\n".join(vt.text())
check("a cut-off answer says the context is full and names its size", "cut off" in screen and "4096 tokens" in screen and "--ctx auto" in screen)

# 3. a refused request
fake.script([], refuse="the request exceeds the available context size")
c, vt = chat_on()
text, tm = turn(c)
screen = "\n".join(vt.text())
check("a refused request shows the reason and /clear", text is None and "exceeds" in screen and "/clear" in screen)

# 4. code goes through untouched (the real Qwen3.8 attempt, repaired)
code = "".join(f"<p>line {i}</p>\n" for i in range(40)) + "<p>" + "a long line of text in the page " * 4 + "</p>\n"
longest = max(len(l) for l in code.splitlines())
answer = "Here is the game, a single file:\n\n```html\n" + code + "```\n\nOpen it in a browser."
pieces = [("c", answer[i:i + 7]) for i in range(0, len(answer), 7)]
fake.script(pieces, timings=TM)
c, vt = chat_on(cols=longest + 10, rows=len(code.splitlines()) + 40)
turn(c)
rows = vt.text()
a = next(i for i, l in enumerate(rows) if l.startswith("─ html ")) + 1  # the fence is drawn as a rule with the language in it
shown = rows[a:a + len(code.splitlines())]
check(f"code is on the screen exactly as written ({len(code.splitlines())} lines, longest {longest})", shown == [l.rstrip() for l in code.splitlines()])
c, vt = chat_on(cols=60, rows=len(code.splitlines()) + 40)
turn(c)
rows = vt.text()
a = next(i for i, l in enumerate(rows) if l.startswith("─ html ")) + 1
narrow = rows[a:a + len(code.splitlines())]
orig = code.splitlines()
end = next(i for i in range(a, len(rows)) if rows[i].startswith("─"))
narrow = rows[a:end]
check("on a narrow screen long code lines wrap under themselves: nothing is cut off or lost, no row is wider than the screen", "…" not in "".join(narrow) and len(narrow) > len(orig)
      and "".join("".join(narrow).split()) == "".join("".join(orig).split()) and all(len(n) <= 59 for n in narrow), str(narrow[:4]))
check("the answer around the code is wrapped prose", any("Open it in a browser." in l for l in rows))

# 5. /code: to a file, to the clipboard, a cut-off answer
c, vt = chat_on()
c.last_text = answer
with tempfile.TemporaryDirectory() as td:
    target = Path(td) / "game.html"
    c._command(f"/code {target}")
    check("/code FILE writes the code exactly", target.read_text(encoding="utf-8") == code)


def get_clip():
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    u.GetClipboardData.restype = ctypes.c_void_p
    k.GlobalLock.restype, k.GlobalLock.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    if not u.OpenClipboard(None):
        return None
    try:
        h = u.GetClipboardData(13)
        if not h:
            return ""
        p = k.GlobalLock(h)
        t = ctypes.wstring_at(p)
        k.GlobalUnlock(h)
        return t
    finally:
        u.CloseClipboard()


saved = get_clip()
if saved is None:
    print("SKIP clipboard: it cannot be opened in this session")
else:
    try:
        c._command("/code")
        got = get_clip()
        check("/code puts the code on the clipboard", got is not None and got.replace("\r\n", "\n") == code)
    finally:
        kt_chat.set_clipboard(saved)
        check("the clipboard of the user was restored", (get_clip() or "").replace("\r\n", "\n") == saved.replace("\r\n", "\n"))
c, vt = chat_on()
c.last_text = "intro\n\n```html\n" + code[:200]
with tempfile.TemporaryDirectory() as td:
    c._command(f"/code {Path(td) / 'x.html'}")
check("a cut-off answer says its code is incomplete", "incomplete" in "\n".join(vt.text()))
c, vt = chat_on()
c.last_text = "only words"
c._command("/code")
check("an answer without code says so", "no code" in "\n".join(vt.text()))

# 6. the conversation is sent in full
fake.script([("c", "ok")], timings=TM)
c, vt = chat_on()
c.messages = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "answer"}, {"role": "user", "content": "second"}]
c._answer()
check("every turn sends the whole conversation", [m["content"] for m in fake.requests[-1]["messages"]] == ["first", "answer", "second"])
sys.exit(0 if ok else 1)
