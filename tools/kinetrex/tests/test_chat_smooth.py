"""Step 4 of the chat UI: the answer drawn at an even pace (kt_smooth.Pacer) and the token trace. The control law is tested with a fake clock (steady, bursty and stalling
engines, short replies, the tail, random traces); the thread, the chat and --trace-tokens against the fake server. No model, no GPU.
usage: python test_chat_smooth.py"""
import json
import os
import random
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kt_chat  # noqa: E402
import kt_screen  # noqa: E402
import kt_smooth  # noqa: E402
import kt_ui  # noqa: E402
from fake_llama import FakeLlama  # noqa: E402
from vt_emu import VT  # noqa: E402

kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
ok = True


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))


# ------------------------------------------------------------------------------------------------------------------------ the simulator: a fake clock, 60 frames a second
def simulate(arrivals, delay=0.6, fps=60, abort_at=None):
    """arrivals [(t, kind, text)] -> (drawn [(frame time, kind, text)], pacer). The reply is over at the frame after the last arrival."""
    now = [0.0]
    drawn = []
    p = kt_smooth.Pacer(lambda k, s: None, lambda: None, delay, clock=lambda: now[0], record=True)
    i, k = 0, 0
    t_last = arrivals[-1][0] if arrivals else 0.0
    while True:
        ft = k / fps
        while i < len(arrivals) and arrivals[i][0] <= ft:
            now[0] = arrivals[i][0]
            p.put(arrivals[i][1], arrivals[i][2])
            i += 1
        now[0] = ft
        if i >= len(arrivals) and ft >= t_last:
            p.done = True
        if abort_at is not None and ft >= abort_at:
            p.now_all = True
        for kind, text in p.step(ft):
            drawn.append((ft, kind, text))
        if p.done and not p.n:
            return drawn, p
        k += 1
        assert ft < t_last + 120, "the pacer never finished"


def tokens(secs, cps=40.0, size=4, start=0.0, kind="c", gap_fn=None, rnd=None):
    """pieces of `size` characters at `cps` characters per second (a letter sequence, so order can be checked)"""
    out, t, n = [], start, 0
    while t < start + secs:
        out.append((t, kind, "".join(chr(97 + (n + j) % 26) for j in range(size))))
        n += size
        t += gap_fn() if gap_fn else size / cps
    return out


def per_frame(drawn, fps=60):
    c = {}
    for ft, _, s in drawn:
        c[round(ft * fps)] = c.get(round(ft * fps), 0) + len(s)
    return c


def check_order(arrivals, drawn, label):
    a = [(k, ch) for _, k, s in arrivals for ch in s]
    d = [(k, ch) for _, k, s in drawn for ch in s]
    check(f"{label}: every character is drawn, in order, with its kind", a == d, f"{len(a)} in, {len(d)} out")
    arr_t = [t for t, _, s in arrivals for _ in s]
    dis_t = [t for t, _, s in drawn for _ in s]
    check(f"{label}: nothing is drawn before it arrived", all(d + 1e-9 >= a for a, d in zip(arr_t, dis_t)))
    return [d - a for a, d in zip(arr_t, dis_t)]


# 1. a steady engine: ~10 tokens/s
arr = tokens(10.0, cps=40, size=4)
drawn, p = simulate(arr)
lat = check_order(arr, drawn, "steady 40 chars/s")
steady = [l for (t, _, _), l in zip([(t, 0, 0) for t, _, s in arr for _ in s], lat)]
frames = per_frame(drawn)
check("steady: the first character comes after the jitter buffer filled (about 0.6 s)", 0.55 <= drawn[0][0] <= 0.75, f"{drawn[0][0]:.2f} s")
mid = [l for (t, _, s), l in zip([(t, 0, c) for t, _, s in arr for c in s], lat) if 2.0 < t < 8.0]
check("steady: in the middle of the reply the text is drawn about 0.6 s after it arrived (not more, not less)", 0.4 <= sum(mid) / len(mid) <= 0.8 and max(mid) < 1.0, f"mean {sum(mid) / len(mid):.2f} s, max {max(mid):.2f}")
check("steady: at most 2 characters a frame (40 chars/s is 0.67 a frame)", max(frames.values()) <= 2, f"max {max(frames.values())}")
t_last = arr[-1][0]
check("steady: the last character is drawn within 0.35 s of the end of the reply", drawn[-1][0] - t_last < 0.35, f"{drawn[-1][0] - t_last:.2f} s")

