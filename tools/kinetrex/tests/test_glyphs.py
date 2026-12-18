"""The glyphs of each console. The font of the classic console window (conhost.exe, the cmd.exe fallback) has no U+276F (the prompt arrow) and no U+21AA (the mark of a
continued code line): it draws a box with a question mark for them (seen in a real conhost.exe window, v0.2). Windows Terminal has them, also when it took the console over
as the default terminal: that sets no WT_SESSION, so the glyph level says "block" there too, and the arrow must stay what it was (the pseudo-console layout test)."""
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

import kt_ui  # noqa: E402

ARROW, GUILLEMET, WRAP, WRAP_CLASSIC = "❯", "›", "↪", "»"


def init(glyphs, console=None, ui=None, env=None):
    e = {"KT_GLYPHS": glyphs, "KT_COLOR": "off"}
    if console:
        e["KT_CONSOLE"] = console
    e.update(env or {})
    kt_ui.init(dict(ui or {}, mode="full"), e)


@pytest.fixture(autouse=True)
def back_to_braille():
    yield
    kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})


def test_the_prompt_arrow_follows_the_console_not_the_glyph_level():
    for glyphs, console, want in (("braille", None, ARROW), ("block", None, ARROW), ("block", "modern", ARROW), ("block", "classic", GUILLEMET),
                                  ("braille", "classic", GUILLEMET), ("ascii", None, ">"), ("ascii", "classic", ">")):
        init(glyphs, console)
        assert kt_ui.arrow() == want, (glyphs, console)


def test_the_wrap_marker_default_follows_the_console_but_a_chosen_one_is_kept():
    init("braille")
    assert kt_ui.state["wrap_marker"] == WRAP
    init("block")  # Windows Terminal as the default terminal: block glyphs, the font has the marker
    assert kt_ui.state["wrap_marker"] == WRAP
    init("block", "classic")
    assert kt_ui.state["wrap_marker"] == WRAP_CLASSIC
    init("block", "classic", {"wrap_marker": WRAP})  # chosen in the config: the user's font may have it
    assert kt_ui.state["wrap_marker"] == WRAP
    init("block", "classic", env={"KT_WRAP_MARKER": "~"})
    assert kt_ui.state["wrap_marker"] == "~"
    init("ascii", "classic")
    assert kt_ui.state["wrap_marker"] == ">"


def test_the_glyphs_of_the_classic_console_are_all_in_its_font():
    """what the bar and the prompt draw there: no U+276F and no U+21AA"""
    init("block", "classic")
    from kt_screen import PromptBar
    text = "".join(PromptBar().lines(80, 24)) + kt_ui.arrow() + kt_ui.state["wrap_marker"]
    assert ARROW not in text and WRAP not in text


def test_a_test_run_is_never_taken_for_the_classic_console():
    """the detection runs only for the real environment: kt_ui.init with a dict of its own (every test) is a modern terminal unless KT_CONSOLE says otherwise"""
    init("braille")
    assert kt_ui.state["classic"] is False


def test_the_real_environment_is_classic_only_in_a_bare_conhost(monkeypatch):
    """no hint of a modern terminal in the environment and a console window of the classic class: classic; Windows Terminal (WT_SESSION), VS Code and ConEmu say otherwise"""
    monkeypatch.setattr(kt_ui, "_classic_console", lambda: True)
    monkeypatch.setattr(kt_ui, "_enable_windows_console", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True, raising=False)
    for name in ("WT_SESSION", "TERM_PROGRAM", "ConEmuANSI", "KT_CONSOLE", "KT_GLYPHS", "KT_WRAP_MARKER", "NO_COLOR"):
        monkeypatch.delenv(name, raising=False)
    kt_ui.init({"mode": "full"})
    assert kt_ui.state["classic"] is True and kt_ui.arrow() == GUILLEMET
    for name, value in (("WT_SESSION", "x"), ("TERM_PROGRAM", "vscode"), ("ConEmuANSI", "ON")):
        monkeypatch.setenv(name, value)
        kt_ui.init({"mode": "full"})
        assert kt_ui.state["classic"] is False and kt_ui.arrow() == ARROW, name
        monkeypatch.delenv(name)
    monkeypatch.setenv("KT_CONSOLE", "modern")
    kt_ui.init({"mode": "full"})
    assert kt_ui.state["classic"] is False
