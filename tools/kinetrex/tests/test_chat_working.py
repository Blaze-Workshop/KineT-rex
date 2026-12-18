"""Fix 3 of the chat UI: the working line (kt_ui.Working): '<spinner> Roaring… 12s · 140 tokens', a dino verb that changes every ~2.5 s (at random, never twice in a
row) with a light sliding over it, the engine's own token count; drawn at most 10 times a second by the low-priority drawing thread. In the pinned layout it stands in
the bar for the whole answer (the count goes on with the tokens the engine makes); in the simple one where the answer starts, gone with its first character; a still
'generating…' without animation, nothing in a pipe. Fake server, VT emulator, no model, no GPU.
usage: python test_chat_working.py"""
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
import kt_screen  # noqa: E402
import kt_ui  # noqa: E402
from fake_llama import FakeLlama  # noqa: E402
from kt_console import Event  # noqa: E402
from vt_emu import VT  # noqa: E402

kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
ok = True
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))


def plain(s):
    return ANSI.sub("", s)


# ------------------------------------------------------------------------------------------------------------------------ 1. the line itself
kt_ui.state["anim"] = "on"
w = kt_ui.Working("dino", t0=0.0, rnd=random.Random(7))
LINE = re.compile(r"^([" + re.escape(kt_ui.DOTS) + r"]) (" + "|".join(re.escape(v) for v in kt_ui.WORK_VERBS) + r")… (\d+)s( · (\d+) tokens)?$")
m = LINE.match(plain(w.text(12.3)))
check("the line: '<spinner> Verb… 12s' (no tokens while the engine has said nothing)", m and m.group(3) == "12" and not m.group(4), plain(w.text(12.3)))
w.tokens = 140
m = LINE.match(plain(w.text(12.3)))
check("... and ' · 140 tokens' once the engine counts", m and m.group(5) == "140", plain(w.text(12.3)))
w = kt_ui.Working("dino", t0=0.0, rnd=random.Random(1))
seq, prev, times = [], None, []
for k in range(3000):
    t = k * 0.1
    v = w.verb_at(t)
    if v != prev:
        seq.append(v)
        times.append(round(t, 1))
        prev = v
gaps = {round(b - a, 1) for a, b in zip(times, times[1:])}
check(f"the verb changes every 2.5 s ({len(seq)} verbs in 300 s), at random, never the same one twice in a row", gaps == {2.5} and all(a != b for a, b in zip(seq, seq[1:]))
      and len(seq) == 120, str(sorted(gaps)))
check("... every one of the 14 verbs comes up, nothing else", set(seq) == set(kt_ui.WORK_VERBS) and len(kt_ui.WORK_VERBS) == 14, str(sorted(set(kt_ui.WORK_VERBS) - set(seq))))
seq2 = []
w2 = kt_ui.Working("dino", t0=0.0, rnd=random.Random(2))
for k in range(200):
    seq2.append(w2.verb_at(k * 2.5))
check("... a different order with another seed (it is random, not a fixed cycle)", seq2[:20] != seq[:20])
allowed = set(kt_ui.DOTS) | set("… ·0123456789") | set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ-s")
chars = set("".join(plain(kt_ui.Working("dino", t0=0.0, rnd=random.Random(s)).text(s * 0.37)) for s in range(200)))
check("text only, no emoji: letters, digits, the spinner, … and ·", chars <= allowed and all(v.replace(" ", "").replace("-", "").isalpha() and v.isascii() for v in kt_ui.WORK_VERBS),
      str(sorted(chars - allowed)))
w = kt_ui.Working("dino", t0=0.0, rnd=random.Random(3))
fr = [plain(w.text(k / 20))[0] for k in range(40)]
check("the spinner moves 10 times a second (the same frame within 0.1 s, the next one after)", all(fr[2 * k] == fr[2 * k + 1] for k in range(20)) and all(fr[2 * k] != fr[2 * k + 2] for k in range(19)),
      "".join(fr))


def bright(styled):
    """the index (in the verb) of the brightest character of the line"""
    parts = re.findall(r"\x1b\[38;2;(\d+);(\d+);(\d+)m(.)", styled)
    lum = [int(r) + int(g) + int(b) for r, g, b, _ in parts]
    return lum.index(max(lum)), max(lum), min(lum)


