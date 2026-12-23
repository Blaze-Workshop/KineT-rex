"""Session basics (v0.2 Phase 6) and the RAM panel of the chat (Phase 4), in-process against the fake server: /retry, /undo, the automatic save and /resume, /compact,
/export, a short grouped /help with every new command, the 95% context hint, /ram and /ram clean (the clean itself is replaced: no program of this machine is trimmed)."""
import json
import os
import sys
import threading
import time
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


@pytest.fixture
def env(tmp_path):
    kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
    fake = FakeLlama()
    started = []

    def start(n_ctx=4096, keys=None, term=None, **kw):
        fake.n_ctx = n_ctx
        term, keys = term or Term(110, 34), keys or Keys()
        scr = kt_screen.Screen(write=term.write, size_fn=term.size, mode="pinned")
        sess = tmp_path / "home" / "sessions"
        sess.mkdir(parents=True, exist_ok=True)
        chat = kt_chat.Chat(fake.port, sess, None, screen=scr, inp=lambda: keys, ram=False, autosave=kw.pop("autosave", True), **kw)
        th = threading.Thread(target=chat.run, daemon=True)
        th.start()
        started.append((th, keys))
        wait_for(term, lambda r: any("ready." in x for x in r))
        return chat, term, keys
    yield fake, start, tmp_path
    for th, keys in started:
        keys.ctrl("c")
        th.join(5)
    fake.close()


def ask(term, keys, text, nth=1):
    keys.type(text)
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= nth)


def test_retry_asks_the_same_question_again(env):
    fake, start, tmp = env
    chat, term, keys = start()
    fake.script([("c", "first answer")], timings=TM)
    ask(term, keys, "what is a dino")
    fake.script([("c", "second answer")], timings=TM)
    keys.type("/retry")
    wait_for(term, lambda r: any("second answer" in x for x in r))
    assert [m["role"] for m in chat.messages] == ["user", "assistant"] and chat.messages[-1]["content"] == "second answer"
    assert fake.requests[-1]["messages"] == [{"role": "user", "content": "what is a dino"}]
    assert any("again: what is a dino" in x for x in term.rows())


def test_undo_takes_the_last_exchange_back(env):
    fake, start, tmp = env
    chat, term, keys = start()
    fake.script([("c", "A1")], timings=TM)
    ask(term, keys, "Q1")
    fake.script([("c", "A2")], timings=TM)
    ask(term, keys, "Q2", 2)
    keys.type("/undo")
    wait_for(term, lambda r: any("taken back: Q2" in x for x in r))
    assert [m["content"] for m in chat.messages] == ["Q1", "A1"]
    fake.script([("c", "A3")], timings=TM)
    ask(term, keys, "Q3", 3)
    assert [m["content"] for m in fake.requests[-1]["messages"]] == ["Q1", "A1", "Q3"]


def test_every_answer_is_saved_and_resume_lists_and_continues(env):
    fake, start, tmp = env
    chat, term, keys = start()
    fake.script([("c", "A1")], timings=TM)
    ask(term, keys, "tell me about dinosaurs")
    saved = list((tmp / "home" / "chats").glob("*.json"))
    assert len(saved) == 1 and json.loads(saved[0].read_text(encoding="utf-8"))["messages"][0]["content"] == "tell me about dinosaurs"
    # a new chat (the next day): /resume lists it, /resume 1 continues it
    chat2, term2, keys2 = start()
    chat2.chat_id = "zz-new"
    keys2.type("/resume")
    wait_for(term2, lambda r: any("tell me about dinosaurs" in x for x in r))
    assert any(" 1  " in x for x in term2.rows())
    keys2.type("/resume 1")
    wait_for(term2, lambda r: any("resumed 'tell me about dinosaurs'" in x for x in r))
    assert [m["content"] for m in chat2.messages] == ["tell me about dinosaurs", "A1"]
    fake.script([("c", "A2")], timings=TM)
    ask(term2, keys2, "and the big ones?")
    assert [m["content"] for m in fake.requests[-1]["messages"]] == ["tell me about dinosaurs", "A1", "and the big ones?"]


