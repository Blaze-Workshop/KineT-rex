"""The dino: a T-rex standing upright, filled, in the mixed colours of the first dino (green body, dark spikes / mouth / arm, light belly, white eye with a pupil, white teeth), with
its animations (legs, tail wag, blink, hop). Big (14 x 14 pixels = 7 text rows, the home screen) and small (10 x 10 pixels = 5 text rows, every banner, also the chat). The user did
not like a stripe version with black gaps inside, so a test makes sure nothing is empty inside the body. No console needed.
usage: python test_dino.py"""
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kt_ui  # noqa: E402
from vt_emu import VT  # noqa: E402

kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
ok = True
POSES = [(s, l, b, t) for s in ("big", "mini") for l in ("stand", "a", "b") for b in (False, True) for t in (None, "up", "down")]


def check(name, cond, extra=""):
    global ok
    ok &= bool(cond)
    print(("PASS " if cond else "FAIL ") + name + (f"  [{extra}]" if extra else ""))


def diff(a, b):
    return [(y, x) for y, (ra, rb) in enumerate(zip(a, b)) for x, (ca, cb) in enumerate(zip(ra, rb)) if ca != cb]


def holes(rows):
    """empty pixels that are shut in by the sprite (not connected to the outside): what 'empty inside' looks like"""
    h, w = len(rows), len(rows[0])
    seen, todo = set(), [(y, x) for y in range(h) for x in range(w) if (y in (0, h - 1) or x in (0, w - 1)) and rows[y][x] == "."]
    while todo:
        y, x = todo.pop()
        if (y, x) in seen or not (0 <= y < h and 0 <= x < w) or rows[y][x] != ".":
            continue
        seen.add((y, x))
        todo += [(y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)]
    return [(y, x) for y in range(h) for x in range(w) if rows[y][x] == "." and (y, x) not in seen]


# 1. the sprites
check("big is 14 x 14 pixels = 7 text rows, small is 10 x 10 = 5 text rows", (kt_ui.DINO_W, kt_ui.DINO_H, kt_ui.MINI_W, kt_ui.MINI_H) == (14, 7, 10, 5)
      and len(kt_ui.sprite_rows("big")) == 14 and len(kt_ui.sprite_rows("mini")) == 10 and len(kt_ui.dino("big")) == 7 and len(kt_ui.dino("mini")) == 5)
check("all 36 frames have the size of the rest pose (nothing is wider or taller, nothing jumps)", all(len(kt_ui.sprite_rows(*p)) == (14 if p[0] == "big" else 10)
      and {len(r) for r in kt_ui.sprite_rows(*p)} == {14 if p[0] == "big" else 10} for p in POSES))