w = kt_ui.Working("dino", t0=0.0, rnd=random.Random(4))
w.verb_at(0.0)
word = w.verb + "…"
pos = [bright(w.shimmer(word, k * 0.1)) for k in range(int((len(word) + 8) / 1.4))]
moves = [b[0] for b in pos if b[1] > b[2]]
dim, title = kt_ui.THEMES["rex"]["dim"], kt_ui.THEMES["rex"]["title"]
check("the light slides over the verb from left to right, 14 cells a second, then pauses", moves == sorted(moves) and len(set(moves)) >= 3 and any(b[1] == b[2] for b in pos),
      str([b[0] for b in pos]))
check("... between the quiet colour and white (the theme's own)", all(re.findall(r"\x1b\[38;2;(\d+);(\d+);(\d+)m", w.shimmer(word, 0.5))) and
      max(sum(map(int, c)) for c in re.findall(r"\x1b\[38;2;(\d+);(\d+);(\d+)m", w.shimmer(word, 0.5))) <= sum(title)
      and min(sum(map(int, c)) for c in re.findall(r"\x1b\[38;2;(\d+);(\d+);(\d+)m", w.shimmer(word, 0.5))) >= sum(dim))
p = kt_ui.Working("plain", t0=0.0)
check("spinner = plain: the spinner and 'generating…', the seconds, the tokens", re.match(r"^[" + re.escape(kt_ui.DOTS) + r"] generating… 3s$", plain(p.text(3.2))), plain(p.text(3.2)))
o = kt_ui.Working("off", t0=0.0)
check("spinner = off: a still 'generating…', the same at every moment", plain(o.text(0.0)) == plain(o.text(7.7)) == "generating…")
kt_ui.state["anim"] = "off"
check("without animation (--no-anim, no terminal) every kind is the still line", kt_ui.Working("dino").kind == "off" and plain(kt_ui.Working("dino").text(5)) == "generating…")
kt_ui.state["anim"] = "on"
kt_ui.state["glyphs"] = "ascii"
a = plain(kt_ui.Working("dino", t0=0.0, rnd=random.Random(5)).text(1.0))
check("ascii glyphs: |/-\\ and ...", a[0] in "|/-\\" and "..." in a and "…" not in a, a)
kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
check("the kind comes from the config (ui.spinner), dino by default, a wrong name is dino", kt_ui.state["spinner"] == "dino"
      and kt_ui.init({"mode": "full", "spinner": "plain"}, {"KT_COLOR": "on"})["spinner"] == "plain" and kt_ui.init({"spinner": "nope"}, {})["spinner"] == "dino")
kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})

# the thinking that is folded away: its last words stand at the end of the line while there is room for them
n = kt_ui.Working("dino", t0=0.0, rnd=random.Random(6))
n.label = "Thinking"
base = plain(n.text(1.0))
n.set_note("first I look at the question\nthen the second part of it", 100)
t = plain(n.text(1.0))
check("a note: its words stand after the line, ' · ' between, the line break is a space", t.startswith(base + " · ") and t.endswith("first I look at the question then the second part of it"), t)
n.set_note("a" * 300, 60)
t = plain(n.text(1.0))
check("a long note is cut at its start with an ellipsis, and the line fits the window", t.endswith("a" * 10) and "· …" in t and len(t) <= 60 - 3, f"{len(t)}: {t}")
n.set_note("some words", 20)
check("no room (a narrow window): no note", plain(n.text(1.0)) == base)
n.set_note("some words", 100)
v = n.ver
n.set_note("some words", 100)
check("the same note again is no change (a still line is drawn again only for a change)", n.ver == v)
n.set_note(None, None)
check("None takes the note away", plain(n.text(1.0)) == base and n.ver == v + 1)

# ------------------------------------------------------------------------------------------------------------------------ 2. in the chat: simple layout
fake = FakeLlama()
TM = {"prompt_n": 512, "prompt_per_second": 50.0, "predicted_n": 12, "predicted_per_second": 9.9}
calls = []
_text = kt_ui.Working.text


def spy(self, now):
    calls.append((time.perf_counter(), threading.current_thread().name))
    return _text(self, now)


kt_ui.Working.text = spy


class Rec:
    def __init__(self, vt):
        self.vt, self.raw = vt, []

    def write(self, s):
        self.raw.append((time.perf_counter(), s))
        self.vt.feed(s)