def test_compact_replaces_the_whole_conversation_by_a_summary(env):
    fake, start, tmp = env
    chat, term, keys = start()
    for i in (1, 2, 3):
        fake.script([("c", f"A{i}")], timings=TM)
        ask(term, keys, f"Q{i}", i)
    fake.script([("c", "- the user asked Q1, Q2 and Q3\n- the answers were A1, A2 and A3")], timings=TM)
    keys.type("/compact")
    wait_for(term, lambda r: any("compacted:" in x for x in r))
    ask_req = fake.requests[-1]["messages"]
    # the summary is asked for at the END of the conversation the server has read already: all of it comes first, so the prompt cache matches
    assert ask_req[-1]["content"] == kt_chat.COMPACT_ASK and [m["content"] for m in ask_req[:-1]] == ["Q1", "A1", "Q2", "A2", "Q3", "A3"]
    assert [m["role"] for m in chat.messages] == ["user", "assistant"]
    assert "the user asked Q1, Q2 and Q3" in chat.messages[0]["content"] and chat.ctx_used == 0


def test_compact_works_after_a_single_question(env):
    fake, start, tmp = env
    chat, term, keys = start()
    fake.script([("c", "A1 " * 50)], timings=TM)
    ask(term, keys, "Q1")
    fake.script([("c", "- Q1 was asked, A1 answered")], timings=TM)
    keys.type("/compact")
    wait_for(term, lambda r: any("compacted: 2 messages became a summary" in x for x in r))
    assert [m["role"] for m in chat.messages] == ["user", "assistant"] and "Q1 was asked" in chat.messages[0]["content"]
    assert not any("nothing to compact" in x for x in term.rows())
    fake.script([("c", "A2")], timings=TM)  # and the chat goes on from the summary
    ask(term, keys, "Q2", 2)
    assert [m["role"] for m in fake.requests[-1]["messages"]][:3] == ["user", "assistant", "user"] and fake.requests[-1]["messages"][-1]["content"] == "Q2"


def test_compact_of_an_empty_conversation_says_so(env):
    fake, start, tmp = env
    chat, term, keys = start()
    keys.type("/compact")
    wait_for(term, lambda r: any("nothing to compact yet: the conversation is empty" in x for x in r))
    assert not fake.requests


def test_compact_leaves_the_last_exchange_out_when_the_server_says_it_does_not_fit(env):
    fake, start, tmp = env
    chat, term, keys = start()
    for i in (1, 2, 3):
        fake.script([("c", f"A{i}")], timings=TM)
        ask(term, keys, f"Q{i}", i)
    n0 = len(fake.requests)
    fake.max_messages = 5  # the whole conversation (6 messages and the ask) is too long, the part before the last question (4 and the ask) is not
    fake.script([("c", "- Q1 and Q2 were asked")], timings=TM)
    keys.type("/compact")
    wait_for(term, lambda r: any("compacted: 4 messages" in x for x in r), timeout=15)
    assert len(fake.requests) - n0 == 2
    assert [m["role"] for m in chat.messages] == ["user", "assistant", "user", "assistant"] and [m["content"] for m in chat.messages[2:]] == ["Q3", "A3"]


def test_compact_stopped_by_the_user_is_not_tried_again_and_changes_nothing(env):
    fake, start, tmp = env
    chat, term, keys = start()
    for i in (1, 2):
        fake.script([("c", f"A{i}")], timings=TM)
        ask(term, keys, f"Q{i}", i)
    n0 = len(fake.requests)
    fake.script([("c", "- a slow "), ("c", "summary", 3.0)], timings=TM)
    keys.type("/compact")
    wait_for(term, lambda r: any("compacting 4 messages" in x for x in r))
    time.sleep(0.4)
    keys.ctrl("c")  # while it answers: stops the summary
    wait_for(term, lambda r: any("no complete summary came back" in x for x in r), timeout=8)
    assert len(fake.requests) - n0 == 1 and [m["content"] for m in chat.messages] == ["Q1", "A1", "Q2", "A2"]