check("only the letters of the palette are used", all(set("".join(kt_ui.sprite_rows(*p))) <= set("GDLWK.") for p in POSES))
for size in ("big", "mini"):
    rows = kt_ui.sprite_rows(size)
    check(f"{size}: the colours are mixed: green body, dark spikes / mouth / arm, light belly, white eye and teeth, a pupil", set("".join(rows)) == set("GDLWK."), "".join(sorted(set("".join(rows)))))
    check(f"{size}: nothing is empty inside the body (no black pixels shut in, in any of the 18 poses)", all(not holes(kt_ui.sprite_rows(size, l, b, t)) for l in ("stand", "a", "b") for b in (False, True)
          for t in (None, "up", "down")), str(holes(rows)[:4]))
    top = min(y for y, r in enumerate(rows) if set(r) != {"."})
    check(f"{size}: it stands like a T-rex: the head is on top at the right, the tail at the left low, two feet on the ground", min(x for x, c in enumerate(rows[top]) if c != ".") >= len(rows[0]) * 0.4
          and any(r[0] != "." for r in rows[len(rows) * 2 // 3:]) and sum(1 for c in rows[-1] if c != ".") >= 4)
    check(f"{size}: the eye is white with a dark pupil, the mouth line is dark", sum(r.count("K") for r in rows) == 1 and sum(r.count("W") for r in rows) >= (1 if size == "mini" else 3)
          and any("DDDD" in r for r in rows))

# 2. the animations
for size, tail_rows, eye, first_leg_row in (("big", range(9, 12), [(2, 6), (2, 7), (3, 6), (3, 7)], 12), ("mini", range(5, 8), [(1, 5), (1, 6)], 8)):
    level = kt_ui.sprite_rows(size)
    up, down = kt_ui.sprite_rows(size, tail="up"), kt_ui.sprite_rows(size, tail="down")
    du, dd = diff(level, up), diff(level, down)
    check(f"{size}: the tip of the tail moves one pixel row at the far left, nothing else changes", len(du) == 2 and len(dd) == 2 and all(y in tail_rows and x == 0 for y, x in du + dd), f"up {du}, down {dd}")
    check(f"{size}: up, down and level are three different poses and the tip stays joined to the tail", len({tuple(level), tuple(up), tuple(down)}) == 3 and all(up[y][1] != "." and down[y][1] != "."
          for y in tail_rows if (y, 0) in du + dd))
    blink = diff(level, kt_ui.sprite_rows(size, blink=True))
    check(f"{size}: a blink changes only the eye: a dark lid line replaces the white and the pupil", sorted(blink) == sorted(eye), str(blink))
    legs = diff(kt_ui.sprite_rows(size, "stand"), kt_ui.sprite_rows(size, "a")) + diff(kt_ui.sprite_rows(size, "stand"), kt_ui.sprite_rows(size, "b"))
    check(f"{size}: the legs change in the last rows only (right foot up / left foot up)", legs and all(y >= first_leg_row for y, _ in legs) and kt_ui.sprite_rows(size, "a") != kt_ui.sprite_rows(size, "b"))
    check(f"{size}: the tail also moves while the legs and the eyes do something else", kt_ui.sprite_rows(size, "a", True, "up") != kt_ui.sprite_rows(size, "a", True)
          and diff(kt_ui.sprite_rows(size, "b", True), kt_ui.sprite_rows(size, "b", True, "down")) == dd)
check("a walk is two strides with the passing pose between them; the hop (home screen) uses the same leg poses", kt_ui.WALK == ["a", "stand", "b", "stand"] and {l for _, l in kt_ui.HOP} <= set(kt_ui.DINO_LEGS)
      and max(h for h, _ in kt_ui.HOP) == 4 and kt_ui.HOP[-1] == (0, "stand"))
check("the tail wag goes up, level, down, level and ends level", kt_ui.WAG == ["up", None, "down", None])
frames = kt_ui.BANNER_ANIM
check("the banner animation: walks (both strides), blinks, wags its tail up and down, and ends in the rest pose", {f[0] for f in frames} == {"a", "b", "stand"} and any(f[2] for f in frames)
      and {f[1] for f in frames} == {None, "up", "down"} and frames[-1] == ("stand", None, False) and frames[0] != ("stand", None, False))
check("it takes about a second (12 frames of 85 ms)", 8 <= len(frames) <= 14 and len(frames) * 0.085 <= 1.3, f"{len(frames)} frames = {len(frames) * 0.085:.2f} s")


# 3. colours and text rows
def colours(lines):
    """every truecolour used, foreground or background, also inside a combined sequence like ESC[38;2;..;48;2;..m"""
    found = set()
    for params in re.findall(r"\x1b\[([0-9;]*)m", "".join(lines)):
        p = [int(x) for x in params.split(";") if x]
        i = 0
        while i < len(p):
            if p[i] in (38, 48) and i + 4 < len(p) and p[i + 1] == 2:
                found.add("%d;%d;%d" % tuple(p[i + 2:i + 5]))
                i += 4
            i += 1
    return found


more = set()
for p in POSES:
    more |= colours(kt_ui.dino(p[0], p[1], 0, p[2], 4 if p[0] == "big" else 0, p[3]))
pal = kt_ui._palette()
check("every frame uses only the colours of the first dino (accent green, its dark and light, white, pupil)", more == {"%d;%d;%d" % pal[k] for k in "GDLWK"}, f"{len(more)} colours")
check("the big dino has 7 text rows in every pose (9 with the room for a hop), so the home screen can redraw it in place", {len(kt_ui.dino("big", l, 0, b, 0, t)) for l in ("stand", "a", "b")
      for b in (False, True) for t in (None, "up", "down")} == {7} and len(kt_ui.dino("big", "a", 3, False, 4)) == 9)
kt_ui.state["color"] = 0
sil = {tuple(kt_ui.dino(*p[:2], 0, p[2], 0, p[3])) for p in POSES}
check("without colour every pose is a silhouette (NO_COLOR) and the pupil is a hole: the eye is an upper half block", len(sil) >= 12 and all("\x1b" not in x for s in sil for x in s)
      and kt_ui.dino("big")[1][7] == "▀", f"{len(sil)} silhouettes")
kt_ui.state["color"] = 3

# 4. the banner
check("the banner has the same height in every frame (7 rows)", len({len(kt_ui.banner_lines("v0", ["x", "y"], l, b, t)) for l, t, b in frames}) == 1 and len(kt_ui.banner_lines()) == kt_ui.DINO_H == 7)
lines = kt_ui.banner_lines("v9.9", ["model xyz", "mode exact"])
plain = [re.sub(r"\x1b\[[0-9;]*m", "", l) for l in lines]
check("the name and the two facts sit beside the head (rows 0-2), an empty row, then beside the body the tagline and who made it", "KineT-rex v9.9" in plain[0] and "model xyz" in plain[1]
      and "mode exact" in plain[2] and len(plain[3].rstrip()) <= 1 + kt_ui.DINO_W + 1
      and "Runs large Mixture-of-Experts models" in plain[4]
      and "on small devices at the fastest possible speed." in plain[5]
      and plain[6].rstrip().endswith("created by BlazeWorkshop"), str(plain))
check("the banner without the about text keeps the body free", all(len(re.sub(r"\[[0-9;]*m", "", p).rstrip()) <= 1 + kt_ui.DINO_W + 1
                                                                  for p in kt_ui.banner_lines("v9.9", ["model xyz", "mode exact"], about=False)[3:]))


class Out:
    def __init__(self, vt):
        self.vt, self.chunks = vt, []

    def write(self, s):
        self.chunks.append(s)
        self.vt.feed(s.replace("\n", "\r\n"))

    def flush(self):
        pass


vt = VT(100, 20)
out = Out(vt)
real_out, real_sleep = sys.stdout, time.sleep
sleeps = []
kt_ui.state["anim"] = "on"
sys.stdout = out
time.sleep = sleeps.append
try:
    n = kt_ui.show_banner("v9.9", ["model xyz", "mode exact"], animate=True, size="mini")
finally:
    sys.stdout, time.sleep = real_out, real_sleep
    kt_ui.state["anim"] = "off"
raw = "".join(out.chunks)
check("the banner plays every frame in place (cursor up over its 5 rows when size='mini') and returns its height", raw.count("\x1b[5A") == len(frames) - 1 and n == 5, f"{raw.count(chr(27) + '[5A')} moves")
ref = VT(100, 20)
ref.feed("\r\n".join("\r" + l + "\x1b[K" for l in kt_ui.banner_lines("v9.9", ["model xyz", "mode exact"], size="mini")) + "\r\n")
check("each frame waits 85 ms, the last one is exactly the static banner (text and colours), the cursor is shown again", sleeps == [0.085] * len(frames)
      and vt.text() == ref.text() and vt.attr == ref.attr and "\x1b[?25l" in raw and raw.rstrip().endswith("\x1b[?25h"))
# Default show_banner must stay locked to big (7 rows)
buf_big = VT(100, 20)
sys.stdout = Out(buf_big)
try:
    n_def = kt_ui.show_banner("v9.9", ["model xyz", "mode exact"], animate=False)
finally:
    sys.stdout = real_out
check("show_banner defaults to locked 7-row big dino", n_def == kt_ui.DINO_H == 7)
sys.exit(0 if ok else 1)