def run(smooth, script, mode="simple", anim="on", per_token=True, snaps=(), cols=80, rows=30):
    kt_ui.state["anim"] = anim
    fake.script(script, timings=TM, per_token=per_token)
    vt = VT(cols, rows)
    rec = Rec(vt)
    scr = kt_screen.Screen(write=rec.write, size_fn=lambda: (vt.cols, vt.rows), mode=mode)
    c = kt_chat.Chat(fake.port, Path("."), None, screen=scr, smooth=smooth)
    c.messages = [{"role": "user", "content": "hi"}]
    shots = {}
    timers = [threading.Timer(t, lambda t=t: shots.update({t: (list(vt.text()), vt.r)})) for t in snaps]
    for tm in timers:
        tm.start()
    calls.clear()
    t0 = time.perf_counter()
    res = c._answer()
    kt_ui.state["anim"] = "off"
    return vt, rec, shots, res, t0, list(calls)


SCRIPT = [("p", (128, 512), 0.3), ("p", (512, 512), 0.5), ("c", "Hello there,", 0.6), ("c", " the answer.", 0.1)]
vt, rec, shots, res, t0, cl = run(0, SCRIPT, snaps=(0.2, 0.6, 1.0))
s1 = shots[0.2][0][shots[0.2][1]]
s2 = shots[0.6][0][shots[0.6][1]]
s3 = shots[1.0][0][shots[1.0][1]]
mt = LINE.match(s1.strip())
check("simple layout: the working line stands where the answer will start: spinner, a dino verb, the seconds", mt is not None and not mt.group(4), repr(s1))
check("... the engine's own count while it reads the prompt: 128 tokens, then 512", "· 128 tokens" in s2 and "· 512 tokens" in s3, repr((s2, s3)))
first_c = next(t for t, s in rec.raw if "Hello" in s)
after = "".join(s for t, s in rec.raw if t >= first_c)
now_lines = [l for l in vt.text() if l.strip()]
check("with the first character of the answer the working line goes, the answer starts on its row, it never comes back",
      not any(v in plain(after) for v in kt_ui.WORK_VERBS) and now_lines == ["  Hello there, the answer."], str(now_lines))
check("the answer itself is untouched", res[0] == "Hello there, the answer.")
busy = [t for t, name in cl if name == "kt-working"]
check("smoothing off: the line has a drawing thread of its own (kt-working), every redraw after the first comes from it", busy and all(n == "kt-working" for _, n in cl[1:]),
      str(sorted({n for _, n in cl})))
per_s = max(sum(1 for t in busy if a <= t < a + 1.0) for a in busy)
check(f"... at most 10 redraws a second ({per_s} in the busiest second)", per_s <= 10, str(per_s))
body = fake.requests[-1]
check("the chat asks the server for the prompt progress and the per-token timings (the real counts)", body.get("return_progress") is True and body.get("timings_per_token") is True)

vt, rec, shots, res, t0, cl = run(1, SCRIPT, snaps=(0.6,))
check("smoothing on: the line is drawn by the pacer's thread (kt-smooth), no other thread is started", cl and all(n == "kt-smooth" for _, n in cl[1:])
      and "kt-working" not in {n for _, n in cl}, str(sorted({n for _, n in cl})))
per_s = max(sum(1 for t, _ in cl[1:] if a <= t < a + 1.0) for a, _ in cl[1:])
check(f"... still at most 10 redraws a second ({per_s}), though the thread runs at 60", per_s <= 10, str(per_s))
check("... and the answer is the same", [l for l in vt.text() if l.strip()] == ["  Hello there, the answer."])

# the engine's count while the reasoning is hidden: prompt tokens read + tokens made
HID = [("p", (300, 300), 0.2)] + [("r", "hmm ", 0.05)] * 20 + [("c", "Done.", 0.05)]
fake.script(HID, timings=TM, per_token=True)
kt_ui.state["anim"] = "on"
vtx = VT(80, 20)
cx = kt_chat.Chat(fake.port, Path("."), None, screen=kt_screen.Screen(write=vtx.feed, size_fn=lambda: (vtx.cols, vtx.rows), mode="simple"), smooth=0, hide_thinking=True)
cx.messages = [{"role": "user", "content": "hi"}]
seen = []
threading.Timer(0.85, lambda: seen.append(vtx.text()[vtx.r])).start()
cx._answer()
kt_ui.state["anim"] = "off"
n = re.search(r"· (\d+) tokens", seen[0] if seen else "")
check("hidden reasoning: the line stays while the model thinks and counts on: prompt tokens read + tokens made (300 + n)", n and 300 < int(n.group(1)) <= 320,
      repr(seen[0] if seen else None))

# ------------------------------------------------------------------------------------------------------------------------ 3. the pinned layout: in the bar, 'Ctrl+C stops the answer' under it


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


