"""Step 5 of the chat UI: the reasoning of a thinking model is drawn apart from the answer. Only two things are reasoning: the reasoning_content field of the stream and
<think> ... </think> tags in the content, nothing else is ever guessed. Dim, indented, under the label 'thinking', an empty line before the answer; --hide-thinking draws
none of it and the working line stays until the answer starts. Fake server, VT emulator, no model, no GPU.
usage: python test_chat_think.py"""
import os
import random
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
from vt_emu import VT  # noqa: E402

kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
ok = True
DIM = (128, 134, 144)


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))


# ------------------------------------------------------------------------------------------------------------------------ 1. the tag splitter
def split_all(text, pieces):
    s = kt_chat.ThinkSplit()
    out = []
    for p in pieces:
        out += s.feed(p)
    out += s.finish()
    merged = []
    for k, t in out:
        if merged and merged[-1][0] == k:
            merged[-1] = (k, merged[-1][1] + t)
        else:
            merged.append((k, t))
    return merged


def ref_split(text):
    """the same rules on the whole text at once"""
    out, inside, bol, i = [], False, True, 0

    def emit(s):
        nonlocal bol
        k = "r" if inside else "c"
        if out and out[-1][0] == k:
            out[-1] = (k, out[-1][1] + s)
        else:
            out.append((k, s))
        bol = s.endswith("\n") or (bol and not s.strip(" \t"))
    while i < len(text):
        if inside and text.startswith("</think>", i):
            inside = False
            i += 8
        elif not inside and bol and text.startswith("<think>", i):
            inside, bol = True, False
            i += 7
        else:
            emit(text[i])
            i += 1
    return out


W = split_all("", ["<think>\nplan\n</think>\n\nAnswer"])
check("a pair of tags splits reasoning from answer", W == [("r", "\nplan\n"), ("c", "\n\nAnswer")], str(W))
for text, want, label in (("use <think> here", [("c", "use <think> here")], "a <think> inside a sentence is text"),
                          ("</think> lone", [("c", "</think> lone")], "a lone </think> is text"),
                          ("a\n<think>x</think>y", [("c", "a\n"), ("r", "x"), ("c", "y")], "a tag at the start of a line counts"),
                          ("  <think>x</think>", [("c", "  "), ("r", "x")], "blanks before a tag at the start of a line are fine (they stay content)"),
                          ("<think>a < b</think>c", [("r", "a < b"), ("c", "c")], "a < inside the reasoning is text"),
                          ("<<think>x", [("c", "<<think>x")], "<<think> is text"),
                          ("<think>one</think>\n<think>two</think>end", [("r", "one"), ("c", "\n"), ("r", "two"), ("c", "end")], "two blocks"),
                          ("<thin", [("c", "<thin")], "the start of a tag at the end of the stream is text"),
                          ("<think", [("c", "<think")], "so is <think without >"),
                          ("<THINK>x</THINK>", [("c", "<THINK>x</THINK>")], "only the exact lowercase tags"),
                          ("<thinking>x</thinking>", [("c", "<thinking>x</thinking>")], "<thinking> is not <think>"),
                          ("Thinking: x\nAnswer", [("c", "Thinking: x\nAnswer")], "no guessing by words")):
    got = split_all(text, [text])
    check(f"splitter: {label}", got == want, str(got))
bad = []
for text in ("<think>\nplan A\n</think>\n\nThe answer <think> stays\n<think>x</think>\n</think>y <th", "a<b<think>c\n<think>d</think></think>e\n  <think>f</think>"):
    ref = ref_split(text)
    for chunks in ([text], [c for c in text], [text[i:i + 3] for i in range(0, len(text), 3)]):
        if split_all(text, chunks) != ref:
            bad.append((text[:20], chunks[:2]))
    rnd = random.Random(7)
    for _ in range(40):
        pieces, i = [], 0
        while i < len(text):
            n = rnd.randint(1, 9)
            pieces.append(text[i:i + n])
            i += n
        if split_all(text, pieces) != ref:
            bad.append((text[:20], pieces[:3]))
check("splitter: the same result however the text is cut (1 character, 3, 40 random cuts) and as on the whole text", not bad, str(bad[:2]))
TOK = ["<think>", "</think>", "<", "<th", "ink>", "</", "think", ">", "\n", " ", "x", "ab", "  ", "<think>\n", "\n</think>"]
bad = []
for k in range(1500):
    rnd = random.Random(k)
    text = "".join(rnd.choice(TOK) for _ in range(rnd.randint(1, 30)))
    ref = ref_split(text)
    pieces, i = [], 0
    while i < len(text):
        n = rnd.randint(1, 6)
        pieces.append(text[i:i + n])
        i += n
    if split_all(text, pieces) != ref:
        bad.append((k, text))