# 2. a bursty engine: 10 tokens at once every second (the same 40 chars/s on average)
arr = []
for s in range(10):
    arr += [(float(s), "c", "".join(chr(97 + (s * 40 + 4 * j + q) % 26) for q in range(4))) for j in range(10)]
drawn, p = simulate(arr)
check_order(arr, drawn, "bursty")
raw = max(sum(len(x[2]) for x in arr if x[0] == float(s)) for s in range(10))
frames = per_frame(drawn)
core = {f: n for f, n in frames.items() if 120 < f < 480}
check(f"bursty: {raw} characters arrive in one instant, at most {max(core.values())} are drawn in any frame", max(core.values()) <= 4, f"max {max(core.values())}")
gaps = sorted(core)
longest = max(b - a for a, b in zip(gaps, gaps[1:]))
check("bursty: between two frames that draw something there are never more than 3 empty frames (50 ms)", longest <= 4, f"{longest} frames")
win = max(sum(n for f, n in frames.items() if a <= f < a + 15) for a in range(60, 480))
check("bursty: in any quarter of a second at most 2.5x the average arrival rate is drawn (40 chars/s -> 25 characters)", win <= 2.5 * 40 * 0.25 + 3, f"{win} characters")

# 3. a stall: 4 s steady, 3 s nothing, 3 s steady again
arr = tokens(4.0, start=0.0) + tokens(3.0, start=7.0)
drawn, p = simulate(arr)
check_order(arr, drawn, "stall")
in_stall = [ft for ft, _, _ in drawn if 4.0 + 1.5 < ft < 7.0]
check("stall: the buffer carries the screen through the first second of the stall, then it waits (nothing drawn while nothing arrives)", not in_stall, f"{len(in_stall)} frames drew something late in the stall")
before = [ft for ft, _, _ in drawn if 4.0 < ft < 4.4]
check("stall: ...and the first 0.4 s of the stall is still drawn (the engine's gap is hidden)", len(before) > 5, f"{len(before)} frames")
after = [(ft, s) for ft, _, s in drawn if ft >= 7.0]
frames = per_frame(drawn)
check("stall: after the engine resumes the screen resumes at once and without a burst", after[0][0] < 7.0 + 0.25 and max(n for f, n in frames.items() if f > 420) <= 4, f"first char {after[0][0]:.2f} s")

# 4. a short reply: it must not wait for the jitter buffer
arr = [(0.0, "c", "Hel"), (0.07, "c", "lo "), (0.15, "c", "world")]
drawn, p = simulate(arr)
check_order(arr, drawn, "short reply")
check("short reply: it is all drawn within 0.35 s of its end (the buffer is not waited for)", drawn[-1][0] < 0.15 + 0.35, f"{drawn[-1][0]:.2f} s")

# 5. two kinds in order: reasoning then the answer
arr = tokens(2.0, kind="r") + [(t + 2.0, "c", s) for t, _, s in tokens(2.0)]
drawn, p = simulate(arr)
check_order(arr, drawn, "reasoning then answer")

# 6. the user stops the answer: everything that arrived is drawn at once
arr = tokens(6.0)
drawn, p = simulate(arr, abort_at=3.0)
ft_abort = round(3.0 * 60) / 60
shown_by_3 = sum(len(s) for ft, _, s in drawn if ft <= ft_abort)
arrived_by_3 = sum(len(s) for t, _, s in arr if t <= ft_abort)
check("abort: at the moment of the stop all the received text is drawn at once", shown_by_3 == arrived_by_3, f"{shown_by_3} of {arrived_by_3}")

