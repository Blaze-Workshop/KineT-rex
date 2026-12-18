"""kt_vt, the model of the terminal screen that the fullscreen chat keeps (its own scrollback, its own repaint): what it holds must be what a terminal shows. Unit cases,
and the same random flows fed to it, to pyte and to the independent emulator of the tests (vt_emu): the three must agree."""
import os
import random
import re
import sys
import unicodedata

import pyte

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kt_vt  # noqa: E402
from vt_emu import VT  # noqa: E402

ANSI = re.compile(r"\x1b\[[0-9;]*m")


def plain(s):
    return ANSI.sub("", s)


def nfc(s):
    return unicodedata.normalize("NFC", s)


def test_text_wrap_and_wide_characters():
    sh = kt_vt.Shadow(10, 4)
    sh.feed("hello wide:界界 end")
    assert sh.display()[:2] == ["hello wide", ":界界 end"]  # deferred autowrap at the tenth column
    assert sh.r == 1 and sh.row_text(1) == ":界界 end"
    sh.feed("\r\n\x1b[Ké")  # a combining mark goes with the character before it
    assert sh.display()[2] == "é"


def test_cursor_moves_and_erase():
    sh = kt_vt.Shadow(20, 5)
    sh.feed("abcdefgh\x1b[3D\x1b[K")  # back three, erase to the end
    assert sh.row_text(0) == "abcde" and sh.c == 5
    sh.feed("\x1b[2;3Hxy\x1b[1;1H\x1b[2K")
    assert sh.display()[:2] == ["", "  xy"]
    sh.feed("\x1b[3;1Hrow3\x1b[4;1Hrow4\x1b[3;3H\x1b[J")  # erase from the cursor to the end of the screen
    assert sh.display()[2:4] == ["ro", ""]
    sh.feed("\x1b[2A\x1b[2B\x1b[3C\x1b[1D")
    assert (sh.r, sh.c) == (2, 4)


def test_sgr_is_kept_per_cell_in_one_canonical_form():
    sh = kt_vt.Shadow(30, 3)
    sh.feed("\x1b[1m\x1b[38;2;1;2;3mA\x1b[22;39mB\x1b[0m\x1b[48;5;9m \x1b[0m\x1b[1;1mC\x1b[2m\x1b[22m.")
    at = sh.at[0]
    assert at[0] == "1;38;2;1;2;3" and at[1] == "" and at[2] == "48;5;9" and at[3] == "1" and at[4] == "" and at[0] != at[1]
    assert sh.st == kt_vt._PLAIN  # 22 turned bold (and dim) off again: the state after the last character is the plain one
    enc = sh.row_encoded(0)
    assert enc == "\x1b[0;1;38;2;1;2;3mA\x1b[0mB\x1b[0;48;5;9m \x1b[0;1mC\x1b[0m."
    sh2 = kt_vt.Shadow(30, 3)
    sh2.feed(enc)
    assert sh2.ch[0] == sh.ch[0][:5] and sh2.at[0] == sh.at[0][:5]  # drawn again, it is the same row


def test_erase_uses_the_background_that_is_set():
    sh = kt_vt.Shadow(8, 2)
    sh.feed("ab\x1b[44m\x1b[K\x1b[0m")
    assert len(sh.ch[0]) == 8 and sh.at[0][2:] == ["44"] * 6
    sh.feed("\x1b[2;1H\x1b[0mxy\x1b[K")  # no background: the row ends where the text ends
    assert sh.ch[1] == ["x", "y"]


def test_scroll_region_keeps_the_rows_that_scroll_off_the_top_as_history():
    sh = kt_vt.Shadow(12, 6)
    sh.feed("\x1b[1;4r\x1b[1;1H")  # text rows 1..4, the bar below
    for i in range(1, 8):
        sh.feed(f"\x1b[3{i % 8}mline {i}\x1b[0m\r\n")
    assert [plain(h) for h in sh.hist] == ["line 1", "line 2", "line 3", "line 4"]
    assert sh.take_scrolled() == 4 and sh.take_scrolled() == 0
    assert sh.display()[:4] == ["line 5", "line 6", "line 7", ""] and sh.display()[4:] == ["", ""]
    sh.feed("\x1b[5;1Hbar\x1b[1;4r")  # a region that does not start at the first row keeps nothing
    sh.feed("\x1b[2;4r\x1b[4;1H\n\n")
    assert len(sh.hist) == 4
    sh.feed("\x1b[r")  # the region is the screen again: the whole screen scrolls
    sh.feed("\x1b[6;1H\n")
    assert len(sh.hist) == 5


