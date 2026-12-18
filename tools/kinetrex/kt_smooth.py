"""kt_smooth - the answer as an even stream of characters (stdlib only), and a record of when the engine really delivered them.

The engine hands over a token (a few characters) every ~100 ms on a big model, sometimes in a burst, sometimes after a stall. Drawn as it comes that looks like stutter.
The Pacer is a jitter buffer between the reader of the stream and the screen: put() stores what arrives (it never blocks), a thread draws the characters 60 times a second,
append only, one flush per frame. The rate is the arrival rate of the last 2 s, corrected so that the backlog empties in `delay` seconds (rate = backlog / delay, kept between
0.3x and 2.5x of the arrival rate, with floors of 8 and 40 characters/s so a slow engine does not freeze the tail): faster after a burst, slower while the buffer refills
after a stall. When the reply is over the rest is drawn at 3x, and always within 0.25 s; when the user stops it, at once. Nothing is dropped, reordered or changed: only WHEN a character appears. The speed shown under an answer stays the engine's own.

Trace / gap_report (--trace-tokens FILE): the arrival time of every piece, and the histogram of the gaps between them. A steady engine has no gap over 1 s; if it has, the
smoothing only hides the stall, it does not remove it.
"""

import json
import os
import threading
import time
from collections import deque

LEVELS = {0: 0.0, 1: 0.6, 2: 1.5}  # --smooth: off, 0.6 s of jitter buffer, 1.5 s
FPS = 60
WINDOW = 2.0              # seconds over which the arrival rate is measured
MIN_X, MAX_X = 0.3, 2.5   # the display rate stays within these multiples of the arrival rate ...
MIN_CPS, MAX_CPS = 8.0, 40.0  # ... but never below 8 characters/s (a stall must not freeze the tail) and may always reach 40
DONE_X, DONE_SECS = 3.0, 0.25  # a finished reply: 3x the rate, and everything within 0.25 s
MAX_DT = 0.1              # a frame that was held up draws at most 0.1 s worth (no burst after a hiccup)


def low_priority():
    """the drawing thread yields to the engine (Windows: THREAD_PRIORITY_BELOW_NORMAL; measured: with every core busy a normal-priority 60 Hz thread wakes up 5-20 ms late, a
    below-normal one 0.3 ms)"""
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.GetCurrentThread.restype = ctypes.c_void_p
        k.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
        k.SetThreadPriority(k.GetCurrentThread(), -1)
    except Exception:
        pass


class Pacer:
    """show(kind, text) is called for what is to be drawn ("c" content, "r" reasoning), flush() after each frame; on_first() once before the first character;
    tick(now) once per frame of the thread (the working line of the chat lives on it: one low-priority thread draws everything)"""

    def __init__(self, show, flush, delay=0.6, clock=time.perf_counter, sleep=time.sleep, on_first=None, record=False, tick=None):
        self.show, self.flush, self.delay = show, flush, delay
        self.clock, self.sleep, self.on_first, self.tick = clock, sleep, on_first, tick
        self.lock = threading.Lock()
        self.q = deque()          # [kind, text] runs that wait
        self.n = 0                # characters that wait
        self.arr = deque()        # (time, characters) of the arrivals of the last WINDOW seconds
        self.arr_n = 0
        self.t_first = None       # time of the first arrival
        self.started = False
        self.done = False         # the reply is over: draw the rest quickly
        self.done_at = None       # the time of the first frame after that: the rest is drawn within DONE_SECS of it
        self.now_all = False      # draw the rest at once
        self.credit = 0.0         # a fraction of a character that carries over to the next frame
        self.last = None
        self.th = None
        self.error = None
        self.events = [] if record else None  # (time, characters, rate multiplier, backlog) per frame that drew something
        self.first_done = False

    # ------------------------------------------------------------------ the reader side
    def put(self, kind, text):
        if self.error:
            raise self.error
        if not text:
            return
        now = self.clock()
        with self.lock:
            if self.t_first is None:
                self.t_first = now
            if self.q and self.q[-1][0] == kind:
                self.q[-1][1] += text
            else:
                self.q.append([kind, text])
            self.n += len(text)
            self.arr.append((now, len(text)))
            self.arr_n += len(text)

    def drop(self, kind):
        """throw away what waits of one kind (the thinking that was hidden while it was being drawn: it is drawn again, whole, when it is shown); returns the characters dropped"""
        with self.lock:
            n = sum(len(t) for k, t in self.q if k == kind)
            self.q = deque(r for r in self.q if r[0] != kind)
            self.n -= n
            return n

    def start(self):
        self.th = threading.Thread(target=self._run, name="kt-smooth", daemon=True)
        self.th.start()

    def finish(self, fast=False):
        """the reply is over: wait until it is all drawn (at once when `fast`: the user stopped it); an error of the drawing thread is raised here"""
        with self.lock:
            self.done = True
            self.now_all = self.now_all or fast
        if self.th is not None:
            self.th.join()
        if self.error:
            raise self.error
        self._draw_all()  # a pacer without a thread (tests), or what the thread left

    def close(self):
        """make sure the thread is gone (used in a finally)"""
        with self.lock:
            self.done = self.now_all = True
        if self.th is not None and self.th.is_alive() and self.th is not threading.current_thread():
            self.th.join(2)

    # ------------------------------------------------------------------ the control law
    def rate(self, now):
        """characters per second to draw right now, and the multiple of the arrival rate that is"""
        cut = now - WINDOW
        while self.arr and self.arr[0][0] < cut:
            self.arr_n -= self.arr.popleft()[1]
        est = self.arr_n / max(0.25, min(WINDOW, now - self.t_first))
        if self.done:
            left = max(1.0 / FPS, DONE_SECS - (now - self.done_at)) if self.done_at is not None else DONE_SECS
            r = max(DONE_X * est, self.n / left)
        else:
            r = min(max(self.n / self.delay, max(MIN_X * est, MIN_CPS)), max(MAX_X * est, MAX_CPS))
        return r, (r / est if est else 0.0)

    def step(self, now):
        """one frame: the runs [(kind, text)] to draw at time `now` (the thread calls this 60 times a second; tests call it with a fake clock)"""
        with self.lock:
            dt = 0.0 if self.last is None else min(now - self.last, MAX_DT)
            self.last = now
            if self.done and self.done_at is None:
                self.done_at = now
            if not self.n:
                self.credit = 0.0
                return []
            if self.now_all:
                return self._take(self.n)
            if not self.started:
                if not (self.done or now - self.t_first >= self.delay):  # the buffer fills first
                    return []
                self.started = True
                dt = 0.0
            r, x = self.rate(now)
            self.credit += r * dt
            k = int(self.credit)
            self.credit -= k
            if k <= 0:
                return []
            runs = self._take(k)
            if self.events is not None:
                self.events.append((now, sum(len(t) for _, t in runs), x, self.n))
            return runs

    def _take(self, k):
        runs = []
        while k > 0 and self.q:
            kind, text = self.q[0]
            if len(text) <= k:
                self.q.popleft()
                runs.append((kind, text))
                k -= len(text)
                self.n -= len(text)
            else:
                runs.append((kind, text[:k]))
                self.q[0][1] = text[k:]
                self.n -= k
                k = 0
        return runs

    def _draw(self, runs):
        for kind, text in runs:
            if not self.first_done:
                self.first_done = True
                if self.on_first:
                    self.on_first()
            self.show(kind, text)
        if runs:
            self.flush()

    def _draw_all(self):
        with self.lock:
            runs = self._take(self.n)
        self._draw(runs)

    # ------------------------------------------------------------------ the thread
    def _run(self):
        low_priority()
        step = 1.0 / FPS
        nxt = self.clock()
        try:
            while True:
                now = self.clock()
                self._draw(self.step(now))
                if self.tick:
                    self.tick(now)
                with self.lock:
                    if self.done and not self.n:
                        return
                nxt += step
                d = nxt - self.clock()
                if d > 0:
                    self.sleep(d)
                else:
                    nxt = self.clock()  # behind: do not try to catch the frames up
        except BaseException as e:  # noqa: BLE001  (re-raised by put() / finish() in the thread of the reader)
            self.error = e


