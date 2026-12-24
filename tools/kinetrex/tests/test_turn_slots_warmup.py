"""/rewind without reading the conversation again (a ring of slot files saved after each answer), the low-RAM alert and stall status of the working line, the message for a
question that was stopped before the model wrote anything, and the background warm-up of the first question. In-process against the fake server and a pyte screen."""
import os
import sys
import threading
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
sys.path.insert(0, HERE)

import kt_chat  # noqa: E402
import kt_screen  # noqa: E402
import kt_ui  # noqa: E402
from fake_llama import FakeLlama  # noqa: E402
from layout_cases import SPEED, TM  # noqa: E402
from test_layout import Keys, Term, wait_for  # noqa: E402


@pytest.fixture
def env(tmp_path):
    kt_ui.init({"mode": "full"}, {"KT_COLOR": "on", "KT_GLYPHS": "braille"})
    fake = FakeLlama(chunked=True)  # (threaded: a request that waits does not hold up the next one)
    sess = tmp_path / "home" / "sessions"
    sess.mkdir(parents=True, exist_ok=True)
    fake.slot_dir = sess
    started = []

    def start(**kw):
        term, keys = Term(110, 34), Keys()
        scr = kt_screen.Screen(write=term.write, size_fn=term.size, mode="pinned")
        kw.setdefault("ram", False)
        chat = kt_chat.Chat(fake.port, sess, None, screen=scr, inp=lambda: keys, **kw)
        th = threading.Thread(target=chat.run, daemon=True)
        th.start()
        started.append((th, keys))
        wait_for(term, lambda r: any("ready." in x for x in r))
        return chat, term, keys, th

    yield fake, start, sess
    for th, keys in started:
        keys.ctrl("c")
        th.join(5)
    fake.close()


def until(pred, timeout=6.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if pred():
            return True
        time.sleep(0.02)
    return False


def ask(fake, term, keys, chat, text, answer, nth):
    fake.script([("c", answer)], timings=TM)
    keys.type(text)
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= nth)
    if chat._turn_slots_on:  # (the snapshot is written in the background, after the speed line)
        assert until(lambda: any(e["n"] == len(chat.messages) for e in chat._turn_slots))


def turn_files(sess):
    return sorted((p.name for p in sess.glob("turn_*.bin")), key=lambda s: int(s.rsplit("_", 1)[1][:-4]))


# ------------------------------------------------------------------------------------------------ /rewind loads the server's memory


def test_rewind_loads_the_snapshot_taken_before_the_question(env):
    fake, start, sess = env
    chat, term, keys, th = start(turn_slots=True)
    for i in (1, 2, 3):
        ask(fake, term, keys, chat, f"Q{i}", f"A{i}", i)
    assert [n for a, n in fake.slot_calls if a == "save"] == [f"turn_{chat.chat_id}_{k}.bin" for k in (2, 4, 6)]
    assert turn_files(sess) == [f"turn_{chat.chat_id}_{k}.bin" for k in (2, 4, 6)]
    keys.type("/rewind 1")  # before Q3: the memory after A2 (4 messages)
    wait_for(term, lambda r: any("rewound 1 turn" in x for x in r))
    assert ("restore", f"turn_{chat.chat_id}_4.bin") in fake.slot_calls
    assert [m["content"] for m in chat.messages] == ["Q1", "A1", "Q2", "A2"]
    assert chat.ctx_used == 7  # what the server says it loaded
    assert any("0 read again" in x for x in term.rows())
    assert turn_files(sess) == [f"turn_{chat.chat_id}_{k}.bin" for k in (2, 4)]  # the snapshot of the turn that is gone is deleted
    # the next question goes on from the restored memory: the history is Q1 A1 Q2 A2 and the new question
    ask(fake, term, keys, chat, "Q3b", "A3b", 1)  # (the screen was drawn again by the rewind: no speed lines of the old answers)
    assert [m["content"] for m in fake.requests[-1]["messages"]] == ["Q1", "A1", "Q2", "A2", "Q3b"]
    assert turn_files(sess)[-1] == f"turn_{chat.chat_id}_6.bin"