def test_export_writes_markdown(env):
    fake, start, tmp = env
    chat, term, keys = start()
    fake.script([("c", "A **bold** answer")], timings=TM)
    ask(term, keys, "Q1")
    out = tmp / "talk.md"
    keys.type(f"/export {out}")
    wait_for(term, lambda r: any("exported 2 messages" in x for x in r))
    text = out.read_text(encoding="utf-8")
    assert text.startswith("# KineT-rex conversation") and "## You\n\nQ1" in text and "## Model\n\nA **bold** answer" in text


def test_help_stands_under_the_input_until_esc(env):
    fake, start, tmp = env
    chat, term, keys = start()
    keys.type("/help")
    r = wait_for(term, lambda r: any(x.strip().startswith("Switches") for x in r))
    cols, rows = term.size()
    bar = r[-9:]  # the help is part of the bar: the border, the input, the help rows, the status line; nothing of it is printed into the conversation
    assert any(x.strip().startswith("Basics") for x in bar) and any("Alt+W web search" in x for x in bar) and any("Ctrl+O" in x for x in bar)
    assert not any("Alt+W web search" in x for x in r[:-9]) and "Esc closes the help" in r[-1]
    assert term.margins()[1] < rows - 4  # the text region gave the rows to the bar
    keys.q.put([Event("esc", "", False)])
    r = wait_for(term, lambda r: not any(x.strip().startswith("Switches") for x in r))
    assert term.margins() == (0, rows - 4) and r[-2].startswith(" ❯") and "/help" in r[-1]  # the bar is the three rows again
    assert sum("Alt+W web search" in x for x in r) == 0  # and the help is gone, not scrolled into the text


def test_slash_commands_are_listed_by_the_picker_not_by_help(env):
    fake, start, tmp = env
    chat, term, keys = start()
    names = [c[0] for c in kt_chat.COMMANDS]
    for gone in ("web", "search", "think", "image"):
        assert gone not in names, gone
    for kept in ("clear", "rewind", "compact", "resume", "fork", "copy", "kv", "model", "retry", "ram clean", "help", "exit"):
        assert kept in names, kept


def test_the_context_meter_warns_at_85_and_suggests_compact_at_95(env):
    fake, start, tmp = env
    chat, term, keys = start(n_ctx=50)
    fake.script([("c", "x")], timings=dict(TM, prompt_n=5, predicted_n=40))  # 45 of 50 = 90%
    ask(term, keys, "q")
    assert "ctx 45/50" in term.rows()[-1]
    # 90%: the status item is yellow (the warning colour), no suggestion yet
    with term.lock:
        row = term.screen.buffer[term.screen.lines - 1]
        col = "".join(row[c].data for c in range(term.screen.columns)).index("ctx 45/50")
        assert row[col].fg == "ffc44d"  # the warning colour of the theme (255, 196, 77), not the dim grey of the other items
    assert not any("/compact" in x for x in term.rows())
    fake.script([("c", "x")], timings=dict(TM, prompt_n=5, predicted_n=43))  # 48 of 50 = 96%
    ask(term, keys, "q2", 2)
    assert any("96% full: /compact" in x for x in term.rows())