kt_ui.state["anim"] = "on"
fake.script([("p", (64, 200), 0.4), ("p", (200, 200), 0.4)] + [("c", w_ + " ", 0.05) for w_ in "the reply comes in word by word until it is done".split()] + [("c", "end", 0.6)],
            timings=TM, per_token=True)
vt = VT(80, 24)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode="pinned")
snap = {}
keys = [(0.1, [Event("char", "g", False), Event("char", "o", False)]), (0.15, [Event("enter", "", False)]),
        (0.75, lambda: snap.update(wait=list(vt.text()))), (2.2, lambda: snap.update(gen=list(vt.text()), gen_attr=list(vt.attr[-2]))),
        (3.6, lambda: snap.update(done=list(vt.text()))), (3.7, [Event("ctrl", "c", False)])]
chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr, inp=lambda: FakeInput(keys), smooth=1)
th = threading.Thread(target=chat.run, daemon=True)
th.start()
th.join(30)
kt_ui.state["anim"] = "off"
row = snap["wait"][-2].strip()
mt = LINE.match(row)
check("pinned: while the model reads, the bar's input row is the working line (spinner, verb, seconds, the engine's 64 tokens)", mt is not None and mt.group(5) == "64", repr(row))
check("... and under it the keys that stop it: 'Esc or Ctrl+C stops the answer' (shorter on a narrow bar)", snap["wait"][-1].rstrip().endswith(("Ctrl+C stops the answer", "Ctrl+C stops")))
check("... nothing of it in the text above the bar", not any(v in l for l in snap["wait"][:-3] for v in kt_ui.WORK_VERBS))
mg = LINE.match(snap["gen"][-2].strip())
check("while the answer streams the bar keeps the working line, its count going on with the tokens the engine makes (past the 200 it read), the hint under it",
      mg is not None and mg.group(5) is not None and int(mg.group(5)) > 200 and snap["gen"][-1].rstrip().endswith(("Ctrl+C stops the answer", "Ctrl+C stops")) and any("the reply" in l for l in snap["gen"][:-3]),
      repr(snap["gen"][-2:]))
check("after the answer the bar is the input again", snap["done"][-1].rstrip().endswith("Ctrl+C quits") and snap["done"][-2].strip() == "❯")

# ------------------------------------------------------------------------------------------------------------------------ 4. no animation, a pipe
vt, rec, shots, res, t0, cl = run(0, SCRIPT, anim="off", snaps=(0.6,))
raw = "".join(s for _, s in rec.raw)
check("--no-anim: a still 'generating…' where the answer will start, drawn once, no drawing thread", plain(shots[0.6][0][shots[0.6][1]]).strip() == "generating…" and raw.count("generating") == 1
      and "kt-working" not in {n for _, n in cl}, repr(shots[0.6][0][shots[0.6][1]]))
check("... gone when the answer starts", [l for l in vt.text() if l.strip()] == ["  Hello there, the answer."])
vt, rec, shots, res, t0, cl = run(0, SCRIPT, mode="plain")
raw = "".join(s for _, s in rec.raw)
check("a pipe (plain): no working line at all, only the answer", "generating" not in raw and not any(v in raw for v in kt_ui.WORK_VERBS) and "Hello there, the answer." in raw, repr(raw[:60]))

# ------------------------------------------------------------------------------------------------------------------------ 5. what it costs
kt_ui.Working.text = _text


def cpu_of(kind, secs=3.0):
    """CPU time of the whole process while the chat waits `secs` for the first token (the output goes nowhere: a real terminal draws it, not Python)"""
    kt_ui.state["anim"] = "on"
    fake.script([("p", (10, 10), secs), ("c", "x", 0.0)], timings=TM)
    scr = kt_screen.Screen(write=lambda s: None, size_fn=lambda: (80, 24), mode="simple")
    c = kt_chat.Chat(fake.port, Path("."), None, screen=scr, smooth=0, spinner=kind)
    c.messages = [{"role": "user", "content": "hi"}]
    p0 = time.process_time()
    c._answer()
    kt_ui.state["anim"] = "off"
    return time.process_time() - p0


c_dino, c_off = cpu_of("dino"), cpu_of("off")
check(f"what the working line costs: {c_dino * 1000:.0f} ms of CPU in 3 s with the dino line, {c_off * 1000:.0f} ms with a still one (extra {max(0.0, c_dino - c_off) / 3 * 100:.1f}% of a core)",
      c_dino - c_off < 0.09, f"{c_dino:.3f} vs {c_off:.3f} s")
sys.exit(0 if ok else 1)