def test_rewind_falls_back_to_reading_again_when_the_snapshot_is_missing_or_stale(env):
    fake, start, sess = env
    chat, term, keys, th = start(turn_slots=True)
    for i in (1, 2, 3):
        ask(fake, term, keys, chat, f"Q{i}", f"A{i}", i)
    (sess / f"turn_{chat.chat_id}_4.bin").unlink()  # the file is gone
    keys.type("/rewind 1")
    wait_for(term, lambda r: any("rewound 1 turn" in x for x in r))
    assert not any(a == "restore" for a, _ in fake.slot_calls)
    assert [m["content"] for m in chat.messages] == ["Q1", "A1", "Q2", "A2"] and not any("0 read again" in x for x in term.rows())
    # a conversation that is not the one the snapshot was taken of is not loaded either
    chat.messages[0]["content"] = "something else"
    keys.type("/rewind 1")
    assert until(lambda: len(chat.messages) == 2)
    time.sleep(0.3)
    assert not any(a == "restore" for a, _ in fake.slot_calls)
    assert [m["content"] for m in chat.messages] == ["something else", "A1"]


def test_the_ring_keeps_the_last_three_snapshots_only(env):
    fake, start, sess = env
    chat, term, keys, th = start(turn_slots=True)
    for i in (1, 2, 3, 4, 5):
        ask(fake, term, keys, chat, f"Q{i}", f"A{i}", i)
    assert turn_files(sess) == [f"turn_{chat.chat_id}_{k}.bin" for k in (6, 8, 10)]
    assert [e["n"] for e in chat._turn_slots] == [6, 8, 10]


def test_no_snapshots_when_they_are_not_asked_for(env):
    """--attach (and the tests) start the chat without turn_slots: the server's slots are not touched at all"""
    fake, start, sess = env
    chat, term, keys, th = start()
    ask(fake, term, keys, chat, "Q1", "A1", 1)
    ask(fake, term, keys, chat, "Q2", "A2", 2)
    keys.type("/rewind 1")
    wait_for(term, lambda r: any("rewound 1 turn" in x for x in r))
    assert fake.slot_calls == [] and turn_files(sess) == []


def test_a_server_without_slots_switches_the_snapshots_off(env):
    fake, start, sess = env
    fake.slot_dir = None
    chat, term, keys, th = start(turn_slots=True)
    orig = chat._slot

    def refusing(action, filename=None, timeout=600):
        if action == "save":
            return {"error": {"message": "slots are not enabled"}}
        return orig(action, filename, timeout)
    chat._slot = refusing
    fake.script([("c", "A1")], timings=TM)
    keys.type("Q1")
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 1)
    assert until(lambda: not chat._turn_slots_on) and chat._turn_slots == []


# ------------------------------------------------------------------------------------------------ the snapshot files do not pile up


def test_clear_and_exit_delete_the_snapshot_files(env):
    fake, start, sess = env
    chat, term, keys, th = start(turn_slots=True)
    ask(fake, term, keys, chat, "Q1", "A1", 1)
    ask(fake, term, keys, chat, "Q2", "A2", 2)
    assert len(turn_files(sess)) == 2
    keys.type("/clear")
    wait_for(term, lambda r: any("ready." in x for x in r) and not any("Q2" in x for x in r))
    assert turn_files(sess) == [] and chat._turn_slots == []
    ask(fake, term, keys, chat, "Q3", "A3", 1)
    assert len(turn_files(sess)) == 1
    keys.ctrl("c")  # the chat ends
    th.join(5)
    assert not th.is_alive() and turn_files(sess) == []


def test_a_server_restart_deletes_the_snapshot_files(env):
    fake, start, sess = env
    chat, term, keys, th = start(turn_slots=True)
    ask(fake, term, keys, chat, "Q1", "A1", 1)
    assert len(turn_files(sess)) == 1
    chat._wait_ready = lambda wait, **kw: wait()  # (the loop of the chat reads the keys: this test does not wait on the bar)
    chat._run_server_restart(lambda: {"ok": True}, "Restarting")  # /model, /kv and the pool restart go through this
    assert turn_files(sess) == [] and chat._turn_slots == []


# ------------------------------------------------------------------------------------------------ low RAM


def test_low_ram_is_said_before_the_question_and_nothing_is_cleaned(env, monkeypatch):
    fake, start, sess = env
    monkeypatch.setattr(kt_chat, "avail_ram_mib", lambda: 120)
    cleaned = []
    chat, term, keys, th = start(ram=True, ram_runner=lambda deep: cleaned.append(deep) or {})
    fake.script([("c", "A1")], timings=TM)
    keys.type("Q1")
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 1)
    rows = " ".join(term.rows())
    assert "RAM critically low: 120 MiB free" in rows and "/ram clean" in rows
    assert cleaned == []  # the policy: nothing of other programs is cleaned behind the user's back
    # Second turn still <= 150 MiB must NOT spam the inline warning again
    fake.script([("c", "A2")], timings=TM)
    keys.type("Q2")
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 2)
    assert " ".join(term.rows()).count("RAM critically low: 120 MiB free") == 1