# 7. a slower and a much faster engine
for cps, label in ((8, "2 tokens/s"), (300, "70 tokens/s")):
    arr = tokens(6.0, cps=cps, size=4)
    drawn, p = simulate(arr)
    lat = check_order(arr, drawn, label)
    fr = per_frame([d for d in drawn if d[0] <= arr[-1][0]])
    check(f"{label}: drawn within 1.5 s of arriving, a frame of the reply draws at most {int(cps * 2.5 / 60) + 2} characters", max(lat) < 1.5 and max(fr.values()) <= cps * 2.5 / 60 + 2, f"max {max(lat):.2f} s, {max(fr.values())}/frame")

# 8. random traces: nothing lost, reordered or drawn early; the end comes quickly
bad, late = [], []
for seed in range(150):
    rnd = random.Random(seed)
    t, arr, n = 0.0, [], 0
    for _ in range(rnd.randint(1, 120)):
        t += rnd.expovariate(10) + (rnd.uniform(0.5, 3.0) if rnd.random() < 0.05 else 0.0) + (0.0 if rnd.random() > 0.3 else -0.0)
        size = rnd.randint(1, 8)
        arr.append((t, rnd.choice("ccr"), "".join(chr(97 + (n + j) % 26) for j in range(size))))
        n += size
    drawn, p = simulate(arr, delay=rnd.choice([0.6, 1.5]))
    a = [(k, ch) for _, k, s in arr for ch in s]
    d = [(k, ch) for _, k, s in drawn for ch in s]
    at = [x for x, _, s in arr for _ in s]
    dt = [x for x, _, s in drawn for _ in s]
    if a != d or any(y + 1e-9 < x for x, y in zip(at, dt)):
        bad.append(seed)
    if drawn[-1][0] - arr[-1][0] > 0.4:
        late.append((seed, round(drawn[-1][0] - arr[-1][0], 2)))
check("150 random engines (stalls, bursts, two kinds, both buffer sizes): every character, in order, never early", not bad, str(bad[:5]))
check("...and the end of the reply is drawn within 0.4 s of its last piece", not late, str(late[:5]))

# ------------------------------------------------------------------------------------------------------------------------ the thread, real time
got = []
p = kt_smooth.Pacer(lambda k, s: got.append((time.perf_counter(), k, s)), lambda: None, 0.6)
p.start()
t0 = time.perf_counter()
for b in range(6):  # a burst of 40 characters every 250 ms
    p.put("c", chr(97 + b) * 40)
    time.sleep(0.25)
t_end = time.perf_counter() - t0
p.finish()
dt = time.perf_counter() - t0
check("thread: six bursts of 40 characters are all drawn, in order, and the end comes within 0.4 s of the last burst", "".join(s for _, _, s in got) == "".join(chr(97 + b) * 40 for b in range(6)) and dt - t_end < 0.4,
      f"{dt - t_end:.2f} s after the last burst")
check("thread: the bursts were spread over many frames (60 Hz), none was drawn in one go", len(got) >= 40 and max(len(s) for _, _, s in got) <= 16, f"{len(got)} frames, max {max(len(s) for _, _, s in got)} chars in a frame")
got = []
p = kt_smooth.Pacer(lambda k, s: got.append((k, s)), lambda: None, 1.5)
p.start()
p.put("r", "think ")
p.put("c", "answer")
t0 = time.perf_counter()
p.finish(fast=True)
check("thread: finish(fast=True) draws everything now", got and "".join(s for _, s in got) == "think answer" and time.perf_counter() - t0 < 0.2, f"{time.perf_counter() - t0:.3f} s")
firsts = []
p = kt_smooth.Pacer(lambda k, s: None, lambda: None, 0.6, on_first=lambda: firsts.append(1))
p.start()
p.put("c", "abc")
p.finish()
check("thread: on_first is called once, before the first character", firsts == [1])
got = []
p = kt_smooth.Pacer(lambda k, s: got.append((k, s)), lambda: None, 0.6)  # (no thread: finish() draws what waits)
p.put("r", "think ")
p.put("c", "answer ")
p.put("r", "more")
dropped = p.drop("r")
p.finish()
check("drop(kind) throws away what waits of that kind and says how much; the rest is drawn in order", dropped == 10 and got == [("c", "answer ")] and p.n == 0, f"{dropped} {got}")