# ----------------------------------------------------------------------------------------------- when did the engine deliver

class Trace:
    """the arrival time of every piece of one answer, seconds since the first piece (kind "c" content / "r" reasoning, characters)"""

    def __init__(self, clock=time.perf_counter):
        self.clock, self.t0, self.rows = clock, None, []

    def add(self, kind, n):
        t = self.clock()
        if self.t0 is None:
            self.t0 = t
        self.rows.append((t - self.t0, kind, n))

    def gaps(self):
        return [b[0] - a[0] for a, b in zip(self.rows, self.rows[1:])]

    def report(self):
        return gap_report(self.gaps())

    def save(self, path, **meta):
        """append the answer to a JSON-lines file: a header, one line per piece, the report"""
        rep = self.report()
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"answer": meta, "pieces": len(self.rows)}) + "\n")
            for t, k, n in self.rows:
                f.write(json.dumps({"t": round(t, 4), "k": k, "n": n}) + "\n")
            f.write(json.dumps({"report": rep}) + "\n")


BUCKETS = ((0.05, "<50 ms"), (0.1, "50-100"), (0.2, "100-200"), (0.5, "200-500"), (1.0, "0.5-1 s"), (2.0, "1-2 s"), (float("inf"), ">2 s"))


def gap_report(gaps):
    """the gaps between pieces (seconds) -> percentiles, a histogram and a verdict: steady, or bursty when the engine stalled for more than a second"""
    if not gaps:
        return {"n": 0, "verdict": "no gaps"}
    s = sorted(gaps)

    def pct(p):
        return s[min(len(s) - 1, int(p * len(s)))]
    hist, lo = {}, 0.0
    for hi, label in BUCKETS:
        hist[label] = sum(1 for g in s if lo <= g < hi)
        lo = hi
    over1 = sum(1 for g in s if g > 1.0)
    steady = over1 == 0 and pct(0.99) <= max(0.35, 4 * pct(0.5))
    return {"n": len(s), "p50": pct(0.5), "p90": pct(0.9), "p99": pct(0.99), "max": s[-1], "over_1s": over1, "hist": hist, "verdict": "steady" if steady else "bursty"}


def _ms(s):
    return f"{s * 1000:.0f} ms" if s < 1 else f"{s:.1f} s"


def describe(rep):
    """one line for under the answer"""
    if not rep.get("n"):
        return "token gaps: too few pieces to say"
    tail = "steady" if rep["verdict"] == "steady" else (f"{rep['over_1s']} gaps over 1 s: the engine stalled, the smoothing only hides it" if rep["over_1s"]
                                                       else "bursty: a few pieces came late")
    return f"token gaps: {rep['n'] + 1} pieces, median {_ms(rep['p50'])}, p90 {_ms(rep['p90'])}, p99 {_ms(rep['p99'])}, max {_ms(rep['max'])}: {tail}"
