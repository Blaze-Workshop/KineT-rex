"""Regression tests for multi-word slash-command autocomplete (/ram clean, /copy code) and trailing-arg submit."""
import os
import sys
from pathlib import Path

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kt_chat  # noqa: E402
import kt_screen  # noqa: E402
import kt_ui  # noqa: E402
from fake_llama import FakeLlama  # noqa: E402
from kt_console import Event  # noqa: E402
from layout_cases import SPEED, TM  # noqa: E402
from test_layout import Keys, Term, wait_for  # noqa: E402


def _make_bar():
    bar = kt_screen.PromptBar()
    bar.commands = list(kt_chat.COMMANDS)
    return bar


def _type_chars(bar, text):
    acts = []
    for ch in text:
        acts.extend(bar.apply([Event("char", ch, False)]))
    return acts


def test_menu_items_multiword_and_subcommands():
    bar = _make_bar()

    bar.buf = "/"
    top = [c[0] for c in bar.menu_items()]
    assert len(top) == 13
    assert "copy" in top and "ram clean" in top and "copy code" not in top

    bar.buf = "/co"
    assert [c[0] for c in bar.menu_items()] == ["compact", "copy"]

    bar.buf = "/copy"
    assert [c[0] for c in bar.menu_items()] == ["copy"]

    for buf in ("/copy ", "/copy c", "/copy co", "/copy cod", "/copy code", "/COPY ", "/COPY C"):
        bar.buf = buf
        assert [c[0] for c in bar.menu_items()] == ["copy code"], buf

    for buf in ("/copy code ", "/copy code 1", "/copy code path.js", "/copy code 1 first.py",
                "/copy al", "/copy 9", "/copy answer.md"):
        bar.buf = buf
        assert bar.menu_items() == [], buf

    for buf in ("/ram", "/ram ", "/ram c", "/ram cl", "/ram clean", "/RAM ", "/RAM C"):
        bar.buf = buf
        assert [c[0] for c in bar.menu_items()] == ["ram clean"], buf

    for buf in ("/ram clean ", "/ram clean x", "/ram deep", "/ram deep yes", "/ ", "/code"):
        bar.buf = buf
        assert bar.menu_items() == [], buf

    bar.buf = "/copy "
    bar.busy = True
    assert bar.menu_items() == []
    bar.busy = False
    bar.menu_off = True
    assert bar.menu_items() == []
    bar.menu_off = False
    bar.buf = "/copy \ncode"
    assert bar.menu_items() == []


def test_tab_completion_on_partial_and_exact_inputs():
    for partial in ("/ram", "/ram ", "/ram c", "/ram clean"):
        bar = _make_bar()
        _type_chars(bar, partial)
        assert bar.apply([Event("tab", "", False)]) == []
        assert bar.buf == "/ram clean" and bar.cur == len("/ram clean")
        assert [c[0] for c in bar.menu_items()] == ["ram clean"]
        assert bar.apply([Event("enter", "", False)]) == [("send", "/ram clean")]

    for partial in ("/copy ", "/copy c", "/copy code"):
        bar = _make_bar()
        _type_chars(bar, partial)
        assert bar.apply([Event("tab", "", False)]) == []
        assert bar.buf == "/copy code " and bar.cur == len("/copy code ")
        assert bar.menu_items() == []
        _type_chars(bar, "path.js")
        assert bar.apply([Event("enter", "", False)]) == [("send", "/copy code path.js")]

    bar = _make_bar()
    _type_chars(bar, "/copy")
    assert bar.apply([Event("tab", "", False)]) == []
    assert bar.buf == "/copy "
    assert [c[0] for c in bar.menu_items()] == ["copy code"]


def test_enter_submits_completed_and_freeform_args_cleanly():
    for buf in ("/ram ", "/ram c", "/ram clean"):
        bar = _make_bar()
        _type_chars(bar, buf)
        assert bar.apply([Event("enter", "", False)]) == [("send", "/ram clean")]
        assert bar.buf == ""

    for buf in ("/copy ", "/copy c", "/copy code"):
        bar = _make_bar()
        _type_chars(bar, buf)
        assert bar.apply([Event("enter", "", False)]) == [("send", "/copy code")]
        assert bar.buf == ""

    for buf in ("/cop", "/copy"):
        bar = _make_bar()
        _type_chars(bar, buf)
        assert bar.apply([Event("enter", "", False)]) == [("send", "/copy")]

    for full in ("/copy code path.js", "/copy code 2", "/copy code 1 out.py", "/ram deep yes"):
        bar = _make_bar()
        _type_chars(bar, full)
        assert bar.menu_items() == []
        assert bar.apply([Event("enter", "", False)]) == [("send", full)]
        assert bar.buf == ""

    bar = _make_bar()
    _type_chars(bar, "/copy code ")
    assert bar.menu_items() == []
    assert bar.apply([Event("backspace", "", False)]) == []
    assert bar.buf == "/copy code"
    assert [c[0] for c in bar.menu_items()] == ["copy code"]


def test_end_to_end_popup_tab_and_copy_code_file_in_chat(tmp_path):
    import threading
    kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
    fake = FakeLlama()
    term, keys = Term(110, 34), Keys()
    scr = kt_screen.Screen(write=term.write, size_fn=term.size, mode="pinned", fullscreen=False)
    chat = kt_chat.Chat(fake.port, Path("."), None, screen=scr, inp=lambda: keys, ram=False)
    th = threading.Thread(target=chat.run, daemon=True)
    th.start()
    try:
        wait_for(term, lambda r: any("ready." in x for x in r))
        fake.script([("c", "Here:\n```js\nconsole.log(42);\n```\n")], timings=TM)
        keys.type("code")
        wait_for(term, lambda r: any(SPEED.search(x) for x in r))

        keys.type("/ram ", enter=False)
        wait_for(term, lambda r: any("▌ /ram clean" in x for x in r))
        keys.q.put([Event("tab", "", False)])
        wait_for(term, lambda r: r[-3].strip() == "❯ /ram clean" and "▌ /ram clean" in r[-2])
        keys.q.put([Event("ctrl", "u", False)])
        wait_for(term, lambda r: r[-2].strip() == "❯")

        keys.type("/copy ", enter=False)
        wait_for(term, lambda r: any("▌ /copy code" in x for x in r))
        keys.type("c", enter=False)
        wait_for(term, lambda r: any("▌ /copy code" in x for x in r))
        keys.q.put([Event("tab", "", False)])
        wait_for(term, lambda r: r[-2].strip() == "❯ /copy code" and "Up/Down choose" not in r[-1])
        out = tmp_path / "snippet.js"
        keys.type(str(out))
        wait_for(term, lambda r: any("saved the code block" in x for x in r))
        assert out.read_text(encoding="utf-8") == "console.log(42);\n"
    finally:
        keys.ctrl("c")
        th.join(5)
        fake.close()