def boom(k, s):
    raise RuntimeError("the screen broke")


p = kt_smooth.Pacer(boom, lambda: None, 0.6)
p.start()
p.put("c", "abc")
try:
    p.finish()
    check("thread: an error while drawing is raised in the reader's thread", False)
except RuntimeError as e:
    check("thread: an error while drawing is raised in the reader's thread", "screen broke" in str(e))
kt_smooth.low_priority()
check("the thread priority call does not fail", True)

# ------------------------------------------------------------------------------------------------------------------------ the gap report
rep = kt_smooth.gap_report([0.1] * 98 + [0.12])
check("gap report: a steady engine is steady", rep["verdict"] == "steady" and rep["over_1s"] == 0 and abs(rep["p50"] - 0.1) < 1e-9, str(rep["verdict"]))
rep = kt_smooth.gap_report([0.1] * 50 + [1.4] + [0.1] * 20)
check("gap report: a gap over 1 s makes it bursty and is counted", rep["verdict"] == "bursty" and rep["over_1s"] == 1 and rep["hist"]["1-2 s"] == 1 and abs(rep["max"] - 1.4) < 1e-9)
check("gap report: the histogram holds every gap", sum(rep["hist"].values()) == rep["n"] == 71)
check("gap report: the line says the engine stalled", "1 gaps over 1 s" in kt_smooth.describe(rep) and "only hides" in kt_smooth.describe(rep), kt_smooth.describe(rep))
check("gap report: no pieces, no claim", "too few" in kt_smooth.describe(kt_smooth.gap_report([])))

# ------------------------------------------------------------------------------------------------------------------------ in the chat, against the fake server
fake = FakeLlama()
TM = {"prompt_n": 5, "prompt_per_second": 9.0, "predicted_n": 60, "predicted_per_second": 9.7}
ANSWER = "## Smooth\n\nSome **bold** words, `code`, and a list:\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```python\nprint('hi')\n```\n\nDone."
PIECES = [("c", ANSWER[i:i + 3], 0.012) for i in range(0, len(ANSWER), 3)]


def chat_on(smooth, cols=80, rows=60, trace=None, mode="simple"):
    vt = VT(cols, rows)
    scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode=mode)
    return kt_chat.Chat(fake.port, Path("."), None, screen=scr, smooth=smooth, trace=trace, show_thinking=True), vt


def grid(vt):
    return vt.text(strip=False), [list(r) for r in vt.attr]


fake.script(PIECES, timings=TM)
c0, vt0 = chat_on(0)
check("smooth=None on a screen without animation is off, smooth=1 is 0.6 s, 2 is 1.5 s, a pipe is always off", c0.smooth == 0 and chat_on(1)[0].smooth_delay == 0.6 and chat_on(2)[0].smooth_delay == 1.5
      and chat_on(2, mode="plain")[0].smooth == 0)