def test_warn_zone_180_is_footer_only(env, monkeypatch):
    fake, start, sess = env
    monkeypatch.setattr(kt_chat, "avail_ram_mib", lambda: 180)
    chat, term, keys, th = start(ram=True)
    fake.script([("c", "A1")], timings=TM)
    keys.type("Q1")
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 1)
    assert chat.ram_low
    assert "critically low" not in " ".join(term.rows())
    assert "ram low 0.2G free" in term.rows()[-1] and "/ram clean" in term.rows()[-1]


def test_enough_ram_says_nothing(env, monkeypatch):
    fake, start, sess = env
    monkeypatch.setattr(kt_chat, "avail_ram_mib", lambda: 6000)
    chat, term, keys, th = start(ram=True)
    fake.script([("c", "A1")], timings=TM)
    keys.type("Q1")
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 1)
    assert "critically low" not in " ".join(term.rows())


def test_a_silent_answer_with_low_ram_shows_stalled_and_stop_says_why(env, monkeypatch):
    fake, start, sess = env
    monkeypatch.setattr(kt_chat, "avail_ram_mib", lambda: 90)
    monkeypatch.setattr(kt_chat, "STALL_SECS", 0.4)
    chat, term, keys, th = start(ram=True)
    fake.script([("c", "late", 6.0)], timings=TM)  # the server says nothing for 6 s
    keys.type("Q1")
    wait_for(term, lambda r: any("stalled (low RAM 90 MiB)" in x and "/ram clean" in x for x in r), timeout=6)
    assert chat._stall_low_ram
    keys.ctrl("c")  # Ctrl+C stops the answer
    wait_for(term, lambda r: any("stopped: the model had written nothing and the RAM is critically low" in x for x in r), timeout=6)
    assert chat.messages == []  # the question was not kept


def test_a_silent_answer_with_enough_ram_is_not_called_stalled(env, monkeypatch):
    fake, start, sess = env
    monkeypatch.setattr(kt_chat, "avail_ram_mib", lambda: 5000)
    monkeypatch.setattr(kt_chat, "STALL_SECS", 0.3)
    chat, term, keys, th = start(ram=True)
    fake.script([("c", "late", 1.5)], timings=TM)
    keys.type("Q1")
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 1, timeout=8)
    assert not chat._stall_low_ram and "stalled" not in " ".join(term.rows())


def test_the_stall_label_goes_when_the_server_answers(env, monkeypatch):
    fake, start, sess = env
    monkeypatch.setattr(kt_chat, "avail_ram_mib", lambda: 90)
    monkeypatch.setattr(kt_chat, "STALL_SECS", 0.3)
    chat, term, keys, th = start(ram=True)
    fake.script([("c", "late answer", 1.5)], timings=TM)
    keys.type("Q1")
    wait_for(term, lambda r: any("stalled (low RAM" in x for x in r), timeout=6)
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 1, timeout=8)
    assert "stalled" not in " ".join(term.rows()) and chat.messages[-1]["content"] == "late answer"


def test_stopping_before_the_first_token_is_no_longer_silent(env):
    fake, start, sess = env
    chat, term, keys, th = start()
    fake.script([("c", "late", 5.0)], timings=TM)
    keys.type("Q1")
    wait_for(term, lambda r: any("Q1" in x for x in r) and len(fake.requests) == 1)
    keys.ctrl("c")
    wait_for(term, lambda r: any("stopped before the model wrote anything" in x for x in r), timeout=6)
    assert chat.messages == []


# ------------------------------------------------------------------------------------------------ the warm-up of the first question


def test_warmup_is_one_token_in_the_background_and_not_part_of_the_conversation(env):
    fake, start, sess = env
    chat, term, keys, th = start(warmup=True)
    assert until(lambda: len(fake.requests) == 1)
    w = fake.requests[0]
    assert w["max_tokens"] == 1 and w["messages"] == [{"role": "user", "content": "Hi"}] and "tools" not in w
    assert until(lambda: chat._warm["state"] == "done")
    assert chat.messages == []
    fake.script([("c", "A1")], timings=TM)
    keys.type("the real question")
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 1)
    assert [m["content"] for m in fake.requests[1]["messages"]] == ["the real question"]  # no trace of the warm-up
    assert [m["content"] for m in chat.messages] == ["the real question", "A1"]


