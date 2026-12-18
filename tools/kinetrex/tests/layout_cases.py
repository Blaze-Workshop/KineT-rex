"""The cases of the layout regression test and the checks of the bar, shared by test_layout.py (in-process, pyte) and test_layout_conpty.py (a real Windows pseudo
console). The rule (v0.2, after the bar was found under the reply twice): whatever the chat shows, the LAST THREE ROWS of the screen are the bar (border, input,
status line) and the text scrolls in rows 1..H-3 only."""
import re

TM = {"prompt_n": 5, "prompt_per_second": 9.0, "predicted_n": 40, "predicted_per_second": 9.8}
SPEED = re.compile(r"\d+\.\d t/s · \d+ tokens")
SIZES = [(120, 30), (80, 24), (160, 40)]

CODE = ("Here is the function:\n\n```python\ndef area(w, h):\n    # the area of a rectangle, and a long comment line that must wrap under itself on a narrow "
        "screen instead of being cut off at the edge\n    return w * h\n```\n\nThat is all.")


def long_answer(rows):
    """more lines than the text region holds: the region must scroll, the bar must not"""
    return "".join(f"line {i:03d} of a long answer\n" for i in range(1, 2 * rows + 1)) + "the end."


def bar_problems(rows, cols, busy=False, n_bar=3):
    """what is wrong with the bar in these screen rows (an empty list when nothing is): the last n_bar rows must be a border over the width, the input row(s), the
    status line with the keys at its right end; nothing of a bar may stand above them"""
    out = []
    if len(rows) < n_bar + 1:
        return [f"only {len(rows)} rows"]
    border, inp, status = rows[-n_bar], rows[-2], rows[-1]
    if not (border.startswith(" ─") and set(border.strip()) == {"─"} and len(border.strip()) >= cols - 4):
        out.append(f"row H-{n_bar - 1} is not the border: {border!r}")
    if busy:
        if not inp.startswith(" "):
            out.append(f"row H-1 is not the input/working row: {inp!r}")
    elif not inp.startswith(" ❯"):
        out.append(f"row H-1 is not the input row: {inp!r}")
    keys = "Ctrl+C stops" if busy else "/help"
    if keys not in status:
        out.append(f"row H is not the status line: {status!r}")
    for i, r in enumerate(rows[:-n_bar]):
        if r.startswith(" " + "─" * 3) or r.startswith(" ❯") or "Alt+F feedback" in r:
            out.append(f"a piece of a bar stands in the text area at row {i + 1}: {r!r}")
    return out