@pytest.mark.skipif(os.name != "nt", reason="the RAM panel is for Windows")
def test_ram_panel_and_clean_in_the_chat(env, monkeypatch):
    import kt_ram
    fake, start, tmp = env
    calls = []
    snap = kt_ram.snapshot()
    rep = {"before": dict(snap, avail=9000), "after": dict(snap, avail=9100), "gain_mib": 100, "trimmed": [("chrome.exe", 30, 900)], "dry_run": False, "deep": False}
    chat, term, keys = start(pool_mib=11000, results_dir=str(tmp / "results"), ram_cfg={"allow": ["obs64.exe"]}, ram_runner=lambda deep: (calls.append(deep), rep)[1])
    keys.q.put([Event("alt", "r", False)])
    r = wait_for(term, lambda r: any("the expert pool of kinetrex: 10.7 GiB" in x for x in r))
    assert any(x.strip().startswith("RAM") for x in r) and any(x.strip().startswith("top") for x in r)
    keys.type("/ram clean")
    r = wait_for(term, lambda r: any("1 programs trimmed (nothing closed): available 8.79" in x and "(+100 MiB)" in x for x in r))
    assert any("gain is small" in x for x in r) and calls == [False]
    log = [json.loads(x) for x in (tmp / "results" / "ram_clean.jsonl").read_text().splitlines()]
    assert log[0]["gain_mib"] == 100 and log[0]["trimmed"][0]["name"] == "chrome.exe"
    keys.type("/ram deep")  # the whole standby list: asked once more
    wait_for(term, lambda r: any("Type /ram deep yes to go on" in x for x in r))
    assert calls == [False]


@pytest.mark.skipif(os.name != "nt", reason="the RAM panel is for Windows")
def test_ram_clean_is_the_full_clean_of_rammap_and_says_what_worked(env):
    import kt_ram
    fake, start, tmp = env
    calls = []
    snap = kt_ram.snapshot()
    steps = [("working sets of all programs", True, ""), ("system working set", True, ""), ("modified page list", False, "status 0xC0000061"), ("priority 0 standby list", True, "")]
    full = {"before": dict(snap, avail=8000), "after": dict(snap, avail=9000), "gain_mib": 1000, "steps": steps, "full": True, "deep": False, "ok": True}
    chat, term, keys = start(results_dir=str(tmp / "results"), ram_runner=lambda deep: (calls.append(deep), full)[1])
    keys.type("/ram clean")
    r = wait_for(term, lambda r: "available 7.81" in " ".join(x.strip() for x in r) and "nothing closed" in " ".join(x.strip() for x in r))
    t = " ".join(x.strip() for x in r)
    assert "freed 1.0 GiB" in t and "did not work: modified page list" in t
    assert not any("gain is small" in x for x in r) and "cleaning RAM (nothing is closed)" in t
    keys.type("/ram deep yes")
    wait_for(term, lambda r: " ".join(x.strip() for x in r).count("freed 1.0 GiB") >= 2)
    assert calls == [False, True]
    log = [json.loads(x) for x in (tmp / "results" / "ram_clean.jsonl").read_text().splitlines()]
    assert log[0]["full"] and log[0]["steps"][2] == {"name": "modified page list", "ok": False, "detail": "status 0xC0000061"}


@pytest.mark.skipif(os.name != "nt", reason="the RAM panel is for Windows")
def test_a_declined_administrator_prompt_falls_back_to_your_own_programs(env):
    import kt_ram
    fake, start, tmp = env
    snap = kt_ram.snapshot()
    rep = {"before": dict(snap, avail=9000), "after": dict(snap, avail=9300), "gain_mib": 300, "trimmed": [("chrome.exe", 30, 900), ("code.exe", 31, 500)], "deep": False,
           "fallback": "the administrator prompt was declined"}
    chat, term, keys = start(ram_runner=lambda deep: rep)
    keys.type("/ram clean")
    r = wait_for(term, lambda r: any("2 programs trimmed (nothing closed)" in x for x in r))
    assert any("the administrator prompt was declined: only your own programs were trimmed" in x for x in r)