def test_the_first_question_aborts_the_warmup_and_does_not_wait_for_it(env):
    fake, start, sess = env
    fake.script([("c", "A1")], timings=TM).then([("c", "w", 4.0)])  # the first request (the warm-up) takes 4 s to say anything
    chat, term, keys, th = start(warmup=True)
    assert until(lambda: len(fake.requests) == 1)
    assert chat._warm["state"] == "running"
    t0 = time.time()
    keys.type("hello")
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 1, timeout=3)
    assert time.time() - t0 < 2.5  # the question did not wait for the 4 s of the warm-up
    assert until(lambda: chat._warm["state"] == "cancelled")
    assert [m["content"] for m in chat.messages] == ["hello", "A1"]
    assert [m["content"] for m in fake.requests[1]["messages"]] == ["hello"]


def test_a_command_or_the_end_aborts_the_warmup_too(env):
    fake, start, sess = env
    fake.script([("c", "A1")], timings=TM).then([("c", "w", 4.0)])
    chat, term, keys, th = start(warmup=True)
    assert until(lambda: len(fake.requests) == 1) and chat._warm["state"] == "running"
    keys.type("/help")
    assert until(lambda: chat._warm["state"] == "cancelled")
    assert chat.messages == [] and chat._warm["thread"] is None
    # ending the chat while it runs
    fake2_chat, term2, keys2, th2 = start(warmup=True)
    assert until(lambda: fake2_chat._warm["state"] in ("running", "done"))
    keys2.ctrl("c")
    th2.join(5)
    assert not th2.is_alive() and fake2_chat._warm["thread"] is None


def test_no_warmup_unless_asked_for(env):
    """the default (and --attach, which never asks): the server sees nothing until the first question"""
    fake, start, sess = env
    chat, term, keys, th = start()
    time.sleep(0.6)
    assert fake.requests == [] and chat._warm["thread"] is None


def test_no_warmup_when_the_ram_is_critically_low(env, monkeypatch):
    fake, start, sess = env
    monkeypatch.setattr(kt_chat, "avail_ram_mib", lambda: 100)
    chat, term, keys, th = start(warmup=True, ram=True)
    time.sleep(0.6)
    assert fake.requests == []


def test_compact_clears_snapshots_and_prewarms_cache_and_ctx(env):
    fake, start, sess = env
    chat, term, keys, th = start(warmup=True, turn_slots=True)
    assert until(lambda: chat._warm["state"] == "done")
    ask(fake, term, keys, chat, "Q1", "A1", 1)
    assert len(turn_files(sess)) == 1
    fake.then([("c", "- summary of Q1/A1")], timings=TM).then([("c", ".")], timings={"cache_n": 18, "prompt_n": 6, "predicted_n": 1})
    keys.type("/compact")
    wait_for(term, lambda r: any("pre-warming cache in the background" in x for x in r))
    assert turn_files(sess) == [] and chat._turn_slots == []
    assert until(lambda: chat._warm["state"] == "done" and chat.ctx_used == 24)
    w = fake.requests[-1]
    assert w["max_tokens"] == 1 and "tools" not in w
    assert [m["role"] for m in w["messages"]] == ["user", "assistant", "user"]
    assert w["messages"][-1]["content"] == "." and "summary of Q1/A1" in w["messages"][0]["content"]
    assert len(chat.messages) == 2
    ask(fake, term, keys, chat, "Q2", "A2", 2)
    assert [m["role"] for m in fake.requests[-1]["messages"]] == ["user", "assistant", "user"]
    assert fake.requests[-1]["messages"][-1]["content"] == "Q2"


def test_question_after_compact_aborts_slow_prewarm(env):
    fake, start, sess = env
    chat, term, keys, th = start(warmup=True)
    assert until(lambda: chat._warm["state"] == "done")
    ask(fake, term, keys, chat, "Q1", "A1", 1)
    fake.script([("c", "A2")], timings=TM)
    fake.then([("c", "- summary")], timings=TM).then([("c", "w", 4.0)], timings={"cache_n": 20, "prompt_n": 5, "predicted_n": 1})
    keys.type("/compact")
    wait_for(term, lambda r: any("pre-warming cache in the background" in x for x in r))
    assert until(lambda: len(fake.requests) == 4 and chat._warm["state"] == "running")
    t0 = time.time()
    keys.type("Q2")
    wait_for(term, lambda r: sum(bool(SPEED.search(x)) for x in r) >= 2, timeout=3)
    assert time.time() - t0 < 2.5
    assert until(lambda: chat._warm["state"] == "cancelled")
    assert [m["content"] for m in fake.requests[-1]["messages"][-1:]] == ["Q2"]