check("splitter: 1500 random tag-like texts agree with the whole-text rules", not bad, str(bad[:1]))

# ------------------------------------------------------------------------------------------------------------------------ 2. in the chat
fake = FakeLlama()
TM = {"prompt_n": 5, "prompt_per_second": 9.0, "predicted_n": 40, "predicted_per_second": 9.7}


def chat_on(smooth=0, cols=80, rows=40, hide=False, mode="simple", show=True):
    vt = VT(cols, rows)
    scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode=mode)
    return kt_chat.Chat(fake.port, Path("."), None, screen=scr, smooth=smooth, hide_thinking=hide, show_thinking=show), vt


def ask(c, vt):
    c.messages = [{"role": "user", "content": "hi"}]
    return c._answer()


def style_of(vt, needle):
    for r, row in enumerate(vt.text(strip=False)):
        col = row.find(needle)
        if col >= 0:
            nums = [int(x) for x in vt.attr[r][col].split(";") if x.isdigit()]
            color, ital, i = None, False, 0
            while i < len(nums):
                if nums[i] == 38 and i + 4 < len(nums) and nums[i + 1] == 2:
                    color = tuple(nums[i + 2:i + 5])
                    i += 4
                ital = ital or nums[i] == 3
                i += 1
            return color, ital, col
    raise AssertionError(f"{needle!r} is not on the screen")


def lines(vt):
    t = [l for l in vt.text()]
    while t and not t[-1].strip():
        t.pop()
    while t and not t[0].strip():
        t.pop(0)
    return t


def grid(vt):
    return vt.text(strip=False), [list(r) for r in vt.attr]


# a) the reasoning_content field
fake.script([("r", "Let me think. "), ("r", "Step one."), ("c", "The "), ("c", "answer is **42**.")], timings=TM)
c, vt_a = chat_on()
text, tm, stopped = ask(c, vt_a)
t = lines(vt_a)
check("field: the label, the reasoning indented under it, an empty line, then the answer", t == ["  thinking", "    Let me think. Step one.", "", "  The answer is 42."], str(t))
check("field: the label is dim and italic, the reasoning dim, the answer in the normal colour", style_of(vt_a, "thinking")[:2] == (DIM, True) and style_of(vt_a, "Let me")[:2] == (DIM, False)
      and style_of(vt_a, "The answer")[0] is None and style_of(vt_a, "42")[0] is not None)
check("field: the answer text (for /copy and the history) has no reasoning in it", text == "The answer is **42**." and c.last_text == text, repr(text))

# b) <think> tags in the content, cut anywhere
body = "<think>\nLet me think. Step one.\n</think>\n\nThe answer is **42**."
for size in (1, 2, 3, 7, 100):
    fake.script([("c", body[i:i + size]) for i in range(0, len(body), size)], timings=TM)
    c, vt_b = chat_on()
    text, tm, stopped = ask(c, vt_b)
    check(f"tags: pieces of {size} characters give the same screen as the field, and no tag is left", grid(vt_b) == grid(vt_a) and "think>" not in "\n".join(vt_b.text()) and text == "The answer is **42**.", repr(text) if text != "The answer is **42**." else "")

# c) text that only looks like a tag is text
fake.script([("c", "Wrap the reasoning in <think> and </think> tags, e.g.\n"), ("c", "`<think>`")], timings=TM)
c, vt_c = chat_on()
text, tm, _ = ask(c, vt_c)
check("literal: <think> inside a sentence and in backticks is text, nothing is taken for reasoning", "thinking" not in "\n".join(vt_c.text()) and "<think> and </think> tags" in "\n".join(vt_c.text()) and "<think>" in text, str(lines(vt_c)))

# d) markdown in the answer after the reasoning, a second block, an all-blank reasoning
fake.script([("r", "plan\n"), ("c", "## Result\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n- ok\n"), ("r", "wait, check again"), ("c", "Done **now**.")], timings=TM)
c, vt_d = chat_on()
text, tm, _ = ask(c, vt_d)
t = lines(vt_d)
check("the answer after the reasoning is still markdown (heading, table, list)", "  Result" in t and any(l.startswith("  ┌") for l in t) and "  • ok" in t, str(t))
check("a second reasoning block gets its own label and a blank line after it", t.count("  thinking") == 2 and t[-3:] == ["    wait, check again", "", "  Done now."] and text == "## Result\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n- ok\nDone **now**.", str(t[-4:]))
fake.script([("r", "\n"), ("r", "  "), ("c", "Just the answer.")], timings=TM)
c, vt_e = chat_on()
ask(c, vt_e)
check("a reasoning of only blanks draws nothing (no empty label)", lines(vt_e) == ["  Just the answer."], str(lines(vt_e)))