def test_save_and_restore_the_cursor_and_the_colour():
    sh = kt_vt.Shadow(20, 5)
    sh.feed("\x1b[31mab\x1b7\x1b[5;1H\x1b[0mbar\x1b8cd")
    assert sh.row_text(0) == "abcd" and sh.row_text(4) == "bar"
    assert sh.at[0][2] == "31" and sh.at[0][3] == "31" and sh.at[4][0] == ""


def test_a_sequence_cut_in_two_by_the_writes_is_read_whole():
    sh = kt_vt.Shadow(20, 3)
    sh.feed("a\x1b")
    sh.feed("[3")
    sh.feed("8;2;9;9;9mb\x1b]0;a title")
    sh.feed("\x07c")
    assert sh.row_text(0) == "abc" and sh.at[0][1] == "38;2;9;9;9" and sh.at[0][2] == "38;2;9;9;9"


def test_resize_keeps_the_rows_and_a_wide_row_comes_back_whole():
    sh = kt_vt.Shadow(20, 6)
    sh.feed("0123456789abcdefghij" + "\r\nshort")
    sh.resize(10, 4)
    assert sh.row_encoded(0, 9) == "012345678" and sh.row_text(0) == "0123456789abcdefghij"  # drawn cut at the new width, still whole inside
    sh.resize(30, 8)
    assert sh.rows == 8 and sh.row_encoded(0, 29) == "0123456789abcdefghij" and sh.display()[1] == "short"


def test_overwriting_half_of_a_wide_character_blanks_the_other_half():
    sh = kt_vt.Shadow(10, 2)
    sh.feed("界x\x1b[1;2Hy")  # the second cell of 界 is overwritten
    assert sh.ch[0][:3] == [" ", "y", "x"]


def test_history_is_limited():
    sh = kt_vt.Shadow(8, 3, limit=20)
    for i in range(100):
        sh.feed(f"{i}\r\n")
    assert 20 <= len(sh.hist) <= 520 and plain(sh.hist[-1]) == "97"


# ---------------------------------------------------------------------------------------------- the same flows into three emulators

WORDS = ["alpha", "beta ", "gamma", "δelta", "éclair", "x", "long-word-" * 3, " ", "a b c d e f"]
# (no wide characters in the random flows: a random cursor move can land inside one, and what a terminal does with the half that is left is its own business: the unit cases
# above cover wide characters, and the flows of the real Screen, which counts by cells, are compared in test_fullscreen.py)
STYLES = ["\x1b[0m", "\x1b[1m", "\x1b[38;2;111;211;130m", "\x1b[2m", "\x1b[22m", "\x1b[48;2;30;50;34m", "\x1b[39m"]


def flow(rng, cols, rows, steps, scroll_grow=False):
    """what kt_screen writes in the pinned layout, at random: text with colours, line breaks, a word taken back, the code painter's cursor moves, the bar drawn with the cursor
    saved, the bar growing and shrinking. When the bar grows under a text that fills its region the text scrolls up and the cursor is restored below the new region (ESC 8
    does not clamp it to the region, as in xterm and conhost; pyte clamps): only with scroll_grow, and then pyte is not a reference"""
    rb, out = rows - 3, [f"\x1b[1;{rows - 3}r\x1b[1;1H\x1b[J"]
    g = kt_vt.Shadow(cols, rows)  # follows the flow: where the cursor is decides what the bar may do
    g.feed(out[0])
    for _ in range(steps):
        k = rng.random()
        if k < 0.40:
            op = (rng.choice(STYLES) if rng.random() < 0.4 else "") + rng.choice(WORDS)[:max(1, cols - 6)]
        elif k < 0.60:
            op = "\r\n"
        elif k < 0.68:
            op = f"\x1b[{rng.randint(1, 4)}D\x1b[K"
        elif k < 0.74:
            op = f"\x1b[{rng.randint(1, 2)}A\r\x1b[K" if rng.random() < 0.5 else f"\x1b[{rng.randint(1, 2)}B"
        elif k < 0.80:
            op = f"\r\x1b[{rng.randint(0, 6)}C\x1b[K"
        elif k < 0.90:  # the bar drawn with the cursor saved
            op = f"\x1b7\x1b[{rb + 1};1H\x1b[2K bar {rng.randint(0, 99)}\x1b[{rows};1H\x1b[2K status\x1b8"
        elif rb == rows - 3:  # the bar grows by one row
            if g.r + 1 > rb - 1:  # the cursor is on the last row of the region: the text must scroll up
                if not scroll_grow:
                    continue
                op = f"\x1b7\x1b[1;{rb}r\x1b[{rb};1H\n\x1b[1;{rb - 1}r\x1b[{rb};1H\x1b[2K more\x1b8\x1b[1A"
            else:
                op = f"\x1b7\x1b[1;{rb - 1}r\x1b[{rb};1H\x1b[2K more\x1b8"
            rb -= 1
        else:  # and goes back: the rows it gives back are cleared
            op = f"\x1b7\x1b[1;{rb + 1}r\x1b[{rb + 1};1H\x1b[2K\x1b8"
            rb += 1
        g.feed(op)
        out.append(op)
    return "".join(out)