@pytest.mark.skipif(os.name != "nt", reason="the RAM panel is for Windows")
def test_in_chat_ram_clean_preserves_model_and_cache_while_model_running(env, monkeypatch):
    import kt_ram
    fake, start, tmp = env
    snap = kt_ram.snapshot()
    calls = []
    monkeypatch.setattr(kt_ram, "llama_running", lambda: True)
    monkeypatch.setattr(kt_ram, "smart_clean", lambda deep, **kw: (calls.append((deep, kw)), {
        "before": dict(snap, avail=9000), "after": dict(snap, avail=9450), "gain_mib": 450,
        "full": True, "protect_model": True, "ok": True,
        "steps": [("working sets of other apps and services", True, ""), ("modified page list", True, "")]})[1])
    chat, term, keys = start(results_dir=str(tmp / "results"))
    keys.type("/ram deep yes")
    wait_for(term, lambda r: any("cannot purge while a model is running" in x for x in r))
    keys.type("/ram clean")
    wait_for(term, lambda r: any("freed 0.4 GiB (available 8.79" in x for x in r))
    assert len(calls) == 1 and calls[0][1].get("protect_model") is True


def test_deepseek_v41_native_think_off_and_mid_chat_toggle(tmp_path):
    """DeepSeek-V4.1 uses native enable_thinking=False (no reasoning_effort, no budget-0 forcing) when think=='off'
    and toggles off -> low -> high -> off cleanly without regressing Qwen4/Qwen3.8/Inkling."""
    import http.server, socketserver

    dsv41_tmpl = (
        '{%- set thinking_mode = "thinking" if enable_thinking else "chat" -%}'
        '{%- set effort_map = {"low": 50, "high": 75, "max": 100} -%}'
        '<｜Assistant｜>{%- if thinking_mode == "thinking" -%}<think>{%- else -%}</think>{%- endif -%}'
    )
    props_state = {
        "caps": {"supports_reasoning_effort": True, "reasoning_effort_levels": ["low", "high", "max"]},
        "tmpl": dsv41_tmpl,
    }
    reqs = []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            if self.path == "/props":
                body = json.dumps({
                    "default_generation_settings": {"n_ctx": 16384},
                    "chat_template_caps": props_state["caps"],
                    "chat_template": props_state["tmpl"],
                }).encode()
                self.send_response(200); self.send_header("Content-Type", "application/json"); self.end_headers(); self.wfile.write(body)
        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            reqs.append(json.loads(self.rfile.read(n).decode()))
            self.send_response(200); self.send_header("Content-Type", "text/event-stream"); self.end_headers()
            self.wfile.write(b'data: {"choices":[{"delta":{"content":"ok"}}]}\n\ndata: [DONE]\n\n')

    with socketserver.TCPServer(("127.0.0.1", 0), H) as srv:
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True); t.start()
        try:
            scr = kt_screen.Screen(write=lambda s: None, size_fn=lambda: (80, 24), mode="plain")
            c = kt_chat.Chat(port, tmp_path, model_name="DeepSeek-V4.1-Flash-1017 GSQ-RCO Coder IQ2_XXS", screen=scr)
            assert c._n_ctx() == 16384
            assert c._tmpl_native_off is True and c._off_effort is None
            assert c._effort_changes_token0("off", "low") is True
            assert c._effort_changes_token0("low", "high") is False
            assert c._effort_changes_token0("high", "off") is True

            c._generate("t1")
            assert reqs[-1]["chat_template_kwargs"] == {"enable_thinking": False}
            assert "reasoning_effort" not in reqs[-1] and "reasoning_budget_tokens" not in reqs[-1]

            c.set_think("low"); c._generate("t2")
            assert reqs[-1]["chat_template_kwargs"] == {"enable_thinking": True}
            assert reqs[-1]["reasoning_effort"] == "low" and reqs[-1]["reasoning_budget_tokens"] == 1024

            c.set_think("high"); c._generate("t3")
            assert reqs[-1]["reasoning_effort"] == "low" and reqs[-1]["reasoning_budget_tokens"] == 4096

            c.set_think("off"); c._generate("t4")
            assert reqs[-1]["chat_template_kwargs"] == {"enable_thinking": False}
            assert "reasoning_effort" not in reqs[-1] and "reasoning_budget_tokens" not in reqs[-1]
        finally:
            srv.shutdown()