c0.messages = [{"role": "user", "content": "hi"}]
t0 = time.time()
text0, tm0, _ = c0._answer()
wall0 = time.time() - t0
c1, vt1 = chat_on(1)
c1.messages = [{"role": "user", "content": "hi"}]
t0 = time.time()
text1, tm1, _ = c1._answer()
wall1 = time.time() - t0
check("the same text and styles are on the screen with and without smoothing", text0 == text1 == ANSWER and grid(vt0) == grid(vt1))
check(f"smoothing costs a fraction of a second at the start and the end ({wall0:.2f} s -> {wall1:.2f} s)", 0.2 < wall1 - wall0 < 1.5, f"+{wall1 - wall0:.2f} s")
check("the engine's timings are untouched", tm1 == TM)
c1.t_end = None
c2, vt2 = chat_on(1)
c2.messages = [{"role": "user", "content": "hi"}]
t0 = time.time()
c2._generate("hi again")
wall2 = time.time() - t0
speed = next(l for l in vt2.text() if "t/s" in l)
secs = float(speed.split("tokens · ")[1].split(" s")[0])
check("the time under the answer is the engine's (when the last piece arrived), not when the smoothing ended", abs(secs - (c2.t_end - (c2.t_end - secs))) < 1e-6 and secs <= wall2 - 0.1 and "9.7 t/s · 60 tokens" in speed, f"{secs:.2f} s of {wall2:.2f} s: {speed.strip()}")

# the user stops the answer: what has arrived is on the screen at once
fake.script([("c", "word ", 0.04)] * 60, timings=TM)
c3, vt3 = chat_on(2)
c3.messages = [{"role": "user", "content": "hi"}]
threading.Timer(0.9, c3._abort).start()
t0 = time.time()
text3, tm3, stopped3 = c3._answer()
dt = time.time() - t0
shown = " ".join(l.strip() for l in vt3.text() if l.strip())
check("stopped: the answer ends at once (not after the buffer), flagged as stopped", stopped3 and dt < 1.6, f"{dt:.2f} s")
check("stopped: everything that was received is on the screen", shown.replace(" ", "") == text3.replace(" ", "") and len(text3) > 20, f"{len(text3)} characters")

# the speed of a model that thinks: reasoning pieces are paced too, the answer follows
fake.script([("r", "hmm ", 0.02)] * 15 + [("c", "ok ", 0.02)] * 10, timings=TM)
c4, vt4 = chat_on(1)
c4.messages = [{"role": "user", "content": "hi"}]
c4._answer()
t4 = [l.strip() for l in vt4.text() if l.strip()]
check("reasoning (under its label) and answer are both drawn, in order", t4 and t4[0] == "thinking" and t4[1].startswith("hmm hmm") and "ok ok" in t4[-1], str(t4[:3]))

# --trace-tokens: a file with when every piece arrived, a report under the answer
with tempfile.TemporaryDirectory() as td:
    tf = Path(td) / "trace.jsonl"
    fake.script([("c", "a", 0.0), ("c", "b", 0.05), ("c", "c", 0.05), ("c", "d", 1.3), ("c", "e", 0.05), ("c", "f", 0.05)], timings=TM)
    c5, vt5 = chat_on(1, trace=str(tf))
    c5._generate("trace me")
    c5._generate("and again")
    lines = [json.loads(l) for l in tf.read_text(encoding="utf-8").splitlines()]
    pieces = [l for l in lines if "t" in l]
    reports = [l["report"] for l in lines if "report" in l]
    check("trace file: two answers, each with a header, six pieces and a report", len(reports) == 2 and len(pieces) == 12 and sum(1 for l in lines if "answer" in l) == 2, f"{len(lines)} lines")
    check("trace file: the gap of 1.3 s is in the report as a stall", reports[0]["over_1s"] == 1 and reports[0]["verdict"] == "bursty" and 1.25 < reports[0]["max"] < 1.6, str(reports[0]["max"]))
    check("trace file: the piece times are the arrival times (seconds from the first piece)", pieces[0]["t"] == 0.0 and 1.3 < pieces[3]["t"] < 1.7 and all(b["t"] >= a["t"] for a, b in zip(pieces[:6], pieces[1:6])))
    screen = "\n".join(vt5.text())
    check("trace report: under the speed line, saying the engine stalled", "token gaps: 6 pieces" in screen and "engine stalled" in screen)

# the pinned layout with smoothing: the bar stays, the answer arrives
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