def test_random_flows_agree_with_pyte_and_the_independent_emulator():
    for seed in range(60):
        rng = random.Random(seed)
        cols, rows = rng.choice([(40, 12), (60, 16), (33, 9)])
        data = flow(rng, cols, rows, 160)
        sh, vt, ps = kt_vt.Shadow(cols, rows), VT(cols, rows), pyte.Screen(cols, rows)
        stream = pyte.Stream(ps)
        # in several pieces, the cuts anywhere (also inside a sequence): the model reads them whole
        pieces, i = [], 0
        while i < len(data):
            j = i + rng.randint(1, 37)
            pieces.append(data[i:j])
            i = j
        for p in pieces:
            sh.feed(p)
        vt.feed(data)
        stream.feed(data)
        want = [nfc(line.rstrip()) for line in ps.display]  # pyte composes a letter and its accent into one character, the model keeps both: same on screen
        assert [nfc(t) for t in sh.display()] == want, f"seed {seed}: the model differs from pyte\n" + "\n".join(f"{a!r:40} {b!r}" for a, b in zip(sh.display(), want))
        assert [nfc(t) for t in vt.text()] == want, f"seed {seed}: the emulator of the tests differs from pyte"
        assert (sh.r, sh.c) == (ps.cursor.y, ps.cursor.x) or sh.pending, f"seed {seed}: the cursor"


def test_a_bar_that_grows_under_a_full_region_scrolls_the_text_and_keeps_it_as_history():
    """the flow of Screen.set_bar when the text reaches the last row of its region: the text moves up one row, the cursor stays on its text; vt_emu (xterm's rules) agrees"""
    for seed in range(40):
        rng = random.Random(1000 + seed)
        cols, rows = rng.choice([(40, 12), (60, 16)])
        data = flow(rng, cols, rows, 200, scroll_grow=True)
        sh, vt = kt_vt.Shadow(cols, rows), VT(cols, rows)
        sh.feed(data)
        vt.feed(data)
        assert [nfc(t) for t in sh.display()] == [nfc(t) for t in vt.text()], f"seed {seed}"
        assert (sh.r, sh.c) == (vt.r, vt.c)
        assert len(sh.hist) == vt.scrolled, f"seed {seed}: the rows that went into the history"


def filled(n, rows=8, region=5, limit=None):
    """a model with a text region of `region` rows over a bar, and n lines 'row 1' .. 'row n' written into it: the cursor stands on the empty row after the last one"""
    sh = kt_vt.Shadow(24, rows, limit=limit)
    sh.feed(f"\x1b[1;{region}r\x1b[1;1H" + "".join(f"row {i}\r\n" for i in range(1, n + 1)))
    return sh