# e) smoothing does not change the screen
fake.script([("r", "Let me think. ", 0.02), ("r", "Step one.", 0.02), ("c", "The ", 0.02), ("c", "answer is **42**.", 0.02)], timings=TM)
c, vt_f = chat_on(smooth=1)
ask(c, vt_f)
check("smoothing on: the same screen for field reasoning", grid(vt_f) == grid(vt_a))
fake.script([("c", body[i:i + 4], 0.01) for i in range(0, len(body), 4)], timings=TM)
c, vt_g = chat_on(smooth=2)
ask(c, vt_g)
check("smoothing on (1.5 s): the same screen for tag reasoning", grid(vt_g) == grid(vt_a))

# f) --hide-thinking: nothing of the reasoning is drawn, the working line stays until the answer starts
snap = {}
fake.script([("r", "hmm ", 0.06)] * 12 + [("c", "The ", 0.02), ("c", "answer.", 0.02)], timings=TM)
c, vt_h = chat_on(hide=True)
threading.Timer(0.45, lambda: snap.update(mid=list(vt_h.text()))).start()
text, tm, _ = ask(c, vt_h)
mid = "\n".join(snap["mid"])
check("hidden: while it thinks the working line stays (no animation in the tests: 'generating…'), and no reasoning is on the screen", "generating" in mid and "hmm" not in mid,
      repr(mid.strip()[:60]))
check("hidden: afterwards only the answer is there, no label, no reasoning", lines(vt_h) == ["  The answer."] and text == "The answer.", str(lines(vt_h)))
snap = {}
body2 = "<think>" + "hmm " * 12 + "</think>The answer."
fake.script([("c", body2[i:i + 2], 0.02) for i in range(0, len(body2), 2)], timings=TM)
c, vt_i = chat_on(hide=True)
text, tm, _ = ask(c, vt_i)
check("hidden: tag reasoning is hidden too", lines(vt_i) == ["  The answer."] and text == "The answer.", str(lines(vt_i)))

# g) the user stops it while it thinks
fake.script([("r", "hmm ", 0.04)] * 80, timings=TM)
c, vt_j = chat_on(smooth=1)
threading.Timer(0.8, c._abort).start()
t0 = time.time()
text, tm, stopped = ask(c, vt_j)
shown = "".join(l.strip().replace(" ", "") for l in lines(vt_j) if "thinking" not in l)
check("stopped while thinking: it ends at once, and the reasoning received so far is on the screen", stopped and time.time() - t0 < 1.8 and shown.startswith("hmm") and text == "", f"{time.time() - t0:.2f} s, {len(shown) // 3} words")

# h) the speed line and the history
fake.script([("r", "Let me think. "), ("c", "Answer.")], timings=TM)
c, vt_k = chat_on()
c._generate("question")
check("the speed line is under the answer as always; the reasoning stays with the answer in the history (the next prompt then matches the server's cache)",
      any("9.7 t/s · 40 tokens" in l for l in vt_k.text()) and c.messages[-1] == {"role": "assistant", "content": "Answer.", "reasoning_content": "Let me think. "},
      str(c.messages[-1]))

# i) the pinned layout
from kt_console import Event  # noqa: E402


class FakeInput:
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


fake.script([("r", "Let me think about this for a while, there is a lot to weigh up here. " * 3, 0.0), ("c", "The answer is 42.", 0.1)], timings=TM)
snap = {}
vt = VT(70, 24)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode="pinned")
keys = [(0.1, [Event("char", "g", False), Event("char", "o", False)]), (0.15, [Event("enter", "", False)]), (2.2, lambda: snap.update(rows=list(vt.text()))), (2.3, [Event("ctrl", "c", False)])]
chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr, inp=lambda: FakeInput(keys), smooth=1, show_thinking=True)
th = threading.Thread(target=chat.run, daemon=True)
th.start()
th.join(30)
rows = snap["rows"]
check("pinned: the label, the wrapped reasoning (indented), the answer and the bar", any(l.strip() == "thinking" for l in rows) and any(l.startswith("    Let me think") for l in rows) and any(l.startswith("    ") and "weigh up" in l for l in rows)
      and any("The answer is 42." in l for l in rows) and rows[-3].strip().startswith("──") and rows[-1].rstrip().endswith("/help"), str([l for l in rows if l.strip()][:8]))
sys.exit(0 if ok else 1)