fake.script(PIECES, timings=TM)
snap = {}
vt = VT(80, 30)
scr = kt_screen.Screen(write=vt.feed, size_fn=lambda: (vt.cols, vt.rows), mode="pinned")
keys = [(0.1, [Event("char", "g", False), Event("char", "o", False)]), (0.15, [Event("enter", "", False)]), (1.0, lambda: snap.update(mid=list(vt.text()))),
        (2.6, lambda: snap.update(rows=list(vt.text()), back=list(vt.scrollback))), (2.7, [Event("ctrl", "c", False)])]
chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr, inp=lambda: FakeInput(keys), smooth=1)
th = threading.Thread(target=chat.run, daemon=True)
th.start()
th.join(30)
rows = snap["rows"]
check("pinned + smoothing: the bar is intact while the answer is drawn and at the end", snap["mid"][-3].strip().startswith("──") and rows[-3].strip().startswith("──") and rows[-1].rstrip().endswith("Ctrl+C quits"))
check("pinned + smoothing: the answer, its table and its speed line are all there", any("Done." in l for l in rows + snap["back"]) and any(l.startswith("  ┌") for l in rows + snap["back"]) and any("9.7 t/s" in l for l in rows))
check("pinned + smoothing: the quiet 'reading' line is gone", not any("reading" in l and " s" in l for l in rows))

# styled text is paced like plain text: bold words and `code` come at the same even rate as the words around them (no burst when a span opens or closes)
STY = ("Some **bold words in here** and `inline code spans` between plain words, " * 8).strip()
fake.script([("c", STY[i:i + 24], 0.08) for i in range(0, len(STY), 24)], timings=TM)


def styled(attr):
    nums = [int(x) for x in attr.split(";") if x.isdigit()]
    i = 0
    while i < len(nums):
        if nums[i] == 38 and i + 4 < len(nums) and nums[i + 1] == 2:
            if tuple(nums[i + 2:i + 5]) == (255, 196, 77):  # the colour of inline code
                return True
            i += 5
            continue
        if nums[i] == 1:
            return True
        i += 1
    return False


class StyleRec:
    def __init__(self, vt):
        self.vt, self.prev, self.steps, self.on = vt, vt.text(strip=False), [], False

    def write(self, s):
        self.vt.feed(s)
        cur = self.vt.text(strip=False)
        n_st = n_pl = 0
        for r in range(len(cur)):
            if cur[r] != self.prev[r]:
                for c in range(len(cur[r])):
                    if cur[r][c] != " " and self.prev[r][c] == " ":
                        if styled(self.vt.attr[r][c]):
                            n_st += 1
                        else:
                            n_pl += 1
        self.prev = cur
        self.on = self.on or "Some" in "".join(cur)
        if self.on and (n_st or n_pl):
            self.steps.append((n_st, n_pl))


vt6 = VT(100, 40)
rec6 = StyleRec(vt6)
c6 = kt_chat.Chat(fake.port, Path("."), None, screen=kt_screen.Screen(write=rec6.write, size_fn=lambda: (vt6.cols, vt6.rows), mode="simple"), smooth=1)
c6.messages = [{"role": "user", "content": "hi"}]
c6._answer()
st6 = sorted(a for a, _ in rec6.steps if a)
pl6 = sorted(b for _, b in rec6.steps if b)
m_st, m_pl = st6[len(st6) // 2], pl6[len(pl6) // 2]
check(f"smoothing paces styled text like plain text: half the steps show at most {m_st} new bold/code characters, {m_pl} plain ones (the most: {st6[-1]} vs {pl6[-1]})",
      len(st6) > 20 and m_st <= m_pl + 1 and st6[-1] <= pl6[-1] + 2, f"{len(st6)} steps with styled text, {len(pl6)} with plain")
screen6 = " ".join(vt6.text())
pos6 = next((r, row.find("bold words")) for r, row in enumerate(vt6.text(strip=False)) if "bold words" in row)
check("... and all of it arrives, styled where it should be", "bold words in here" in screen6 and "**" not in screen6 and "`" not in screen6 and styled(vt6.attr[pos6[0]][pos6[1]]))
sys.exit(0 if ok else 1)