def test_splice_puts_rows_in_the_middle_of_the_text_and_the_end_stays_at_the_bottom():
    sh = filled(8)  # rows 1..4 in the history, 5..8 and the empty cursor row on the screen
    assert [plain(h) for h in sh.hist] == ["row 1", "row 2", "row 3", "row 4"] and sh.row_number() == 8
    assert sh.splice(1, 1, ["a", "\x1b[0;1mb\x1b[0m", "c"]) == (2, 6)  # 'row 2' becomes three rows: the history is two rows longer
    assert [plain(h) for h in sh.hist] == ["row 1", "a", "b", "c", "row 3", "row 4"] and sh.display()[:5] == ["row 5", "row 6", "row 7", "row 8", ""]
    assert sh.r == 4 and sh.row_number() == 10 and sh.at[0] == [""] * 5  # the cursor is on the same row of the text, now number 10
    assert sh.hist[2] == "\x1b[0;1mb\x1b[0m"  # the colour of an inserted row is kept
    assert sh.splice(1, 3, ["row 2"]) == (-2, 4)  # and back: the rows leave, the screen's rows are the same
    assert [plain(h) for h in sh.hist] == ["row 1", "row 2", "row 3", "row 4"] and sh.display()[:5] == ["row 5", "row 6", "row 7", "row 8", ""]


def test_splice_in_the_rows_of_the_screen_and_in_a_text_that_is_shorter_than_the_region():
    sh = filled(3, rows=12, region=8)  # nothing in the history: rows 1..3 and the cursor row
    assert sh.splice(1, 1, ["x", "y"]) == (1, 0)
    assert sh.display()[:5] == ["row 1", "x", "y", "row 3", ""] and sh.r == 4  # it starts at the top, the cursor is one row lower
    sh = filled(12, rows=8, region=5)  # rows 1..8 in the history, 9..12 and the cursor row on the screen
    assert sh.splice(sh.dropped + 9, 1, ["new", "new"]) == (1, 9)  # row 10 is on the screen: the text is a row longer, the top row of the screen goes into the history
    assert sh.display()[:5] == ["new", "new", "row 11", "row 12", ""] and sh.r == 4 and plain(sh.hist[-1]) == "row 9"
    assert sh.splice(sh.dropped + 3, 2, []) == (-2, 7)  # two rows are taken out of the history: the screen is the same
    assert sh.display()[:5] == ["new", "new", "row 11", "row 12", ""] and [plain(h) for h in sh.hist][:4] == ["row 1", "row 2", "row 3", "row 6"]


def test_splice_keeps_the_partial_line_the_cursor_is_in():
    sh = filled(6)
    sh.feed("\x1b[32mpart")
    c = sh.c
    assert sh.splice(0, 1, ["one", "two"]) == (1, 3) and sh.row_text(sh.r) == "part" and sh.c == c and sh.at[sh.r][0] == "32"
    sh.feed("ial")  # it goes on where it was
    assert sh.row_text(sh.r) == "partial" and sh.at[sh.r][6] == "32"


def test_splice_refuses_what_it_cannot_do():
    sh = filled(8)
    n = sh.row_number()
    assert sh.splice(n, 1, ["x"]) is None  # the row of the cursor
    assert sh.splice(n - 1, 2, []) is None  # a span that reaches it
    assert sh.splice(-1, 1, []) is None
    sh.feed("\x1b[2;1H")  # the cursor goes up (the code painter does that) and the rows under it have text: no
    assert sh.splice(0, 1, ["x"]) is None
    sh = filled(700, limit=20)  # the history is limited: the first rows are gone
    assert sh.dropped == 500 and sh.splice(0, 1, ["x"]) is None and sh.splice(sh.dropped + 5, 1, ["y"]) is not None
    assert plain(sh.hist[5]) == "y"


def test_the_history_holds_the_rows_as_they_were_drawn_with_their_colours():
    sh = kt_vt.Shadow(20, 5)
    sh.feed("\x1b[1;3r\x1b[1;1H")
    sh.feed("\x1b[38;2;111;211;130mgreen\x1b[0m one\r\n\x1b[1mtwo\x1b[0m\r\nthree\r\nfour\r\n")
    assert sh.hist == ["\x1b[0;38;2;111;211;130mgreen\x1b[0m one", "\x1b[0;1mtwo\x1b[0m"]
    fresh = kt_vt.Shadow(20, 5)
    fresh.feed(sh.hist[0])  # drawn again from the history it is the same row
    assert fresh.row_text(0) == "green one" and fresh.at[0][0] == "38;2;111;211;130" and fresh.at[0][6] == ""
