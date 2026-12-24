"""kt_chat - the chat of `kinetrex chat`, stdlib only: the reply streamed from llama-server, and under every reply the REAL speed of that reply (tokens/s from the
server's own timings). No made-up numbers. Everything is drawn through one kt_screen.Screen, there is no other print path.

  layouts  pinned (Windows Terminal, VS Code, any pseudo console): the text scrolls in rows 1..H-3, the bar (border, input, status) stands at the bottom rows,
           the model answers in a thread so the bar stays alive and Ctrl+C stops the answer; simple (the classic console window): the prompt box follows the
           text; line (--no-anim): no cursor movement at all; plain (a pipe): no bar, no colour
  you type, Enter sends      "/" lists the commands (Up/Down, Tab, Enter); /help is the same with the keys, Esc closes it; Esc or Ctrl+C while it answers stops
                             the answer, Ctrl+C at the prompt quits
  switches   Alt+W: the model may search the web (DuckDuckGo by default; only then does anything leave the laptop);
             Alt+T: thinking off / low / mid / high / max with the engine's own budget of 1024 / 2048 / 4096 / 8192 tokens (off by default: faster answers). The thinking
             is folded to 'Thought for N s'; Ctrl+O shows it
             Alt+V: the image on the clipboard goes with the next question;  Alt+K: more context (another cache type, the server restarts)
The conversation is sent in full every turn: llama-server keeps the processed prefix, so a follow-up does not read the earlier text again.
"""

import contextlib
import hashlib
import http.client
import json
import os
import queue
import re
import shutil
import socket
import sys
import threading
import time
import webbrowser

import kt_image
import kt_md
import kt_reload
import kt_screen
import kt_search
import kt_smooth
import kt_ui

THINK_ORDER = ("off", "low", "mid", "high", "max")
FEEDBACK_URL = "https://kinet-rex.pages.dev/#feedback"
THINK_BUDGETS = {"low": 1024, "mid": 2048, "high": 4096, "max": 8192}  # thinking tokens before the answer (config: think.low/mid/high/max)
THINK_CUTOFF_MSG = "\n\nOkay, I'm ready—let me write the full, complete response cleanly from the beginning now.\n"
THINK_EFFORT = {"minimal": "minimal", "low": "low", "mid": "medium", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "max"}
_EFFORT_RANK = {"minimal": 0, "low": 1, "medium": 2, "high": 3, "xhigh": 4, "max": 5}
_EFFORT_PREFS = {
    "minimal": ("minimal", "low", "medium", "high", "xhigh", "max"),
    "low": ("low", "minimal", "medium", "high", "xhigh", "max"),
    "medium": ("medium", "high", "low", "xhigh", "max", "minimal"),
    "high": ("high", "medium", "xhigh", "max", "low", "minimal"),
    "xhigh": ("xhigh", "max", "high", "medium", "low", "minimal"),
    "max": ("max", "xhigh", "high", "medium", "low", "minimal"),
}
KV_CYCLE = ("q8", "lowloss", "q4")  # Alt+K: the cache types in the order of the context they leave room for
KV_COST = {"q8": "the default cache", "lowloss": "K q8, V q4: perplexity +1.0% at 8k", "q4": "K and V q4: perplexity +1.8% at 8k"}

LOW_RAM_WARN_MIB = 200   # free RAM under this: quiet amber warning right in the footer (`ram low X.XG free · /ram clean`)
LOW_RAM_CRIT_MIB = 150   # free RAM at/under this: escalate once to an inline critical line (resets once RAM recovers above LOW_RAM_WARN_MIB)
LOW_RAM_STALL_MIB = 300  # an answer that shows no sign of life for STALL_SECS while the free RAM is under this is called stalled (also gates background warmup)
STALL_SECS = 15
TURN_SLOTS_KEEP = 3      # /rewind: snapshots of the server's memory of the conversation kept (slot files in the sessions folder, 0.4-0.6 GiB each on a hybrid model)
TURN_SLOT_MIN_FREE_GIB = 4  # no snapshot when the disk has less free space than this


def visible_commands():
    """the slash commands shown in the picker: hides dev-only /reload in compiled builds"""
    if kt_ui.is_compiled():
        return [c for c in COMMANDS if c[0] != "reload"]
    return list(COMMANDS)
COMMANDS = [("clear", "", "start a new conversation"),
            ("rewind", "", "take the last question and its answer back"),
            ("compact", "", "summarize the chat to free up context"),
            ("resume", "[N|delete N]", "resume or delete a saved chat (Ctrl+D deletes)"),
            ("fork", "", "continue in a copy of this chat; original stays saved"),
            ("copy", "[code [N]|FILE]", "copy the last answer (/copy code copies last code block)"),
            ("copy code", "[N|FILE]", "copy the last code block (or block N, or save to FILE)"),
            ("kv", "[CTX] [f16|q8|lowloss|q4]", "pick context size and cache type (model restarts)"),
            ("model", "[N|NAME]", "switch model (shows your models folder)"),
            ("retry", "", "regenerate the last answer"),
            ("ram clean", "", "free RAM safely (Alt+R shows RAM status)"),
            ("reload", "[force]", "reload chat code while the model stays running"),
            ("help", "", "keys and shortcuts; Esc closes it"),
            ("exit", "", "leave the chat")]
MOVED = {"web": "web search is a switch: Alt+W", "search": "web search is a switch: Alt+W (the model searches by itself when it needs to)",
         "think": "thinking is a switch: Alt+T (off, low, mid, high, max)", "image": "paste the image with Alt+V, or put @file.png in the question"}
# /help: easy, scannable guide (commands are in /)
HELP = [("Basics", "type / for commands · Enter sends · Shift+Enter new line · Esc stops · Ctrl+C quits"),
        ("Switches", "Alt+W web search · Alt+T thinking · Alt+V paste image · Alt+R RAM · Alt+F feedback · Ctrl+O fold/open"),
        ("Context & Chats", "/kv picks context & cache · /compact frees context · /resume loads chats · /rewind steps back"),
        ("Copy & Files", "/copy copies last answer · /copy code copies last code block · @file.png sends image"),
        ("Scroll", "wheel or PgUp/PgDn scroll · Ctrl+Down bottom, Ctrl+Up top · Alt+M drag-select text")]
# how a model writes a tool call when the server did not take it as one (after the searches allowed, when no tool is offered any more): it is not an answer, it is never drawn.
# From the chat templates of the models here: Qwen3.8, Qwen3-Next and Laguna write <tool_call> (Qwen3.8 also <function=), the LFM2.5 models <|tool_call_start|>[web_search(...)]
TOOL_MARKS = ("<tool_call>", "<function=", "<|tool_call_start|>")
MAX_WEB_SEARCHES = 10
LAST_SEARCH = ("\n\n(That was the last web search allowed for this turn. Do not call web_search again for this turn: write the answer now, in plain text, from what you found above, "
               "and say what you could not find.)")
FINAL_NUDGE = ("You have used the web searches you were allowed for this turn. Do not call any tool: answer the question now, in plain text, from the search results above, "
               "and say what you could not find.")
COMPACT_ASK = ("Summarize our conversation so far in at most 12 short bullet points: the facts, decisions, names, code and open questions that matter for "
               "going on. Write only the summary.")


FENCE = re.compile(r"( *)(`{3,}|~{3,})(.*)")


def code_blocks(text):
    """the fenced code blocks of an answer, found by the rules the screen draws them by (``` or ~~~, any indent, a closing fence at least as long): [(language, code, closed)].
    The code is what the model wrote, whole lines (the screen clips long ones); closed is False when the answer ended inside the block (it was cut off)"""
    blocks, cur, lang, fence = [], None, "", None
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if cur is None:
            m = FENCE.fullmatch(line)
            if m:
                info = m.group(3).split()
                cur, lang, fence = [], (info[0].strip("{}.").lower() if info else ""), (m.group(2)[0], len(m.group(2)), len(m.group(1)))
            continue
        ch, n, ind = fence
        if re.fullmatch(" {0,%d}%s{%d,}[ \t]*" % (ind + 3, re.escape(ch), n), line):
            blocks.append((lang, "\n".join(cur) + "\n", True))
            cur = None
        else:
            cur.append(line[min(ind, len(line) - len(line.lstrip(" "))):])  # the indent of the opening fence is not part of the code
    if cur is not None:
        blocks.append((lang, "\n".join(cur), False))
    return blocks


def cut_markup(text):
    """the text before the first tool-call markup in it (all of it when there is none)"""
    cuts = [text.find(m) for m in TOOL_MARKS if m in text]
    return text[:min(cuts)].rstrip() if cuts else text


def set_clipboard(text):
    """put text on the Windows clipboard (stdlib ctypes); raises OSError when that is not possible"""
    import ctypes
    from ctypes import wintypes
    k, u = ctypes.windll.kernel32, ctypes.windll.user32
    k.GlobalAlloc.restype, k.GlobalAlloc.argtypes = ctypes.c_void_p, [wintypes.UINT, ctypes.c_size_t]
    k.GlobalLock.restype, k.GlobalLock.argtypes = ctypes.c_void_p, [ctypes.c_void_p]
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    u.OpenClipboard.argtypes = [wintypes.HWND]
    u.SetClipboardData.argtypes, u.SetClipboardData.restype = [wintypes.UINT, ctypes.c_void_p], ctypes.c_void_p
    data = (text.replace("\r\n", "\n").replace("\n", "\r\n") + "\0").encode("utf-16-le")
    h = k.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
    if not h:
        raise OSError("no memory for the clipboard")
    ptr = k.GlobalLock(h)
    ctypes.memmove(ptr, data, len(data))
    k.GlobalUnlock(h)
    if not u.OpenClipboard(None):
        raise OSError("the clipboard is busy")
    try:
        u.EmptyClipboard()
        if not u.SetClipboardData(13, h):  # CF_UNICODETEXT
            raise OSError("the clipboard refused the text")
    finally:
        u.CloseClipboard()


def clipboard_image():
    """the images on the Windows clipboard, as files (Alt+V): a screenshot or a copied picture is saved as a PNG in the temp folder (Pillow), pictures copied in the Explorer
    come as their own paths. [] when there is no image there; OSError (one line) when it cannot be read"""
    try:
        from PIL import ImageGrab
    except ImportError:
        raise OSError("clipboard images could not be decoded (Pillow is unavailable)") from None
    try:
        data = ImageGrab.grabclipboard()
    except Exception as e:  # noqa: BLE001  (the clipboard is busy, or holds something Pillow cannot read)
        raise OSError(f"the clipboard could not be read ({type(e).__name__})") from None
    if data is None:
        return []
    if isinstance(data, (list, tuple)):  # file names (copied in the Explorer)
        return [str(p) for p in data if os.path.splitext(str(p))[1].lower() in kt_image.FORMATS]
    import tempfile
    path = os.path.join(tempfile.gettempdir(), f"kinetrex-clip-{int(time.time() * 1000)}.png")
    data.save(path, "PNG")
    return [path]


def modern_terminal():
    """a terminal known to handle scroll regions and cursor movement well: one that hosts the console through a pseudo console (Windows Terminal, VS Code, ...;
    told by the console window itself, because Windows Terminal as the default terminal does NOT set WT_SESSION), one that says so in the environment
    (WT_SESSION, TERM_PROGRAM, ConEmu), a non-Windows terminal"""
    e = os.environ
    if e.get("WT_SESSION") or e.get("TERM_PROGRAM") in ("vscode", "WezTerm", "ghostty", "iTerm.app") or e.get("ConEmuANSI") == "ON" or os.name != "nt":
        return True
    return kt_screen.console_kind() == "conpty"


def default_layout():
    """pinned where the terminal can do it, simple in the classic console window, line when the animation is off (no cursor movement), plain for a pipe;
    KT_LAYOUT=pinned|simple|line chooses"""
    if not (sys.stdout.isatty() and sys.stdin.isatty() and kt_ui.state["vt"]):  # a pipe on either side: plain lines, no keyboard handling
        return "plain"
    forced = os.environ.get("KT_LAYOUT")
    if forced in ("pinned", "simple", "line"):
        return forced
    if kt_ui.state["anim"] != "on":
        return "line"
    return "pinned" if modern_terminal() else "simple"


def short_k(n):
    """a token count for the status line: 950, 1.2k, 16k (k = 1024)"""
    n = int(n or 0)
    if n < 1000:
        return str(n)
    v = n / 1024
    return f"{v:.0f}k" if v >= 10 or abs(v - round(v)) < 0.05 else f"{v:.1f}k"


def kv_label(k, v=None):
    """'q8' for a q8_0/q8_0 cache, 'q8/q4' for K q8_0 and V q4_0"""
    s = [t.replace("_0", "").replace("_1", "") for t in (k, v or k)]
    return s[0] if s[0] == s[1] else f"{s[0]}/{s[1]}"


def avail_ram_mib():
    """the RAM that is available now (Windows: GlobalMemoryStatusEx, what Task Manager calls available), MiB; None when it cannot be read"""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class MEM(ctypes.Structure):
                _fields_ = [("len", wintypes.DWORD), ("load", wintypes.DWORD), ("total", ctypes.c_ulonglong), ("avail", ctypes.c_ulonglong)] + \
                           [(f"x{i}", ctypes.c_ulonglong) for i in range(5)]
            m = MEM()
            m.len = ctypes.sizeof(m)
            return m.avail >> 20 if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None
        with open("/proc/meminfo", encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) >> 10
    except Exception:
        pass
    return None


class ThinkSplit:
    """the <think> ... </think> tags in a stream of content: exactly those two, nothing else is ever taken for reasoning. feed(text) returns [(kind, text)], kind "r" for what
    is inside a pair and "c" for the rest. An opening tag counts at the start of the reply or of a line (a <think> inside a sentence is text), a closing tag only inside a pair
    (a lone </think> is text). The few characters that may be the start of a tag wait for the next piece; the same text gives the same result however it is cut."""
    OPEN, CLOSE = "<think>", "</think>"

    def __init__(self):
        self.inside = False
        self.hold = ""     # characters that may be the start of a tag
        self.tag = ""      # the tag they would be the start of
        self.bol = True    # only blanks since the start of the line (or of the reply)

    def _emit(self, out, s):
        kind = "r" if self.inside else "c"
        if out and out[-1][0] == kind:
            out[-1][1] += s
        else:
            out.append([kind, s])
        self.bol = s.endswith("\n") or (self.bol and not s.strip(" \t"))

    def feed(self, text):
        out = []
        for ch in text:
            while True:
                if self.hold:
                    cand = self.hold + ch
                    if self.tag.startswith(cand):
                        if cand == self.tag:
                            self.inside = not self.inside
                            self.hold = ""
                            self.bol = False if self.inside else self.bol
                        else:
                            self.hold = cand
                        break
                    held, self.hold = self.hold, ""  # not a tag after all: it was text, and this character is looked at again
                    self._emit(out, held)
                    continue
                if ch == "<" and (self.inside or self.bol):
                    self.tag = self.CLOSE if self.inside else self.OPEN
                    self.hold = "<"
                    break
                self._emit(out, ch)
                break
        return [(k, s) for k, s in out]

    def finish(self):
        out = []
        if self.hold:
            held, self.hold = self.hold, ""
            self._emit(out, held)
        return [(k, s) for k, s in out]


class Chat:
    # /reload builds the chat of the new code from the arguments of this one and gives it the state in RELOAD_KEEP; everything else is made again by its constructor (the screen, the
    # threads, what comes from the arguments). Every attribute is in one of the two lists: a test fails for one that is in neither, so a new attribute has to be decided on
    RELOAD_KEEP = ("fork_mark", "_sys_mode", "_effort_mode", "_effort_levels", "_off_effort", "_supports_system", "_tmpl_is_flint", "_tmpl_is_inkling", "_has_enable_thinking",
                   "_tmpl_prefix_thinking", "_tmpl_native_off", "_effort_lock", "think_open", "thoughts", "refused", "kv_loader", "kv_type", "ctx_fits", "_kv_pending", "vision_loader", "vision", "images", "prefill_tps",
                   "pool_mib", "pool_loader", "experts_mib", "web", "web_told", "think", "sources", "last_reasoning", "last_timings", "last_stopped", "last_ttft", "chat_id", "extra", "n_ctx", "ctx_used", "kv",
                   "ram_low", "ram_others", "_ram", "name", "messages", "last_text", "finish", "t_end", "n_answers", "mouse", "model_loader", "model_list", "model_id", "models_dir", "model_name", "_vision_loader0", "_turn_slots")
    RELOAD_FRESH = ("host", "port", "clip_set", "_flash", "quit_confirm", "_quit_at", "_ruled", "_banner_at", "_notes", "_note_mark", "_del_count", "_last_pv_t", "_turn_snapshot", "farewell", "api_key", "folds", "_marks", "_live_toggle",
                    "paste_image", "ram_runner", "autosave_on", "image_cfg", "deep_ok", "ram_cfg", "ram_note", "results_dir", "offline", "search_cfg", "think_budgets", "_after_notes",
                    "ram_reserve", "_ram_base", "_ram_loading", "_ram_crit_shown", "_t_ram", "dir", "title", "scr", "smooth", "smooth_delay", "trace_path", "hide_thinking", "line_numbers", "spinner",
                    "trace", "_inp_factory", "inp", "bar", "_cancel", "_sock", "ram_on", "_ctor", "_reload_requested", "_reload_names", "_reload_note", "_reload_tail", "_history_keep",
                    "server_log", "_turn_slots_on", "_turn_lock", "_turn_save", "_turn_swept", "warmup_on", "_warm", "_stall_low_ram")

    def __init__(self, port, sessions_dir, name=None, title="rex", screen=None, max_width=None, layout=None, first_row=1, inp=None, smooth=None, trace=None, hide_thinking=False,
                 line_numbers=False, spinner=None, kv=None, ram=True, offline=False, search=None, think_budgets=None, pool_mib=None, ram_low=None,
                 ram_cfg=None, results_dir=None, deep=False, image_cfg=None, autosave=False, vision_loader=None, api_key=None,
                 model_name=None, show_thinking=False, kv_loader=None, kv_type=None, ctx_fits=None, paste_image=None, ram_runner=None, fullscreen=False, mouse=True, clip_set=None, quit_confirm=False,
                 ram_others=None, ram_reserve=None, model_loader=None, model_list=None, model_id=None, models_dir=None, server_log=None,
                 pool_loader=None, experts_mib=None, turn_slots=False, warmup=False):
        self._ctor = {k: v for k, v in locals().items() if k not in ("self", "__class__")}  # (the arguments: /reload makes the chat of the new code from them)
        self.server_log = server_log
        self._turn_slots_on = bool(turn_slots)  # /rewind: after each answer the server's memory of the conversation is saved to a slot file (a ring of TURN_SLOTS_KEEP), so a rewind loads it instead of reading everything again
        self._turn_slots = []     # [{"n": messages the snapshot covers, "name": slot file, "fp": fingerprint of those messages, "meta": (model, ctx, cache)}], oldest first
        self._turn_lock = threading.Lock()
        self._turn_save = None    # the thread that saves a snapshot now
        self._turn_swept = False  # the leftovers of a chat that did not end cleanly were looked for
        self.warmup_on = bool(warmup)  # a one-token request in the background while the first question is typed (stopped the moment anything is sent)
        self._warm = {"thread": None, "sock": None, "cancel": threading.Event(), "state": None}
        self._stall_low_ram = False  # the last answer showed no sign of life while the free RAM was critically low
        self.host, self.port = "127.0.0.1", port
        self.clip_set = clip_set or set_clipboard  # (text) puts text on the clipboard: what the mouse selected goes there; a test gives its own
        self._flash = None        # (text, until, style): a word in the status line that goes by itself ("copied 120 characters"); the style is "on" if left out
        self.quit_confirm = bool(quit_confirm)  # Ctrl+C at the prompt: the first press only warns (or clears what was typed), the second within 3 s quits
        self._quit_at = None      # when the first Ctrl+C was pressed
        self.mouse = bool(mouse)  # fullscreen: the mouse wheel scrolls the conversation (Alt+M gives the mouse back to the terminal: selecting text, right-click paste)
        self.fork_mark = ""       # " (fork)" in the title of a conversation that was made by /fork
        self._ruled = False       # the rule between the notices of the start and the first question has been drawn
        self._banner_at = None    # (fullscreen) the number of the first row of the banner on the screen (Screen.row_mark): its facts line is changed when the context changes
        self._notes = False       # the notes about the switches (web search, thinking, the mouse) stand together: the last thing written is one of them
        self._note_mark = None    # {"row": int, "span": int} of the single-line switch note updated in-place
        self._del_count = 0       # consecutive deleted conversations in the current /resume session (updates one line in-place)
        self._last_pv_t = 0.0     # timestamp of the last non-final thinking preview repaint
        self.farewell = []        # [(text, style)] said after the chat has given the screen back (what the fullscreen chat would say on its alternate screen is gone with it)
        self.api_key = api_key  # the server was started with --api-key (the chat's own server always is): every request carries it
        self.model_name = model_name  # what the model is told it is (the system message): its own name, whatever the model file is
        self._sys_mode = "system"  # "user" once a chat template refused the system role: the same words then go in front of the first question
        self._effort_mode = "auto"  # auto-adapts if a chat template rejects requested reasoning_effort levels
        self._effort_levels = None
        self._off_effort = "none"  # sent when think=="off" (needed by Inkling-2-Mini; auto-cleared if a template rejects "none")
        self._supports_system = True
        self._tmpl_is_flint = False
        self._tmpl_is_inkling = False
        self._has_enable_thinking = None
        self._tmpl_prefix_thinking = False
        self._tmpl_native_off = False
        self._effort_lock = None  # {"thinking": bool, "effort": str|None} locked on Turn 1 so token ~5 never mutates mid-chat
        self._turn_snapshot = None
        self.think_open = bool(show_thinking)  # the thinking is drawn as it comes (--show-thinking, Ctrl+O); otherwise it is folded to "Thought for N s"
        self.thoughts = []        # [(seconds, text)] of the thinking of the last answer: Ctrl+O shows them
        self._marks = []          # where the answer to each question starts on the screen (fullscreen): {"msg": the question's message, "row": Screen.row_mark}; /retry takes the rows under it back
        self.folds = []           # the thinking blocks on the screen (fullscreen), in the order they were drawn: {"row": number of its first row (Screen.row_mark), "secs", "text", "open", "span": rows it takes now}
        self._live_toggle = None  # while an answer is written (_stream sets it): what Ctrl+O does to the thinking that is on the screen or only on the working line
        self.refused = False      # the server refused the last request (the conversation does not fit)
        self.kv_loader = kv_loader  # restarts the server with another cache type (Alt+K, /kv): {"kv": "q4", "n_ctx": ..., "pool_mib": ...} or None
        self.kv_type = kv_type    # the cache profile now: q8, lowloss, q4, f16
        self.ctx_fits = dict(ctx_fits or {})  # the context each cache type leaves room for in this layout (the plan's ctx_fits)
        self._kv_pending = None   # (profile, time): Alt+K asked for another cache type, a second press within 10 s does it
        self.paste_image = paste_image or clipboard_image  # () -> list of image paths from the clipboard (Alt+V); a test gives its own
        self.ram_runner = ram_runner  # (deep) -> the report of a clean (/ram clean); the default asks Windows for administrator rights (kt_ram.smart_clean); a test gives its own
        self.vision_loader = vision_loader  # a function that restarts the server WITH the vision projector (the chat started without it): {"pool_mib": ...} or None
        self._vision_loader0 = vision_loader  # (the chat's own, kept: a model without a projector takes `vision_loader` away, another model gives it back)
        self.model_loader = model_loader  # /model: restarts the server with another model: {"id", "name", "kv", "n_ctx", ...} when it is up, {"error": text} when it could not be
        self.model_list = model_list      # () -> the models that are on this machine: [{"id", "title", "tier", "size_gb", "pack", "tps"}]
        self.model_id = model_id          # the preset of the model that runs now (None: a file that is no preset)
        self.models_dir = models_dir      # folder where local .gguf models live (shown by /model)
        self.autosave_on = autosave  # the conversation is written to <sessions>/../chats after every answer (the CLI turns it on; tests leave it off)
        self.vision = None        # the server can see images (a vision projector is loaded): read from /props when it is up
        self.images = []          # images waiting for the next question (Alt+V, @file.png)
        self.image_cfg = dict(image_cfg or {})  # max_side (768)
        self.prefill_tps = None   # the last measured prompt speed: how long an image takes to read
        self.deep_ok = deep       # --deep: /ram deep is allowed (administrator terminal)
        self.pool_mib = pool_mib  # the expert pool kinetrex locked (from the plan), for the RAM panel
        self.pool_loader = pool_loader  # restarts the server to lock a larger RAM expert pool: {"pool_mib": ...} or None
        self.experts_mib = experts_mib  # total size of model experts in MiB, to know whether the model fits 100% in RAM
        self.ram_cfg = dict(ram_cfg or {})  # allow (names never trimmed), min_mib
        self.ram_note = ram_low   # a line for after 'ready' when the RAM was low at startup (other programs hold more than the reserve)
        self._ram_crit_shown = False
        self.results_dir = results_dir  # every clean is logged to <results_dir>/ram_clean.jsonl
        self.offline = offline   # --offline / --no-search: no web search at all, Alt+W says so
        self.web = False         # Alt+W: the model gets the web_search tool (its schema is in the prompt only while this is on)
        self.web_told = False    # the one-line notice of the first Alt+W
        self.search_cfg = dict(search or {})  # {"provider": "duckduckgo" | "tavily" | "brave", "tavily_key": ..., "brave_key": ...}
        self.think = "off"       # Alt+T: off, low, mid, high, max
        cfg = dict(think_budgets or {})
        if "medium" in cfg:  # the name of the old config files
            cfg.setdefault("mid", cfg.pop("medium"))
        self.think_budgets = dict(THINK_BUDGETS, **{k: v for k, v in cfg.items() if k in THINK_BUDGETS})
        self.sources = []        # the search results the last answer was given: listed under it
        self.last_reasoning = ""
        self.last_timings = None  # the server timings of the last answer (prompt and decode speed)
        self.last_stopped = False  # the last answer was stopped (Ctrl+C) or did not come
        self.last_ttft = None      # seconds from the request to the first piece of the last answer
        self.chat_id = time.strftime("%Y%m%d-%H%M%S")  # the auto-save file of this conversation: <sessions>/../chats/<id>.json
        self.extra = []          # the web search messages of the last answer (the model's call, the results)
        self._after_notes = []   # lines that wait until the answer is over (a switch flipped with Alt while it was written)
        self.n_ctx = None       # the server's context (from /props once it is up)
        self.ctx_used = 0       # tokens in the context now: cached + read + made (the engine's own counts)
        self.kv = kv            # the cache type for the status line ('q8', 'q8/q4'), None when not known
        self.ram_on = ram       # show the available RAM in the status line
        self.ram_low = bool(ram_low)  # the status line says "ram low" and shows the RAM in the warning colour
        self.ram_others, self.ram_reserve = ram_others, ram_reserve  # MiB that other programs held when the plan was made, and the reserve: with both known "ram low" follows the free RAM
        self._ram_base = None     # the free RAM at the first reading after the model came up: what changes from there is the other programs' doing
        self._ram_loading = False  # the model is being (re)started: its own memory moves the free RAM, so the label waits
        self._reload_requested = False  # /reload ended this run to start the next one in the reloaded code
        self._reload_names = []   # the modules /reload reads again
        self._reload_note = None  # (text, style) said under the conversation after a reload
        self._reload_tail = ""    # what /reload adds to that note: the files that only a restart brings in
        self._history_keep = None  # the input history of the chat before the reload
        self._ram, self._t_ram = None, 0.0
        self.dir = sessions_dir
        self.name = name
        self.messages = []
        self.title = title
        self.last_text = ""
        self._normalize_think()
        self.finish = None  # why the last answer ended: "stop", "length" (the context is full) or None
        self.t_end = None   # when the last piece of the last answer arrived (the speed line counts to here, not to the end of the smoothing)
        self.scr = screen or kt_screen.Screen(mode=layout or default_layout(), max_width=max_width, first_row=first_row, fullscreen=fullscreen)
        # --smooth 0|1|2: off, 0.6 s, 1.5 s of jitter buffer. Default on where the screen is animated, never in a pipe
        self.smooth = 0 if self.scr.mode == "plain" else (smooth if smooth is not None else (1 if kt_ui.state["anim"] == "on" else 0))
        self.smooth_delay = kt_smooth.LEVELS.get(self.smooth, 0.0)
        self.trace_path = trace          # --trace-tokens FILE: when every piece arrived, appended per answer
        self.hide_thinking = hide_thinking  # --hide-thinking: the reasoning is not drawn
        self.line_numbers = line_numbers    # --line-numbers: a dim number in front of every line of a code block (on the screen only, /copy never has them)
        self.spinner = spinner or kt_ui.state["spinner"]  # the working line before the answer: dino | plain | off (config ui.spinner)
        self.trace = None
        self.n_answers = 0
        self._inp_factory = inp          # a function returning an input object (kt_console.ConsoleInput by default); tests give a fake
        self.inp = None
        self.bar = None
        self._cancel = threading.Event()
        self._sock = None  # the socket of the request that is running (for _abort)

    # ------------------------------------------------------------------ the server
    def _headers(self):
        h = {"Content-Type": "application/json"}
        if self.api_key:
            h["Authorization"] = "Bearer " + self.api_key
        return h

    def _post(self, path, body, timeout=600):
        c = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        try:
            c.request("POST", path, body=json.dumps(body).encode(), headers=self._headers())
            return json.loads(c.getresponse().read().decode("utf-8", errors="replace"))
        finally:
            c.close()

    def _slot(self, action, filename=None, timeout=600):
        return self._post(f"/slots/0?action={action}", {"filename": filename} if filename else {}, timeout)

    def _fetch_props(self):
        c = http.client.HTTPConnection(self.host, self.port, timeout=5)
        try:
            c.request("GET", "/props", headers=self._headers())
            d = json.loads(c.getresponse().read().decode("utf-8", errors="replace"))
        except Exception:
            return None
        finally:
            c.close()
        if not isinstance(d, dict):
            return None
        self.vision = bool((d.get("modalities") or {}).get("vision"))
        caps = d.get("chat_template_caps")
        if isinstance(caps, dict):
            if "supports_system_role" in caps:
                self._supports_system = bool(caps["supports_system_role"])
                if not self._supports_system:
                    self._sys_mode = "user"
            supports_effort = caps.get("supports_reasoning_effort")
            levels = caps.get("reasoning_effort_levels")
            if supports_effort is False:
                self._effort_mode = None
                self._effort_levels = None
                self._off_effort = None
            elif supports_effort is True:
                lvls = [str(x).strip().lower() for x in (levels or []) if str(x).strip()]
                self._off_effort = "none" if "none" in lvls else ("off" if "off" in lvls else None)
                active = sorted([x for x in lvls if x not in ("none", "off")], key=lambda x: _EFFORT_RANK.get(x, 99))
                if active:
                    self._effort_levels = active
                    self._effort_mode = "auto"
                else:
                    self._effort_levels = None
                    self._effort_mode = None
        tmpl = (d.get("chat_template") or "") + "\n" + (d.get("chat_template_tool_use") or "")
        mpath = str(d.get("model_path") or d.get("model_alias") or "")
        if tmpl:
            self._tmpl_is_inkling = ("<|message_user|>" in tmpl and "<|content_image|>" in tmpl)
            self._tmpl_is_flint = ("<|observation|>" in tmpl and "flint" in tmpl.lower()) or ("flint" in mpath.lower())
            self._has_enable_thinking = ("enable_thinking" in tmpl)
            self._tmpl_prefix_thinking = ("/nothink" in tmpl or "Reasoning Mode:" in tmpl)
            self._tmpl_native_off = bool(self._has_enable_thinking and ("<｜Assistant｜>" in tmpl or ("thinking_mode" in tmpl and '"chat"' in tmpl)))
        elif "flint" in mpath.lower():
            self._tmpl_is_flint = True
        self._normalize_think()
        return d

    def _n_ctx(self):
        d = self._fetch_props()
        if not d:
            return None
        return int(d.get("default_generation_settings", {}).get("n_ctx") or d.get("n_ctx") or 0) or None

    # ------------------------------------------------------------------ saved conversations
    def _paths(self, name):
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,60}", name or "") or name.startswith("."):
            raise ValueError("a name is 1-60 letters, digits, '.', '_' or '-'")
        return self.dir / (name + ".bin"), self.dir / (name + ".json")

    def save(self, name):
        binp, jsp = self._paths(name)
        r = self._slot("save", binp.name, 120)
        payload = {"messages": self.messages}
        if self._effort_lock:
            payload["effort_lock"] = self._effort_lock
        jsp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return r.get("n_saved", 0)

    def load(self, name):
        binp, jsp = self._paths(name)
        if not jsp.is_file():
            raise FileNotFoundError(f"no saved conversation '{name}'")
        t0 = time.time()
        n = 0
        if binp.is_file():
            n = self._slot("restore", binp.name).get("n_restored", 0)
        data = json.loads(jsp.read_text(encoding="utf-8"))
        self.messages = data.get("messages", [])
        self._effort_lock = self._valid_effort_lock(data.get("effort_lock"))
        return n, time.time() - t0

    def sessions(self):
        return sorted(p.stem for p in self.dir.glob("*.json")) if self.dir.is_dir() else []

    # ------------------------------------------------------------------ one output path: the Screen
    def _say(self, text="", style=None, margin=2, _keep_note=False):
        """a line of the chat itself (a notice, a hint, a list entry), wrapped to the width; a warning (style "warn", yellow) is a yellow box with dark ink"""
        if not _keep_note:
            self._note_mark = None
            self._del_count = 0
        if style == "warn" and kt_ui.state["color"] and self.scr.mode != "plain":
            self.scr.box(text, "warn", margin)
        else:
            self.scr.set_margin(margin)
            self.scr.line(text, style)
        self.scr.flush()

    def _note(self, text, style=None):
        """a note about a switch (web search, thinking, the mouse): stays on one single line and updates in-place on repeated toggles"""
        scr = self.scr
        if scr.mode == "pinned" and scr.shadow is not None and scr.pinned_on:
            def draw_note(s):
                if style == "warn" and kt_ui.state["color"]:
                    s.box(text, "warn", 2)
                else:
                    s.set_margin(2)
                    s.line(text, style)
            rows = scr.render_rows(draw_note)
            if self._note_mark is not None and self._note_mark["row"] is not None:
                delta = scr.edit_rows(self._note_mark["row"], self._note_mark["span"], rows)
                if delta is not None:
                    self._note_mark["span"] = len(rows)
                    self._shift_folds(self._note_mark, delta)
                    scr.show_edits()
                    return
                self._note_mark = None
            if not self._notes:
                self._notes = True
                scr.blank()
            row = scr.row_mark()
            self._say(text, style, _keep_note=True)
            if row is not None:
                end = scr.row_mark()
                self._note_mark = {"row": row, "span": max(1, (end - row) if end is not None else len(rows))}
            return
        if not self._notes:
            self._notes = True
            scr.blank()
        self._say(text, style, _keep_note=True)

    def _hint(self, text):
        self.scr.set_margin(2)
        self.scr.hint(text)
        self.scr.flush()

    def _arrow(self):
        return kt_ui.arrow()

    def _echo(self, text):
        """the question as it stays in the history (line mode: the console's own echo of the typed line is that already)"""
        scr = self.scr
        if scr.mode == "line":
            return
        scr.set_margin(0)
        self._notes = False
        self._note_mark = None
        self._del_count = 0
        scr.blank()
        if not self._ruled:  # the first thing typed on a screen: a rule separates it from the notices of the start (ready, web search, thinking)
            self._ruled = True
            scr.rule("dim")
            scr.blank()
        scr.put(self._arrow() + " ", "accent")
        scr.put(text.replace("\n", "\n  "), "user")
        scr.newline()
        scr.flush()

    def _items(self):
        """the state at the left of the status line: the context used of the context, the cache type, the free RAM"""
        out = []
        if not self.offline:
            out.append(("web on" if self.web else "web off", "on" if self.web else "dim"))
        out.append((f"think {self.think}", "on" if self.think != "off" else "dim"))
        if self.images:  # pasted (Alt+V) or named, waiting for the next question
            out.append((f"{len(self.images)} image{'s' if len(self.images) > 1 else ''}", "on"))
        if self.n_ctx:
            out.append((f"ctx {short_k(self.ctx_used)}/{short_k(self.n_ctx)}", "warn" if self.ctx_used > 0.85 * self.n_ctx else "dim"))
        if self._flash:
            out.append((self._flash[0], self._flash[2] if len(self._flash) > 2 else "on"))
        if self.kv:
            out.append((f"kv {self.kv}", "dim"))
        if self.ram_on and self._ram is not None:
            if self.ram_low:
                out.append((f"ram low {self._ram / 1024:.1f}G free · /ram clean", "warn"))
            else:
                out.append((f"ram {self._ram / 1024:.1f}G free", "dim"))
        return out

    def _view_act(self, act):
        """the actions that move or mark what is on the screen: ("scroll", kind, n), and the left button of the mouse, ("mouse", press|drag|release, x, y, clicks): the text under
        the mouse is selected (reverse video) and, when the button goes up, put on the clipboard"""
        if act[0] == "scroll":
            self.scr.scroll(act[1], act[2])
            return
        _, kind, x, y, clicks = act
        self.scr.select(kind, x, y, clicks)
        if kind != "release":
            return
        text = self.scr.selection_text()  # (a click without a drag selects nothing; a double or triple click, or a drag: what was marked)
        if text:
            try:
                self.clip_set(text)
                self._flash = (f"copied {len(text)} characters" if len(text) != 1 else "copied 1 character", time.perf_counter() + 2.5)
            except OSError as e:
                self._flash = (f"could not copy: {e}", time.perf_counter() + 4.0)
            self._draw()

    QUIT_WINDOW = 3.0  # seconds in which the second Ctrl+C quits

    def _quits(self):
        """Ctrl+C at the prompt: True when the chat ends now. With quit_confirm the first press does not quit: it clears what was typed, or else warns, and the second press
        within QUIT_WINDOW seconds quits"""
        if not self.quit_confirm:
            return True
        now = time.perf_counter()
        if self.bar is not None and self.bar.buf:
            self.bar.buf, self.bar.cur = "", 0
            self.bar.menu_sel, self.bar.menu_off = 0, False
            self._quit_at = None
            return False
        if self._quit_at is not None and now - self._quit_at <= self.QUIT_WINDOW:
            return True
        self._quit_at = now
        if self.bar is not None:
            self._flash = ("press Ctrl+C again to quit", now + self.QUIT_WINDOW, "warn")
        else:
            self._say("press Ctrl+C again to quit", "warn")
        return False

    def _draw(self):
        if self.bar is None:
            return
        self.bar.items = self._items()
        self.scr.set_bar(self.bar.lines(self.scr._cols, self.scr.rows()))

    def _housekeeping(self):
        """a resize: the text region and the bar follow the new size; the free RAM of the status line is read every 2 s (the bar draws only rows that changed)"""
        if self.scr.take_resized():
            self.scr.relayout()
            self._draw()
        self.scr.tick()  # fullscreen: a view that is scrolled back is drawn again when new text changed what it shows
        now = time.perf_counter()
        if self._flash and now >= self._flash[1]:
            self._flash = None
            self._draw()
        if self.ram_on and now - self._t_ram >= self.RAM_EVERY:
            self._t_ram = now
            self._ram = avail_ram_mib()
            self._ram_judge()
            self._draw()

    RAM_EVERY = 2.0      # seconds between two readings of the free RAM
    RAM_HYSTERESIS = 64  # MiB: "ram low" clears once free RAM recovers past LOW_RAM_WARN_MIB + hysteresis

    def _ram_judge(self):
        """"ram low" follows real free RAM now (not startup _ram_base deltas, so Turn-1 unlocked pool tail fault-in never falsely turns the footer amber)."""
        if self._ram is None or self._ram_loading:
            return
        limit = LOW_RAM_WARN_MIB + self.RAM_HYSTERESIS if self.ram_low else LOW_RAM_WARN_MIB
        self.ram_low = self._ram < limit
        if self._ram > LOW_RAM_WARN_MIB:
            self._ram_crit_shown = False

    def _ram_restart(self):
        """the model is about to be restarted (Alt+K, /kv, the vision projector): what the other programs hold now becomes the new starting figure, and the free RAM is taken as
        the base again once the model is back"""
        if self.ram_others is not None and self._ram_base is not None:
            now = avail_ram_mib()
            if now is not None:
                self.ram_others += self._ram_base - now
        self._ram_base = None

    def _wait_ready(self, wait, label="Loading the model", interruptible=True):
        """wait for the server while the model loads; in the pinned layout the bar says so (with the seconds) and Ctrl+C gives up (not while the server is restarted for
        the vision projector: the restart is not stopped half way). False when it did not come up"""
        scr = self.scr
        if scr.mode != "pinned":
            if scr.mode in ("plain", "line"):
                self._say("loading the model …", "dim")
                return bool(wait())
            with kt_ui.Wait("loading the model", "the first start reads the weights from the SSD"):
                return bool(wait())
        box = {}
        th = threading.Thread(target=lambda: box.update(ok=wait()), daemon=True)
        th.start()
        work = kt_ui.Working(self.spinner, label=label)
        self.bar.busy = True
        self.bar.hints = ("Alt+F feedback · Ctrl+C quits", "Ctrl+C quits") if interruptible else ("Alt+F feedback · restarting the server", "restarting the server")
        self._ram_restart()
        self._ram_loading = True
        try:
            while th.is_alive():
                for act in self.bar.apply(self.inp.events(0.05)):
                    if act[0] == "interrupt" and interruptible:
                        return False
                    if act[0] == "key" and act[1] == "alt+f":
                        self.open_feedback(quiet=True)
                    if act[0] in ("scroll", "mouse"):
                        self._view_act(act)
                self._housekeeping()
                self.bar.status = work.text(time.perf_counter())
                self._draw()
        finally:
            self._ram_loading, self._ram_base = False, None
            self.bar.busy, self.bar.status, self.bar.hints = False, None, None
            self._draw()
        return bool(box.get("ok"))

    def _read(self):
        """simple layout: the prompt between two rules, below the text; line layout: a plain prompt (no cursor movement); returns the typed line
        (KeyboardInterrupt at the prompt = quit)"""
        scr = self.scr
        if scr.mode == "plain":
            return input("> ")
        if scr.mode == "line":
            scr.set_margin(0)
            scr.blank()
            scr.flush()
            return input(self._arrow() + " ")
        foot = "/help for commands · Alt+F feedback · Ctrl+C quits" if kt_ui.state["glyphs"] != "ascii" else "/help for commands, Alt+F feedback, Ctrl+C quits"
        scr.set_margin(0)
        scr.newline()
        scr.rule()
        scr.put(self._arrow() + " ", "accent")
        scr.newline()
        scr.rule()
        scr.set_margin(1)
        scr.line(foot, "dim")
        scr.raw("\x1b[3A\x1b[3G")  # up to the prompt line, after the arrow
        scr.flush()
        text = input()
        scr.raw("\x1b[2A\x1b[J")  # back over the box and clear it
        scr.col = 0
        return text

    def _abort(self):
        """stop the answer that is being received: the server notices the closed connection and stops generating"""
        self._cancel.set()
        s = self._sock
        if s is not None:
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def identity(self):
        """the system message that tells the model what it is: its own name (the preset's, or the model file's), so 'what model is this?' gets that name and not a
        guess, whatever the model file is"""
        return (f"You are {self.model_name}, a language model that runs on the user's own computer through KineT-rex (llama.cpp). When you are asked which model you are, "
                f"say that you are {self.model_name}: never another model's name, and never only 'an AI assistant'.")

    def _is_flint(self):
        return bool(getattr(self, "_tmpl_is_flint", False)
                    or "flint" in str(getattr(self, "model_name", None) or "").lower()
                    or "flint" in str(getattr(self, "model_id", None) or "").lower())

    def _is_inkling(self):
        return bool(getattr(self, "_tmpl_is_inkling", False)
                    or "inkling" in str(getattr(self, "model_name", None) or "").lower()
                    or "inkling" in str(getattr(self, "model_id", None) or "").lower())

    def _uses_native_off(self):
        """templates whose native think=off mode differs from an empty <think></think> block (e.g. Inkling, DeepSeek-V4.1 bare </think>)"""
        return bool(self._is_inkling() or getattr(self, "_tmpl_native_off", False))

    def _think_budget(self, mode=None):
        m = mode or self._turn_mode()
        if m == "minimal":
            return max(64, int(self.think_budgets.get("low", 1024)) // 2)
        if m in ("mid", "medium"):
            return int(self.think_budgets.get("mid", 2048))
        if m in ("xhigh", "max"):
            return int(self.think_budgets.get("max", 8192))
        return int(self.think_budgets.get(m, 4096))

    def _system_instruction(self):
        return ""

    def _think_mode(self):
        """self.think, except that Flint (its template has no thinking switch, it reasons on its own) is not forced silent: for it 'off' runs as 'low'"""
        if self.think == "off" and Chat._is_flint(self):
            return "low"
        return self.think

    def _turn_mode(self):
        snap = getattr(self, "_turn_snapshot", None)
        if snap is not None:
            if snap == "off" and self._is_flint():
                return "low"
            return snap
        return self._think_mode()

    def think_levels(self):
        if self._is_flint():
            return ("low", "mid", "high", "max")
        lvls = getattr(self, "_effort_levels", None)
        if lvls:
            return ("off",) + tuple(lvls)
        return THINK_ORDER

    def _resolve_think(self, arg):
        a = str(arg or "").strip().lower()
        if not a:
            return None
        levels = self.think_levels()
        if a in levels:
            return a
        aliases = {"none": "off", "medium": "mid", "mid": "medium", "max": "xhigh", "xhigh": "max", "minimal": "low"}
        alt = aliases.get(a)
        if alt and alt in levels:
            return alt
        if a in ("off", "none") and self._is_flint():
            return "low"
        active = [x for x in levels if x != "off"]
        if not active:
            return None
        want = THINK_EFFORT.get(a, a)
        for cand in _EFFORT_PREFS.get(want, ()):
            if cand in active:
                return cand
            if cand == "medium" and "mid" in active:
                return "mid"
        return active[0]

    def _normalize_think(self):
        levels = self.think_levels()
        if self.think not in levels:
            self.think = self._resolve_think(self.think) or levels[0]

    def _want_effort(self, mode=None):
        """the reasoning_effort string matching self.think, adapted to template-supported levels if discovered"""
        if self._effort_mode is None:
            return None
        m = self._turn_mode() if mode is None else mode
        want = THINK_EFFORT.get(m, m)
        if self._effort_levels is not None:
            if want in self._effort_levels:
                return want
            for cand in _EFFORT_PREFS.get(want, ()):
                if cand in self._effort_levels:
                    return cand
            return self._effort_levels[0] if self._effort_levels else None
        return want

    def _valid_effort_lock(self, lock, saved_model_id=None):
        if not isinstance(lock, dict):
            return None
        if saved_model_id and self.model_id and saved_model_id != self.model_id:
            return None
        if self._is_flint():
            return None
        eff = lock.get("effort")
        lvls = getattr(self, "_effort_levels", None)
        if eff is not None and lvls is not None and eff not in lvls:
            return None
        return lock

    def _baseline_effort_lock(self, mode):
        lvls = getattr(self, "_effort_levels", None)
        if self._effort_mode is None:
            if getattr(self, "_tmpl_prefix_thinking", False):
                return {"thinking": True}
            return None
        if self._uses_native_off():
            if mode == "off":
                return None
            return {"thinking": True, "effort": self._want_effort(mode)}
        if lvls:
            if mode != "off":
                eff = self._want_effort(mode)
            else:
                eff = next((x for x in ("high", "medium", "low", "minimal", "xhigh", "max") if x in lvls), lvls[-1])
            return {"thinking": True, "effort": eff}
        if getattr(self, "_tmpl_prefix_thinking", False):
            eff = self._want_effort(mode) if mode != "off" else None
            return {"thinking": True, **({"effort": eff} if eff is not None else {})}
        return None

    def _effort_changes_token0(self, prev, nxt):
        if not getattr(self, "_effort_levels", None):
            return False
        if self._uses_native_off():
            return (prev == "off") != (nxt == "off")
        return False

    @staticmethod
    def _append_hint(content, hint):
        if not hint:
            return content
        if isinstance(content, list):
            out = [dict(p) if isinstance(p, dict) else p for p in content]
            for j in range(len(out) - 1, -1, -1):
                if isinstance(out[j], dict) and out[j].get("type") == "text":
                    out[j]["text"] = (out[j].get("text") or "") + "\n\n" + hint
                    return out
            out.append({"type": "text", "text": hint})
            return out
        return ("" if content is None else str(content)) + "\n\n" + hint

    def _body(self, messages, tool_choice=None):
        """the request of one answer: stream options, clean messages (no prompt hint injection), sampler-enforced thinking budget, and web_search tool"""
        messages = [dict(m) if isinstance(m, dict) else m for m in messages]
        sys_inst = self._system_instruction()
        if sys_inst and not any(m.get("role") == "system" for m in messages):
            if self._sys_mode == "system":
                messages = [{"role": "system", "content": sys_inst}] + messages
            else:
                first = next((m for m in messages if m["role"] == "user"), None)
                if first is not None:
                    first["content"] = self._append_hint(first.get("content"), sys_inst)
        b = {"messages": messages, "stream": True, "cache_prompt": True, "return_progress": True, "timings_per_token": True}
        mode = self._turn_mode()
        lock = getattr(self, "_effort_lock", None) or self._baseline_effort_lock(mode)
        if mode == "off":
            if lock and not self._uses_native_off():
                b["chat_template_kwargs"] = {"enable_thinking": bool(lock.get("thinking", True))}
                if lock.get("effort") is not None:
                    b["reasoning_effort"] = lock["effort"]
            else:
                kw = {"enable_thinking": False}
                if self._off_effort is not None:
                    kw["reasoning_effort"] = self._off_effort
                b["chat_template_kwargs"] = kw
            if not self._uses_native_off():
                b["reasoning_budget_tokens"] = 0
                b["reasoning_budget_message"] = ""
        else:
            b["chat_template_kwargs"] = {"enable_thinking": bool(lock.get("thinking", True)) if lock else True}
            eff = lock["effort"] if (lock and "effort" in lock) else self._want_effort(mode)
            if eff is not None:
                b["reasoning_effort"] = eff
            budget = self._think_budget(mode)
            if self.n_ctx:
                est_used = self.ctx_used or (sum(len(self._text_of(m)) for m in messages) // 3)
                max_share = max(128, int(self.n_ctx * 0.75))
                rem = self.n_ctx - est_used - min(512, self.n_ctx // 8)
                budget = min(budget, max_share, max(128, rem))
            b["reasoning_budget_tokens"] = budget
            b["reasoning_budget_message"] = THINK_CUTOFF_MSG
        if self.web and not self.offline:
            b["tools"] = [kt_search.TOOL]
            b["tool_choice"] = tool_choice or "auto"
        return b

    def _answer(self):
        """send the conversation, print the streamed reply, return (text, timings, stopped). self.extra: the messages of the web searches made for this answer
        (the model's call and the results), which go into the history before it. The reader (this thread) only parses the stream; what is drawn goes through show(),
        straight away or, with smoothing on, paced by a kt_smooth.Pacer thread. Reasoning (the reasoning_content field, or <think> tags in the content) is drawn
        apart: dim, indented, under the label 'thinking', and an empty line before the answer; --hide-thinking draws none of it.
        While the model works a working line says so (kt_ui.Working: a dino verb, the seconds and the engine's own token count, from the prompt progress and the
        per-token timings the server is asked for). In the pinned layout it stands in the bar in the place of the input for the whole answer (the tokens count on as
        they are made); in the simple layout it stands where the answer starts and goes with its first character. It is redrawn at most 10 times a second by the
        low-priority drawing thread (the pacer's, or its own when smoothing is off).
        Web search (only while it is on): the model may call web_search; the search runs ('Searching the web' in the working line), the results go back as a tool
        message (data between markers: kt_search.wrap) and the model goes on, two searches per question at most. A malformed call is asked for again once; the
        second time the model answers without the web and the user is told in one line"""
        scr = self.scr
        self._cancel.clear()
        self.finish = self.t_end = None
        self.sources, self.extra = [], []
        self.thoughts, self.refused = [], False
        self.last_ttft = None
        self._stall_low_ram = False
        pinned = scr.mode == "pinned" and self.bar is not None
        work = kt_ui.Working(self.spinner)
        wlock = threading.Lock()
        wst = {"on": scr.mode not in ("plain", "line"), "last": None, "read": 0, "made": 0}
        prog = {"t": time.perf_counter(), "chk": 0.0, "free": None, "stall": False}  # the last sign of life of the server, and the stall check (only while the RAM is watched)

        def check_stall(now):
            """no sign of life from the server for STALL_SECS while the free RAM is critically low: the model's memory is being paged out and the PC is crawling. The working
            line says so (and what to do); nothing is cleaned for the user"""
            if not self.ram_on or now - prog["t"] < STALL_SECS:
                return
            if now - prog["chk"] >= 2.0:
                prog["chk"], prog["free"] = now, avail_ram_mib()
            free = prog["free"]
            if free is None or not (work.label is None or work.label.startswith("stalled")):
                return
            if free < LOW_RAM_STALL_MIB:
                dash = "-" if kt_ui.state["glyphs"] == "ascii" else "\u2014"
                prog["stall"] = self._stall_low_ram = True
                work.label = f"stalled (low RAM {free} MiB) {dash} Esc & /ram clean"
            elif prog["stall"]:
                prog["stall"] = False
                work.label = None
        split = ThinkSplit()
        self.trace = trace = kt_smooth.Trace()
        timings, t_first, n_chunks, stopped = None, None, 0, False
        turn = {"text": "", "reasoning": "", "calls": {}, "thinking": False, "t0": None, "t1": None, "line": False}
        cur = {"fmt": None, "pacer": None}
        blk = threading.RLock()  # the block of thinking on the screen: Ctrl+O (the main thread) takes it away while the pacer draws it, one at a time

        def tick(now, force=False):  # the drawing thread: the working line, at most Working.FPS times a second (a still one once); force: now (a one-off change of a still line)
            if wst["on"]:
                check_stall(now)
            with wlock:
                if not wst["on"] or (not force and wst["last"] is not None and ((work.kind == "off" and work.ver == wst.get("ver")) or now - wst["last"] < 1.0 / work.FPS)):
                    return
                wst["last"], wst["ver"] = now, work.ver
                line = work.text(now)
                if pinned:
                    self.bar.status = line
                    self._draw()
                else:
                    scr.status("  " + line)

        def done_working():  # the answer is over (or failed): the working line goes
            with wlock:
                if not wst["on"]:
                    return
                wst["on"] = False
                if pinned:
                    self.bar.status = None
                    self._draw()
                else:
                    scr.clear_status()
                    scr.flush()

        def quiet():  # the first character of the answer is about to be drawn: where it stands in the text the working line goes now, in the bar it stays
            if not pinned:
                done_working()

        def count(ev):  # the engine's own count: the prompt tokens it has read, then the tokens it has made; the context meter follows it
            prog["t"] = time.perf_counter()
            if prog["stall"]:
                prog["stall"] = False
                if work.label and work.label.startswith("stalled"):
                    work.label = None
            pp, tm = ev.get("prompt_progress"), ev.get("timings")
            if pp:
                wst["read"] = int(pp.get("processed") or 0)
                self.ctx_used = wst["read"]  # processed = the tokens in the slot so far, the cached ones included
            if tm:
                wst["read"] = max(wst["read"], int(tm.get("prompt_n") or 0))
                wst["made"] = int(tm.get("predicted_n") or 0)
                self.ctx_used = int(tm.get("cache_n") or 0) + int(tm.get("prompt_n") or 0) + wst["made"]
            if pp or tm:
                work.tokens = (wst["read"] + wst["made"]) or None

        def thought_line():
            """the folded thinking: one dim line, 'Thought for 12 s', before the answer (Ctrl+O shows the thinking itself, where the line stands)"""
            turn["line"] = True
            secs = max(1, round((turn["t1"] or time.time()) - turn["t0"]))
            f = {"row": None, "secs": secs, "text": turn["reasoning"].strip(), "open": False, "span": None}
            with scr.atomic():  # (the row number and what is written under it are not split by an edit of another thread)
                scr.blank()
                f["row"] = scr.row_mark()
                self._draw_fold(scr, f, False)
                scr.set_margin(2)
                if f["row"] is not None:
                    f["span"] = scr.row_mark() - f["row"]
                    self.folds.append(f)
                scr.blank()

        def end_live_block():
            """the thinking that was drawn as it came is over: its block can be closed with Ctrl+O now ('thinking' becomes 'Thought for N s · Ctrl+O folds it')"""
            f = turn.pop("fold", None)
            if f is None or f["row"] is None:
                return
            with scr.atomic():
                f.update(secs=max(1, round((turn["t1"] or time.time()) - (turn["t0"] or time.time()))), text=turn["reasoning"].strip(), span=scr.row_mark() - f["row"] + (1 if scr.col else 0))
                delta = scr.edit_rows(f["row"], 1, self._fold_rows(f, True, title_only=True))
                if delta is None:
                    f["row"] = None
                    return
                f["span"] += delta
                self._shift_folds(f, delta)
                scr.show_edits()

        def show(kind, s):
            if kind == "r":
                with blk:
                    if not turn["thinking"]:
                        if not self.think_open:  # it was hidden (Ctrl+O) while this waited in the buffer: it is drawn again, whole, when it is shown
                            return
                        s = s.lstrip()  # the line break after <think>
                        if not s:
                            return
                        quiet()
                        with scr.atomic():
                            scr.blank()
                            scr.set_margin(2)
                            mark = scr.row_mark()
                            scr.put("thinking", "think+italic")
                            scr.newline()
                            scr.set_margin(4)
                            if mark is not None:  # (fullscreen) the block can be closed with Ctrl+O once it is over
                                turn["fold"] = f = {"row": mark, "secs": 0, "text": "", "open": True, "span": None}
                                self.folds.append(f)
                        turn["thinking"] = True
                    scr.put(s, "think")
            else:
                quiet()
                with blk:
                    if turn["thinking"]:
                        end_live_block()
                        scr.blank()
                        scr.set_margin(2)
                        turn["thinking"] = False
                        turn["line"] = True  # it was shown in full: no folded line
                    elif turn.get("prev") is not None:  # the block under the question was the folded line all along: now it says how long it thought
                        refresh_preview(final=True)
                        turn["prev"], turn["line"] = None, True
                    elif turn["t0"] is not None and not turn["line"] and not self.hide_thinking and turn["reasoning"].strip():
                        thought_line()
                cur["fmt"].feed(s)

        def direct(kind, s):
            show(kind, s)
            scr.flush()

        def emit(kind, s):
            (cur["pacer"].put if cur["pacer"] else direct)(kind, s)

        def hide_markup(seg):
            """what of this piece of the answer is drawn: not a tool call that came as text (from its first mark on nothing is drawn; the start of a mark that may still come
            is held back until it is known)"""
            if turn["cut"]:
                return ""
            buf = turn["pend"] + seg
            cuts = [buf.find(m) for m in TOOL_MARKS if m in buf]
            if cuts:
                turn["cut"], turn["pend"] = True, ""
                return buf[:min(cuts)].rstrip()
            keep = max((k for m in TOOL_MARKS for k in range(1, len(m)) if buf.endswith(m[:k])), default=0)
            turn["pend"] = buf[len(buf) - keep:] if keep else ""
            return buf[:len(buf) - keep]

        def note(text):
            """the last words of the thinking that is not drawn, on the working line (None: none)"""
            work.set_note(text, scr._cols if text else None)
            if work.kind == "off":  # (a still line has no thread that draws it again)
                tick(time.perf_counter())

        def editable():
            """the rows of the text can be taken back and drawn again (the fullscreen chat keeps a model of its screen)"""
            return scr.shadow is not None and scr.pinned_on

        def start_preview():
            """folded thinking, fullscreen: a block under the question while the model thinks, 'thinking (N lines) · Ctrl+O shows it' and one line of the thought"""
            with scr.atomic():
                scr.blank()
                scr.set_margin(2)
                mark = scr.row_mark()
                if mark is None:
                    return
                f = {"row": mark, "secs": 0, "text": turn["reasoning"].strip(), "open": False, "span": None, "live": True, "pv": None, "full": False, "nl": 0}
                self._draw_fold(scr, f, False)
                scr.set_margin(2)
                f["span"] = scr.row_mark() - mark
                f["pv"] = self._preview(f["text"], scr.right() - 4)
                f["nl"] = self._thought_lines(f["text"], scr.right() - 4)
                self.folds.append(f)
                turn["prev"] = f
                self._last_pv_t = time.time()
                scr.blank()

        def refresh_preview(final=False):
            """update the 1-line preview smoothly (header row only when line count changes; preview row throttled to avoid flicker)"""
            f = turn.get("prev")
            if f is None or f["row"] is None:
                return
            now = time.time()
            text = turn["reasoning"].strip()
            width = scr.right() - 4
            nl = self._thought_lines(text, width)
            if f["full"] and not final and nl == f.get("nl", 0):
                return
            if not final and (now - self._last_pv_t) < 0.08:
                return
            with scr.atomic():
                pv = f["pv"] if f["full"] else self._preview(text, width)
                was_full = f["full"]
                f["full"] = was_full or "\n" in text or kt_screen.str_width(" ".join(text.split())) > width
                pv_changed = (not was_full) and (pv != f["pv"])
                nl_changed = nl != f.get("nl", 0)
                if not final and not pv_changed and not nl_changed:
                    return
                f.update(text=text, pv=pv, nl=nl)
                if final:
                    f.update(live=False, secs=max(1, round((turn["t1"] or time.time()) - (turn["t0"] or time.time()))))
                    rows = self._fold_rows(f, False)
                    delta = scr.edit_rows(f["row"], f["span"], rows)
                elif pv_changed and not nl_changed and f["span"] >= 2:
                    # Only repaint the preview line (leave header untouched so it never flickers)
                    p_rows = scr.render_rows(lambda s: (s.set_margin(4), s.put(pv, "think"), s.newline()))
                    delta = scr.edit_rows(f["row"] + 1, f["span"] - 1, p_rows)
                elif nl_changed and not pv_changed:
                    # Only repaint the header row with updated (N lines) count
                    h_rows = self._fold_rows(f, False, title_only=True)
                    delta = scr.edit_rows(f["row"], 1, h_rows)
                else:
                    rows = self._fold_rows(f, False)
                    delta = scr.edit_rows(f["row"], f["span"], rows)
                if delta is None:
                    f["row"] = None
                    return
                f["span"] += delta
                self._shift_folds(f, delta)
                self._last_pv_t = now
                scr.show_edits()

        def drop_preview():
            """Ctrl+O shows the thinking: the block under the question goes (the open block takes its place)"""
            f = turn.get("prev")
            if f is None:
                return
            with scr.atomic():
                if f["row"] is not None and scr.edit_rows(f["row"], f["span"] + 1, []) is not None:  # (+1: the empty row under it)
                    scr.show_edits()
                if f in self.folds:
                    self.folds.remove(f)
                turn["prev"] = None

        def preview():
            """the thinking is folded and a piece of it came: fullscreen the block under the question follows it, on the other screens the last words stand on the working line"""
            with blk:
                if turn["t1"] is not None or turn["line"]:
                    return
                if turn.get("prev") is None and not turn["thinking"] and editable() and turn["reasoning"].strip():
                    start_preview()
                if turn.get("prev") is not None:
                    refresh_preview()
                elif turn["thinking"] or not editable():
                    note(turn["reasoning"][-400:])

        def take(kind, seg):
            if kind == "c":
                if not turn["text"]:  # the line breaks after </think> are not the start of the answer
                    seg = seg.lstrip("\r\n")
                    if not seg:
                        return
                    if turn["t0"] is not None and turn["t1"] is None:  # the first word of the answer ends the thinking
                        turn["t1"] = time.time()
                        if work.label == "Thinking":
                            work.label = None
                        note(None)
                        if self.think_open and not self.hide_thinking:  # (Ctrl+O just before the answer: the thought that was not drawn yet comes first)
                            catch_up()
                turn["text"] += seg
                trace.add("c", len(seg))
                if tools_on:
                    seg = hide_markup(seg)
                    if not seg:
                        return
            else:
                turn["reasoning"] += seg
                trace.add("r", len(seg))
                if turn["t0"] is None:
                    turn["t0"] = time.time()
                    if work.label is None:
                        work.label = "Thinking"  # the working line says so while the thinking is folded away
                        if work.kind == "off" and not self.hide_thinking:  # (a still line is drawn again for the new word, now: nothing would draw it later; hidden thinking: the line stays as it was)
                            tick(time.perf_counter(), force=True)
                if self.hide_thinking or not self.think_open:
                    if not self.hide_thinking:  # folded: one line of it under the question (fullscreen), or the last words on the working line; the footer says that it thinks
                        preview()
                    return
                note(None)  # (shown in full: the text itself is the sign)
                catch_up()
                return
            emit(kind, seg)

        def catch_up(now=False):
            """the thinking is shown: everything thought that the screen has not had yet goes to it, the piece that came and what came while it was folded or hidden. Each character
            once. now (Ctrl+O): drawn at once, not after the pacer's buffer has filled (it stays in order: with something waiting in the buffer it goes through it)"""
            with blk:
                if not self.think_open or self.hide_thinking:
                    return
                thought = turn["reasoning"]
                rest, turn["shown"] = thought[turn["shown"]:], len(thought)
                if rest:
                    if now and not (cur["pacer"] and cur["pacer"].n):
                        direct("r", rest)
                    else:
                        emit("r", rest)

        def hide_live():
            """Ctrl+O while the thinking is drawn as it comes: the block leaves the text (its last words stand on the working line, as when it was folded from the start) and is drawn
            again, whole, when Ctrl+O shows it. False when there is nothing to take out (not fullscreen: the rows of a screen that scrolls cannot be taken back)"""
            with blk:
                f = turn.get("fold")
                if not turn["thinking"] or f is None or f["row"] is None:
                    return False
                with scr.atomic():
                    if cur["pacer"]:
                        turn["shown"] -= cur["pacer"].drop("r")  # (what waited in the buffer was not drawn)
                    scr.blank()  # the row being written ends, and one empty row: the block is the rows from its title to here
                    delta = scr.edit_rows(f["row"], scr.row_mark() - f["row"], [])
                    turn.pop("fold")
                    if f in self.folds:
                        self.folds.remove(f)
                    turn["thinking"] = False
                    scr.set_margin(2)
                    if delta is not None:
                        turn["shown"] = 0
                        scr.show_edits()
                return delta is not None

        def live_toggle():
            """Ctrl+O (the main thread) while the answer is written: the thinking that is drawn goes from the text, the thinking that is folded away is drawn now, everything so far"""
            if self.hide_thinking or turn.get("t0") is None:
                return
            if self.think_open:
                if turn.get("t1") is None:
                    with blk:
                        drop_preview()
                    note(None)
                    catch_up(now=True)
                return
            hide_live()
            if turn.get("t1") is None:  # (still thinking: one line of it under the question, or the last words on the working line)
                preview()

        def end_text():  # the stream is over: what waited for the next piece (the start of a tag) is text
            for kind, seg in split.finish():
                take(kind, seg)
            if turn["pend"] and not turn["cut"]:  # (the start of a tool mark that never came)
                rest, turn["pend"] = turn["pend"], ""
                emit("c", rest)

        def open_turn():  # one request: its own markdown stream and pacer (what came before a search is drawn out first)
            turn.update(text="", reasoning="", calls={}, thinking=False, t0=None, t1=None, line=False, recorded=False, fold=None, prev=None, pend="", cut=False, shown=0)  # (shown: the characters of the reasoning that were given to the screen)
            cur["fmt"] = kt_md.MarkdownStream(scr, line_numbers=self.line_numbers)
            cur["pacer"] = kt_smooth.Pacer(show, scr.flush, self.smooth_delay, tick=tick) if self.smooth_delay > 0 else None
            if cur["pacer"]:
                cur["pacer"].start()

        def close_turn(fast):
            end_text()
            if cur["pacer"]:
                cur["pacer"].finish(fast=fast)  # the rest of the buffer: quickly, or at once when the user stopped the answer
                cur["pacer"].close()
            cur["fmt"].finish()
            if turn.get("fold"):  # stopped while the thinking was being drawn
                with blk:
                    end_live_block()
            if turn.get("prev") is not None:  # stopped while it was the one line under the question
                with blk:
                    refresh_preview(final=True)
                    turn["prev"], turn["line"] = None, True
            if turn["t0"] is not None and turn["reasoning"].strip() and not turn.get("recorded"):
                turn["recorded"] = True
                self.thoughts.append((max(1, round((turn["t1"] or time.time()) - turn["t0"])), turn["reasoning"]))  # Ctrl+O shows them after the answer
                if not turn["line"] and not turn["thinking"] and not self.hide_thinking:  # it only thought (stopped, or the budget ended): the folded line anyway
                    thought_line()
            if work.label == "Thinking":
                work.label = None
            work.set_note(None, None)
            scr.flush()

        def close_quietly(conn):
            try:
                conn.close()
            except Exception:  # noqa: BLE001  (a connection that is being given up: nothing it says matters)
                pass

        def lines_of(resp):
            """the lines of the stream. They are read by a thread of their own and handed over here, so that a stop is heard at once also while the server says nothing (it is
            reading a long prompt, which can take minutes here): on Windows a read that is blocked is not woken by closing or shutting down the socket, so the stop used to wait
            for the next token. A stop ends this generator; the thread that reads goes on until the server (told by _abort, which shuts the socket down) closes the stream"""
            q = queue.Queue()
            gone = threading.Event()  # this generator has ended: nobody listens to the thread any more

            def pump():
                try:
                    for raw in resp:
                        q.put(raw)
                    q.put(None)
                except Exception as e:  # (not only OSError: the answer ends at data: [DONE], request() closes the response, and the thread that is still reading the chunk that ends the stream
                    if not gone.is_set():  # then fails in http.client with an AttributeError (fp is None); nothing of that may reach the screen)
                        q.put(e if isinstance(e, (OSError, http.client.HTTPException, ValueError)) else OSError(f"{type(e).__name__}: {e}"))
            threading.Thread(target=pump, name="kt-stream", daemon=True).start()
            try:
                while True:
                    try:
                        item = q.get(timeout=0.1)
                    except queue.Empty:
                        if self._cancel.is_set():
                            return
                        continue
                    if item is None:
                        return
                    if isinstance(item, Exception):
                        raise item
                    yield item
            finally:
                gone.set()

        def request(body):
            """one streamed request; 'ok', 'stopped', 'refused' (the server said no: told already) or 'broken' (told already)"""
            nonlocal timings, t_first, n_chunks, stopped
            conn = http.client.HTTPConnection(self.host, self.port, timeout=3600)
            try:
                t_req = time.time()
                conn.request("POST", "/v1/chat/completions", body=json.dumps(body).encode(), headers=self._headers())
                self._sock = conn.sock  # (kept here: after getresponse() an HTTP/1.0 server's connection has no .sock any more, and _abort must still reach it)
                resp = conn.getresponse()
                if resp.status >= 400:
                    detail = ""
                    try:
                        detail = json.loads(resp.read().decode("utf-8", errors="replace")).get("error", {}).get("message", "")
                    except Exception:
                        pass
                    if self._system_instruction() and self._sys_mode == "system" and "system" in detail.lower():  # this template has no system role: ask again with the name in the question
                        self._sys_mode = "user"
                        close_turn(True)
                        return "again"
                    dlow = detail.lower()
                    if ("reasoning_effort" in dlow or "reasoning effort" in dlow) and effort_retries[0] < 2:
                        effort_retries[0] += 1
                        mode = self._turn_mode()
                        m = re.search(r"(?:supported levels:|supported efforts are|supported values:|should be[^\"'\n]*?\bone of|one of)\s*([^\n.]+)", detail, re.I | re.S)
                        raw_lvls = [x.strip(" \"'.").lower() for x in re.split(r"[,/]|\b(?:or|and)\b", m.group(1)) if x.strip(" \"'.")] if m else []
                        levels = sorted([x for x in raw_lvls if re.fullmatch(r"[a-z0-9_-]+", x) and x not in ("off", "none", "no_think")],
                                        key=lambda x: _EFFORT_RANK.get(x, 99))
                        if mode == "off" and self._off_effort is not None and not getattr(self, "_effort_lock", None):
                            self._off_effort = None
                            close_turn(True)
                            return "again"
                        if self._effort_mode is not None:
                            prev_eff = self._want_effort(mode)
                            if levels and self._effort_levels != levels:
                                self._effort_levels = levels
                                if mode != "off" and self._want_effort(mode) == prev_eff:
                                    self._effort_mode = None
                            else:
                                self._effort_mode = None
                            if mode == "off":
                                self._off_effort = None
                            self._effort_lock = self._baseline_effort_lock(mode) if self._effort_mode is not None else None
                            close_turn(True)
                            return "again"
                    close_turn(True)
                    done_working()
                    self.refused = True
                    self._say(kt_ui.paint("the server refused the request: ", "bad") + (detail or f"HTTP {resp.status}"))
                    if resp.status == 401:
                        self._say("the server wants an API key: kinetrex chat --attach PORT --api-key KEY (or KINETREX_API_KEY; `kinetrex serve --auth` keeps its key in ~/.kinetrex/serve.key)", "dim")
                    elif "context" in detail.lower() or "exceed" in detail.lower():
                        self._say("the conversation does not fit the context any more: /compact makes room (a summary replaces the older turns), /clear starts a new one; "
                                  "/kv gives more context", "dim")
                    return "refused"
                for raw in lines_of(resp):
                    if self._cancel.is_set():
                        stopped = True
                        break
                    line = raw.decode("utf-8", errors="replace").strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        ev = json.loads(payload)
                    except ValueError:
                        continue
                    if ev.get("timings"):
                        timings = ev["timings"]
                    count(ev)
                    choice = (ev.get("choices") or [{}])[0]
                    if choice.get("finish_reason"):
                        self.finish = choice["finish_reason"]
                    ch = choice.get("delta") or {}
                    for tc in ch.get("tool_calls") or []:
                        c = turn["calls"].setdefault(tc.get("index", 0), {"id": "", "name": "", "arguments": ""})
                        fn = tc.get("function") or {}
                        c["id"] = tc.get("id") or c["id"]
                        c["name"] += fn.get("name") or ""
                        c["arguments"] += fn.get("arguments") or ""
                    piece, reason = ch.get("content") or "", ch.get("reasoning_content") or ""
                    if not piece and not reason:
                        continue
                    if t_first is None:
                        t_first = time.time()
                        if self.last_ttft is None:
                            self.last_ttft = t_first - t_req  # request sent -> the first piece of the answer (the model's time to first token)
                    n_chunks += 1
                    if reason:
                        take("r", reason)
                    if piece:
                        for kind, seg in split.feed(piece):
                            take(kind, seg)
                self.t_end = time.time()
                if self._cancel.is_set():  # (the stop came while the server was silent: lines_of ended)
                    stopped = True
                return "stopped" if stopped else "ok"
            except (OSError, http.client.HTTPException) as e:
                self.t_end = time.time()
                if self._cancel.is_set():
                    stopped = True
                    return "stopped"
                close_turn(True)  # what was held back (a table, a word) is drawn before the notice
                done_working()
                self._say(kt_ui.paint(f"the connection to the model broke: {e}", "bad"))
                for fatal in self._tail_server_fatal():
                    self._say(fatal, "dim")
                return "broken"
            finally:
                self._sock = None
                # closed by a thread of its own: while the thread that reads (lines_of) is blocked in the stream, closing the response waits for it, until the server says something
                # (seconds, or minutes while it reads a prompt), and the chat must not wait with it. After a stop the server has been told by _abort (the socket is shut down).
                threading.Thread(target=close_quietly, args=(conn,), name="kt-close", daemon=True).start()

        def web_search(q):
            """the search, with the working line saying so; returns the text the model gets (the results as data, or why there are none)"""
            work.label = "Searching the web"
            try:
                found = kt_search.search(q, self.search_cfg.get("provider"), self.search_cfg.get(f"{self.search_cfg.get('provider') or 'duckduckgo'}_key"))
            except kt_search.SearchError as e:
                self._say(f"web search failed: {e}", "warn")
                return f"The web search for '{kt_search.clean(q)}' failed ({e}). Answer without it and say that the search did not work."
            finally:
                work.label = None
            self.sources.extend(found)
            return kt_search.wrap(q, found)

        scr.set_margin(2)
        scr.blank()
        tick(time.perf_counter())
        alone = threading.Event()  # without a pacer the working line has a drawing thread of its own

        def own_thread():
            kt_smooth.low_priority()
            while not alone.wait(1.0 / work.FPS):
                tick(time.perf_counter())

        drawer = None
        if self.smooth_delay <= 0 and wst["on"] and work.kind != "off":
            drawer = threading.Thread(target=own_thread, name="kt-working", daemon=True)
            drawer.start()
        elif self.ram_on and wst["on"] and work.kind == "off":  # (a still working line has no drawing thread: this one only watches for a stall)
            def watch():
                while not alone.wait(1.0):
                    before = work.ver
                    check_stall(time.perf_counter())
                    if work.ver != before:
                        tick(time.perf_counter(), force=True)
            drawer = threading.Thread(target=watch, name="kt-stall-watch", daemon=True)
            drawer.start()
        msgs, extra, searches, retried, choice_mode, nudged = list(self.messages), [], 0, False, None, False
        effort_retries = [0]
        tools_on = self.web and not self.offline
        self._live_toggle = live_toggle
        try:
            while True:
                open_turn()
                st = request(self._body(msgs, choice_mode))
                if st == "again":
                    continue
                if st in ("refused", "broken"):
                    return None, None, True
                close_turn(st == "stopped")
                if st == "stopped" or not tools_on:
                    break
                if choice_mode == "none":  # no more searches: the model answers. When it asks for one anyway it is told once to answer now
                    if turn["cut"] and not nudged:
                        nudged = True
                        msgs.append({"role": "user", "content": FINAL_NUDGE})  # (not kept in the conversation)
                        continue
                    break
                calls = [c for _, c in sorted(turn["calls"].items())]
                markup = any(m in turn["text"] for m in TOOL_MARKS)
                if not calls and not markup:
                    break
                q = kt_search.tool_query(calls[0]["arguments"]) if calls and calls[0]["name"] == "web_search" else None
                if q is None:
                    if not retried:  # malformed: ask once more
                        retried = True
                        continue
                    self._say("the model's web search call was malformed twice: it answers without the web", "warn")
                    choice_mode = "none"
                    continue
                if not self.web:
                    cid = calls[0]["id"] or f"call_{searches + 1}"
                    am = {"role": "assistant", "content": turn["text"], "tool_calls": [{"id": cid, "type": "function", "function": {"name": "web_search",
                                                                                                                               "arguments": calls[0]["arguments"]}}]}
                    if turn["reasoning"]:
                        am["reasoning_content"] = turn["reasoning"]
                    tm = {"role": "tool", "tool_call_id": cid, "content": "Web search is currently OFF (offline mode). Do not search the web; answer directly from your own knowledge."}
                    msgs += [am, tm]
                    choice_mode = "none"
                    continue
                if searches >= MAX_WEB_SEARCHES:
                    choice_mode = "none"
                    continue
                searches += 1
                self._say(f"searching the web: {q}", "dim")
                result = web_search(q)
                cid = calls[0]["id"] or f"call_{searches}"
                am = {"role": "assistant", "content": turn["text"], "tool_calls": [{"id": cid, "type": "function", "function": {"name": "web_search",
                                                                                                                           "arguments": calls[0]["arguments"]}}]}
                if turn["reasoning"]:
                    am["reasoning_content"] = turn["reasoning"]
                tm_turn = {"role": "tool", "tool_call_id": cid, "content": result + (LAST_SEARCH if searches >= MAX_WEB_SEARCHES else "")}
                tm_hist = {"role": "tool", "tool_call_id": cid, "content": result}
                msgs += [am, tm_turn]
                extra += [am, tm_hist]
                if searches >= MAX_WEB_SEARCHES:
                    choice_mode = "none"
                if self._cancel.is_set():
                    stopped = True
                    break
            self.t_end = self.t_end or time.time()
        except KeyboardInterrupt:
            stopped = True
            self.t_end = time.time()
            close_turn(True)
        finally:
            self._live_toggle = None
            alone.set()
            if drawer is not None:
                drawer.join()
            if cur["pacer"]:
                cur["pacer"].close()
            done_working()
        if timings is None and t_first:  # no server timings: count the pieces ourselves
            timings = {"predicted_n": n_chunks, "predicted_per_second": n_chunks / max(1e-3, (self.t_end or time.time()) - t_first), "prompt_n": 0, "prompt_per_second": 0.0}
        text = cut_markup(turn["text"]) if tools_on else turn["text"]
        if tools_on and turn["cut"] and not text.strip() and not stopped:  # it asked for another search instead of answering
            self._say(f"the model asked for another web search instead of answering ({MAX_WEB_SEARCHES} per turn are allowed): ask again, or Alt+W turns the web off", "warn")
            self.last_text, self.last_reasoning, self.last_timings = "", turn["reasoning"], timings
            self.extra = []
            return None, timings, stopped
        self.last_text, self.last_reasoning, self.last_timings = text, turn["reasoning"], timings
        self.extra = extra
        return text, timings, stopped

    PROVIDER_NAMES = {"duckduckgo": "DuckDuckGo Lite", "tavily": "Tavily", "brave": "Brave Search"}  # (DuckDuckGo: its lite page; the html page only when that finds nothing)

    def set_web(self, arg="", quiet=False):
        """Alt+W: web search on / off (an argument "on" / "off" says which). quiet: while an answer is written only the status line changes, the notes wait for its end"""
        say = self._after_notes.append if quiet else (lambda t: self._note(*t))
        if self.offline:
            say(("web search is off for this run (--offline)", "dim"))
            return
        want = {"on": True, "off": False, "": not self.web}.get(arg.strip().lower())
        if want is None:
            say(("web search: on or off", "warn"))
            return
        self.web = want
        provider = (self.search_cfg.get("provider") or "duckduckgo").lower()
        if want and not self.web_told:
            self.web_told = True
            say((f"web search on: the model may send a short query to {self.PROVIDER_NAMES.get(provider, provider)}, out of this laptop (Alt+W turns it off)", "warn"))
        else:
            say((f"web search {'on' if want else 'off'}", "dim"))
        if self.messages:
            n = sum(len(self._text_of(m)) for m in self.messages) // 4
            eta = f", ~{n / self.prefill_tps:.0f} s" if self.prefill_tps else ""
            say((f"the next answer reads the whole conversation again (~{n} tokens{eta}): the search tool is part of the model's instructions, "
                 f"so the model's saved memory of the conversation no longer matches", "dim"))
        self._draw()

    def set_think(self, arg="", quiet=False):
        """Alt+T: the next official thinking level for this model; an argument names one"""
        say = self._after_notes.append if quiet else (lambda t: self._note(*t))
        levels = self.think_levels()
        prev = self.think
        raw = arg.strip().lower()
        if not raw:
            cur = prev if prev in levels else (self._resolve_think(prev) or levels[0])
            nxt = levels[(levels.index(cur) + 1) % len(levels)]
        else:
            nxt = self._resolve_think(raw)
            if nxt is None:
                say((f"thinking: {', '.join(levels)}", "warn"))
                return
        self.think = nxt
        if raw in ("off", "none") and self._is_flint():
            say((f"Flint has no off switch; thinking {nxt}: up to {self._think_budget(nxt)} tokens of thinking before the answer", "dim"))
        elif nxt == "off":
            note = "thinking off: the model answers at once"
            if self.messages and self._effort_changes_token0(prev, nxt):
                note += " (next turn re-reads chat)"
            say((note, "dim"))
        else:
            note = f"thinking {nxt}: up to {self._think_budget(nxt)} tokens of thinking before the answer"
            if self.messages and self._effort_changes_token0(prev, nxt):
                note += " (next turn re-reads chat)"
            say((note, "dim"))
        self._draw()

    @staticmethod
    def _preview(text, width):
        """the one line a folded block shows of the thinking: its first line, cut to `width` cells, with an ellipsis when there is more"""
        uni = kt_ui.state["glyphs"] != "ascii"
        lines = [" ".join(x.split()) for x in text.strip().splitlines() if x.strip()]
        first = lines[0] if lines else ""
        ell = "…" if uni else "..."
        if kt_screen.str_width(first) > width:
            keep, w = [], 0
            for ch in first:
                cw = kt_screen.char_width(ch)
                if w + cw > width - len(ell):
                    break
                keep.append(ch)
                w += cw
            return "".join(keep).rstrip() + ell
        return first + (" " + ell if len(lines) > 1 and kt_screen.str_width(first) + 2 <= width else "")

    @staticmethod
    def _thought_lines(text, width=80):
        """count wrapped visual lines in thinking text"""
        s = (text or "").strip()
        if not s:
            return 0
        w = max(20, int(width or 80))
        total = 0
        for ln in s.splitlines():
            t = ln.strip()
            if t:
                total += max(1, (kt_screen.str_width(t) + w - 1) // w)
        return max(1, total)

    def _draw_fold(self, s, f, open_, title_only=False):
        """a thinking block on screen `s`: the 'Thought for N s (M lines)' line, and under it the thinking itself when open, else one line of it"""
        s.set_margin(2)
        n_lines = self._thought_lines(f.get("text", ""), s.right() - 4)
        lword = f" ({n_lines} {'line' if n_lines == 1 else 'lines'})" if n_lines else ""
        head = ("thinking" if f.get("live") else f"Thought for {f['secs']} s") + lword
        s.put(head, "think+italic")  # (live: the model still thinks, the block under the question)
        s.put((" · " if kt_ui.state["glyphs"] != "ascii" else ", ") + ("Ctrl+O folds it" if open_ else "Ctrl+O shows it"), "dim")
        s.newline()
        if title_only:
            return
        s.set_margin(4)
        s.put(f["text"] if open_ else self._preview(f["text"], s.right() - 4), "think")
        s.newline()

    def _fold_rows(self, f, open_, title_only=False):
        """the rows of a thinking block as the screen draws them"""
        return self.scr.render_rows(lambda s: self._draw_fold(s, f, open_, title_only))

    def _shift_folds(self, edited, delta):
        """rows were added (or taken out) at the block `edited`: the blocks under it are that many rows lower (higher)"""
        for g in self.folds + self._marks:
            if g is not edited and g["row"] is not None and g["row"] > edited["row"]:
                g["row"] += delta

    def _set_folds(self, want_open):
        """Ctrl+O on the fullscreen screen: every thinking block that has been drawn opens or closes where it stands. Open, the thinking is under the 'Thought for N s' line, above
        the answer; closed, it is gone from there. The view goes to the last block that opened when it is out of sight. Returns how many blocks changed"""
        scr = self.scr
        n, last = 0, None
        with scr.atomic():
            todo = sorted((f for f in self.folds if f["row"] is not None and f["span"] is not None and f["open"] != want_open and not f.get("live")), key=lambda f: f["row"], reverse=True)
            for f in todo:  # from the bottom: the rows above a block do not move while a block under them changes
                rows = self._fold_rows(f, want_open)
                delta = scr.edit_rows(f["row"], f["span"], rows)
                if delta is None:  # it is not in the screen's model any more (dropped from the history): it stays as it is
                    f["row"] = None
                    continue
                f["span"], f["open"] = len(rows), want_open
                self._shift_folds(f, delta)
                n, last = n + 1, f if last is None else last
            if n:
                scr.show_edits(reveal=last["row"] if want_open else None)
        return n

    def toggle_thinking(self, busy=False):
        """Ctrl+O: the thinking in full / folded. Fullscreen: every block of thinking on the screen opens or closes where it stands (under the 'Thought for N s' line, above the
        answer). While the model thinks it is drawn from now on (everything thought so far first, once), and what is drawn goes away again (fullscreen) with the next Ctrl+O, its last
        words on the working line; on the other screens it is printed at the end for the last answer. It stays the way it was set for the next answers"""
        self.think_open = not self.think_open
        changed = self._set_folds(self.think_open) if self.scr.shadow is not None else 0
        if busy and self._live_toggle is not None:
            self._live_toggle()  # (the thinking of this answer: drawn, or only on the working line)
        if self.scr.shadow is not None:
            if not changed and not busy:
                self._note("thinking is shown in full from now on (Alt+T turns thinking on)" if self.think_open else "thinking is folded: 'Thought for N s' (Ctrl+O shows it)", "dim")
            return
        if busy:
            return
        if not self.think_open:
            self._say("thinking is folded: 'Thought for N s' (Ctrl+O shows it)", "dim")
            return
        if not any(t.strip() for _, t in self.thoughts):
            self._say("thinking is shown in full from now on (Alt+T turns thinking on)", "dim")
            return
        for secs, text in self.thoughts:
            self.scr.set_margin(2)
            self.scr.blank()
            self.scr.put(f"Thought for {secs} s", "think+italic")
            self.scr.newline()
            self.scr.set_margin(4)
            self.scr.put(text.strip(), "think")
            self.scr.newline()
        self.scr.set_margin(2)
        self.scr.blank()
        self.scr.flush()
        self._say("thinking is shown in full from now on (Ctrl+O folds it)", "dim")

    def paste(self, quiet=False):
        """Alt+V: the image on the clipboard (a screenshot, a copied picture, or pictures copied in the Explorer) goes with the next question"""
        if quiet:  # an answer is being written: the server cannot be restarted for the vision projector now
            self._after_notes.append(("__paste__", None))
            return
        try:
            paths = self.paste_image()
        except OSError as e:
            self._note(str(e), "warn")
            return
        if not paths:
            self._note("no image on the clipboard (Alt+V pastes a screenshot or a copied picture; text is pasted as usual)", "dim")
            return
        for p in paths:
            ok = self.attach(p)
            if os.path.basename(p).startswith("kinetrex-clip-"):  # our own temporary file
                try:
                    os.remove(p)
                except OSError:
                    pass
            if not ok:
                break

    def _attach_text(self, path, strict):
        """the text of a picture, read by Windows (kt_image.ocr), goes with the next question. True when attached, False when refused (said); None when the picture should go the other
        way (only without strict: Windows cannot read it here, or found no text in it)"""
        try:
            img = kt_image.ocr(path)
        except kt_image.ImageError as e:
            if not strict:
                return None
            self._say(str(e), "warn")
            return False
        if not img["text"].strip():
            if strict:
                self._say(f"no text found in {img['name']}", "warn")
                return False
            self._say(f"no text found in {img['name']}: it is not a screenshot of text, so the model is asked to see it", "dim")
            return None
        self.images.append(img)
        self.ctx_used += img["tokens"]
        self._say(kt_image.describe(img, self.prefill_tps), "dim")
        self._draw()
        return True

    def attach(self, path):
        """an image for the next question. Config [image] reader: "vision" = the model sees it (kt_image.load; the vision projector must be loaded, and loading it restarts the server:
        the model's memory of the conversation is gone and it is read again, minutes here), "ocr" = Windows reads the text in it (half a second, nothing to load) and the text goes
        with the question, "auto" (the default) = vision when the projector is loaded already, else the text, and the picture itself only when there is no text in it. True when attached"""
        reader = str(self.image_cfg.get("reader") or "auto").lower()
        if self.vision is None and reader != "ocr":
            self._n_ctx()
        if reader == "ocr" or (reader == "auto" and not self.vision):
            got = self._attach_text(path, strict=reader == "ocr")
            if got is not None:
                return got
        if not self.vision and self.vision_loader is not None:
            self._load_vision()
        if not self.vision:
            self._say("this model file has no vision projector (mmproj-*.gguf next to it, loaded with the model), so it cannot see images: "
                      "the image was not sent", "warn")
            return False
        try:
            img = kt_image.load(path, kt_image.env_max_side(self.image_cfg))
        except kt_image.ImageError as e:
            self._say(str(e), "warn")
            return False
        self.images.append(img)
        self.ctx_used += img["tokens"]
        self._say(kt_image.describe(img, self.prefill_tps), "dim")
        self._draw()
        return True

    def _load_vision(self):
        """the chat started without the vision projector (it costs ~3% decode speed while loaded): the first image restarts the server with it. The conversation stays here, the
        server reads it again with the next question"""
        n = self.ctx_used
        cost = f" ({n} tokens{f', ~{n / self.prefill_tps:.0f} s at {self.prefill_tps:.0f} t/s' if self.prefill_tps else ''})" if n > 0 else ""
        self._say("the vision projector is not loaded (loaded it takes 0.9 GB of the expert pool and ~3% of the decode speed): the server restarts with it, about 30 s; "
                  "the conversation is read again with your next question" + cost, "dim")
        box = {}
        loader, self.vision_loader = self.vision_loader, None  # once: a failed restart is not tried again by every image
        if self.scr.mode == "pinned" and self.bar is not None:
            self._wait_ready(lambda: box.setdefault("r", loader()) is not None, label="Loading the vision projector", interruptible=False)
        else:
            self._say("restarting the server ...", "dim")
            box["r"] = loader()
        r = box.get("r")
        self.vision = None
        self._n_ctx()  # /props again: can it see now?
        if r:
            self.ctx_used = 0
            self.prefill_tps = None
            if r.get("pool_mib"):
                self.pool_mib = r["pool_mib"]
            self._say("the vision projector is loaded", "dim")
        else:
            self._say("the vision projector could not be loaded: the chat goes on without it", "warn")
        self._draw()

    def _last_user(self):
        return next((i for i in range(len(self.messages) - 1, -1, -1) if self.messages[i]["role"] == "user"), None)

    @staticmethod
    def _text_of(m):
        c = m.get("content")
        if isinstance(c, list):
            return " ".join(x.get("text", "") for x in c if x.get("type") == "text") + "".join(" [image]" for x in c if x.get("type") == "image_url")
        return c or ""

    def retry(self):
        """/retry: the last answer is taken back and the same question (with its images or search results) is asked again. Fullscreen: the old answer, what stands under it and
        the /retry line leave the screen, and the new answer is drawn under the question where the old one was"""
        i = self._last_user()
        if i is None:
            self._say("nothing to retry yet", "dim")
            return
        q = self.messages[i]
        self.messages = self.messages[:i]
        if not self.messages:
            self._effort_lock = None
        if not self._take_back_rows(q):  # (the other screens cannot take rows back: the old answer stays above)
            self._say(f"again: {self._text_of(q)[:80]}", "dim")
        self._generate(None, content=q["content"], echo=False, msg=q)

    def _take_back_rows(self, q):
        """fullscreen: everything on the screen under the question `q` (its answer, the speed line, what the commands since said, the /retry that is being run) goes; the cursor
        stands under the question. False when that cannot be done (another screen, a conversation that was not drawn here, rows that were dropped from the history)"""
        scr = self.scr
        mark = next((m for m in self._marks if m["msg"] is q), None)
        if mark is None or mark["row"] is None or scr.shadow is None or not scr.pinned_on:
            return False
        with scr.atomic():
            top = scr.row_mark()
            if top is None or scr.edit_rows(mark["row"], top - mark["row"], []) is None:
                return False
            scr.show_edits()
        self.folds = [f for f in self.folds if f["row"] is None or f["row"] < mark["row"]]
        self._marks = [m for m in self._marks if m["row"] is None or m["row"] <= mark["row"]]
        return True

    def undo(self):
        """/undo: the last question and its answer leave the conversation (they stay on the screen); the next question goes on from before them"""
        i = self._last_user()
        if i is None:
            self._say("nothing to undo", "dim")
            return
        q = self.messages[i]
        self.messages = self.messages[:i]
        if not self.messages:
            self._effort_lock = None
        self._say(f"taken back: {self._text_of(q)[:80]}", "dim")
        self.autosave()

    def rewind(self, arg=""):
        """/rewind [N]: pick which user message to rewind to (removes that turn and everything after it)"""
        user_idxs = [i for i, m in enumerate(self.messages) if m.get("role") == "user"]
        if not user_idxs:
            self._say("nothing to rewind yet", "dim")
            return
        arg = arg.strip()
        if not arg:
            # Newest first so the most recent turn is at the top of the picker
            rev = list(reversed(user_idxs))
            items = [(f"{n:>2}  {self._text_of(self.messages[idx]).replace(chr(10), ' ')[:76]}", f"@{idx}") for n, idx in enumerate(rev, 1)]
            if self.scr.mode == "pinned" and self.bar is not None:
                self.bar.choice = {"cmd": "rewind", "sel": 0, "items": items, "armed": None,
                                   "title": "rewind: choose which message to rewind before",
                                   "hints": ("Up/Down choose · Enter rewinds · Esc closes", "Up/Down · Enter · Esc", "Esc")}
                self._draw()
                return
            for n, idx in enumerate(rev, 1):
                self._say(f"{n:>2}  {self._text_of(self.messages[idx])[:76]}")
            self._hint("/rewind N rewinds to before message N")
            return
        rev = list(reversed(user_idxs))
        if arg.startswith("@") and arg[1:].isdigit() and int(arg[1:]) in user_idxs:
            target_idx = int(arg[1:])
        elif arg.isdigit() and 1 <= int(arg) <= len(rev):
            target_idx = rev[int(arg) - 1]
        else:
            self._say(f"/rewind takes a number 1..{len(rev)}", "warn")
            return
        q = self.messages[target_idx]
        dropped = sum(1 for i in user_idxs if i >= target_idx)
        self.messages = self.messages[:target_idx]
        if not self.messages:
            self._effort_lock = None
        self.ctx_used = 0
        self._warm_cancel()
        restored = self._turn_rewind_slot(target_idx)
        if self.scr.mode == "pinned" and self.bar is not None:
            self.thoughts, self.folds, self._marks, self._ruled, self._note_mark = [], [], [], False, None
            self.scr.clear_all()
            self._draw()
            self._start_screen(animate=False)
            if self.messages:
                self._replay()
                self.scr.blank()
        self._say(f"rewound {dropped} turn{'s' if dropped != 1 else ''} (to before: {self._text_of(q)[:70]})"
                  + (f" · the server's memory is back ({restored} tokens, 0 read again)" if restored else ""), "dim")
        self.autosave()

    def chats_dir(self):
        return self.dir.parent / "chats"

    def _chat_slot_name(self, cid):
        return f"chat_{cid}.bin"

    def _save_chat_slot(self):
        """save the live KV slot for the current chat so /resume can restore it without re-reading"""
        if not self.messages or not self.autosave_on or not self.chat_id:
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            self._slot("save", self._chat_slot_name(self.chat_id))
            slots = sorted(self.dir.glob("chat_*.bin"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in slots[5:]:
                with contextlib.suppress(OSError):
                    old.unlink()
        except Exception:
            pass

    # ------------------------------------------------------------------ /rewind without reading the conversation again
    def _turn_fp(self, n):
        """a fingerprint of the first n messages: a snapshot is only loaded when the conversation up to it is the one it was taken of"""
        h = hashlib.sha1()
        for m in self.messages[:n]:
            h.update(f"{m.get('role')}\x00{self._text_of(m)}\x00{m.get('reasoning_content') or ''}\x01".encode("utf-8", "replace"))
        return h.hexdigest()

    def _turn_meta(self):
        return (self.model_id, self.n_ctx, self.kv_type)

    def _turn_save_wait(self, timeout=30):
        t = self._turn_save
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout)

    def _turn_save_start(self):
        """after an answer: the server's memory of the conversation goes to a slot file, in the background, while the user reads and types. The ring keeps the last
        TURN_SLOTS_KEEP of them: /rewind to before a question loads the one that was taken before it (0 tokens read again). Not with --attach (the server's slot folder is unknown)"""
        if not self._turn_slots_on or not self.messages:
            return
        n = len(self.messages)
        entry = {"n": n, "name": f"turn_{self.chat_id}_{n}.bin", "fp": self._turn_fp(n), "meta": self._turn_meta()}
        self._turn_save_wait()
        t = threading.Thread(target=self._turn_save_run, args=(entry,), name="kt-turn-slot", daemon=True)
        self._turn_save = t
        t.start()

    def _turn_save_run(self, entry):
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            if not self._turn_swept:  # slot files of chats that were killed (not ended): older than half a day
                self._turn_swept = True
                for old in self.dir.glob("turn_*.bin"):
                    with contextlib.suppress(OSError):
                        if time.time() - old.stat().st_mtime > 12 * 3600:
                            old.unlink()
            if shutil.disk_usage(self.dir).free < TURN_SLOT_MIN_FREE_GIB * (1 << 30):
                return
            r = self._slot("save", entry["name"], 120)
            if not isinstance(r, dict) or r.get("error") or not r.get("n_saved"):
                self._turn_slots_on = False  # this server does not keep slots (or cannot): no more tries, /rewind reads as before
                return
            with self._turn_lock:
                self._turn_slots = [e for e in self._turn_slots if e["n"] < entry["n"]] + [entry]  # (a longer snapshot is of a conversation that is not here any more)
                drop, keep = self._turn_slots[:-TURN_SLOTS_KEEP], self._turn_slots[-TURN_SLOTS_KEEP:]
                self._turn_slots = keep
            for e in drop:
                with contextlib.suppress(OSError):
                    (self.dir / e["name"]).unlink()
        except Exception:  # noqa: BLE001  (a snapshot is a help, never a reason to disturb the chat)
            self._turn_slots_on = False

    def _turn_slots_clear(self, above=None):
        """delete the snapshot files (all of them, or the ones that cover more than `above` messages) and forget them"""
        self._turn_save_wait(10)
        with self._turn_lock:
            gone = [e for e in self._turn_slots if above is None or e["n"] > above]
            self._turn_slots = [e for e in self._turn_slots if e not in gone]
        for e in gone:
            with contextlib.suppress(OSError):
                (self.dir / e["name"]).unlink()

    def _turn_rewind_slot(self, n):
        """/rewind has cut the conversation to n messages: load the server's memory of those n (a snapshot taken when they were done). Returns the tokens that are back
        (0 = none: the next answer reads the conversation again, as it always did)"""
        if not self._turn_slots_on:
            return 0
        got = 0
        if n > 0:
            self._turn_save_wait()
            with self._turn_lock:
                e = next((x for x in self._turn_slots if x["n"] == n), None)
            if e is not None and (self.dir / e["name"]).is_file() and e["fp"] == self._turn_fp(n) and e["meta"] == self._turn_meta():
                try:
                    r = self._slot("restore", e["name"], 120)
                    got = int(r.get("n_restored") or 0) if isinstance(r, dict) and not r.get("error") else 0
                except Exception:  # noqa: BLE001
                    got = 0
            if got > 0:
                self.ctx_used = got
        self._turn_slots_clear(above=None if n == 0 else n)
        return got

    # ------------------------------------------------------------------ the warm-up of the first question and post-/compact cache
    def _warm_start(self, after_compact=False):
        """a one-token request in the background while the user types (first question or right after /compact): the expert pool, CUDA kernels and compacted prompt checkpoint
        are warmed before it counts. It is not part of the conversation (nothing goes into self.messages) and _warm_cancel, called by everything the user sends and at the end, stops it at once"""
        w = self._warm
        if not self.warmup_on or self.scr.mode in ("plain", "line"):
            return
        if w["thread"] is not None and w["thread"].is_alive():
            return
        if after_compact:
            if not self.messages or self.messages[-1].get("role") != "assistant":
                return
            snap_msgs, snap_len = self.messages, len(self.messages)
            body = self._body(list(snap_msgs) + [{"role": "user", "content": "."}])
        else:
            if self.messages:
                return
            snap_msgs, snap_len = None, 0
            body = self._body([{"role": "user", "content": "Hi"}])
        ram = (self._ram if self._ram is not None else avail_ram_mib()) if self.ram_on else None
        if ram is not None and ram < LOW_RAM_STALL_MIB:
            return  # a machine with no room gets no extra work
        body.update(max_tokens=1, stream=True)
        body.pop("tools", None)
        body.pop("tool_choice", None)
        cancel = w["cancel"] = threading.Event()
        w["state"] = "running"
        w["thread"] = threading.Thread(target=self._warm_run, args=(body, cancel, after_compact, snap_msgs, snap_len), name="kt-warmup", daemon=True)
        w["thread"].start()

    def _warm_run(self, body, cancel, seed_ctx=False, snap_msgs=None, snap_len=0):
        w, conn = self._warm, None
        try:
            conn = http.client.HTTPConnection(self.host, self.port, timeout=120)
            conn.request("POST", "/v1/chat/completions", body=json.dumps(body).encode(), headers=self._headers())
            w["sock"] = conn.sock
            if cancel.is_set():
                if w["cancel"] is cancel:
                    w["state"] = "cancelled"
                return
            resp = conn.getresponse()
            if resp.status >= 400:
                if w["cancel"] is cancel:
                    w["state"] = "cancelled" if cancel.is_set() else "failed"
                return
            for raw in resp:
                if cancel.is_set():
                    break
                line = raw.strip()
                if line == b"data: [DONE]":
                    break
                if seed_ctx and line.startswith(b"data: ") and not cancel.is_set():
                    try:
                        ev = json.loads(line[6:].decode("utf-8"))
                    except (ValueError, UnicodeDecodeError):
                        continue
                    tm, pp = ev.get("timings"), ev.get("prompt_progress")
                    if tm:
                        got = int(tm.get("cache_n") or 0) + int(tm.get("prompt_n") or 0)
                    elif pp:
                        got = int(pp.get("processed") or 0)
                    else:
                        got = 0
                    if got > 0 and not cancel.is_set() and self.messages is snap_msgs and len(self.messages) == snap_len:
                        self.ctx_used = got
                        if self.scr.mode == "pinned" and self.bar is not None:
                            self._draw()
            if w["cancel"] is cancel:
                w["state"] = "cancelled" if cancel.is_set() else "done"
        except Exception:  # noqa: BLE001  (a warm-up that fails is nobody's business)
            if w["cancel"] is cancel:
                w["state"] = "cancelled" if cancel.is_set() else "failed"
        finally:
            if w["cancel"] is cancel:
                w["sock"] = None
            if conn is not None:
                with contextlib.suppress(Exception):
                    conn.close()

    def _warm_cancel(self):
        """anything the user does ends the warm-up now: the connection is shut down (the server stops generating when it notices), nothing waits for it"""
        w = self._warm
        t = w["thread"]
        if t is None:
            return
        w["thread"] = None
        w["cancel"].set()
        s = w["sock"]
        if s is not None and t.is_alive():
            with contextlib.suppress(OSError):
                s.shutdown(socket.SHUT_RDWR)

    def _low_ram_note(self):
        """right before a question: under LOW_RAM_WARN_MIB marks the footer amber without spamming inline;
        at/under LOW_RAM_CRIT_MIB (150 MiB) escalates once inline until RAM recovers above LOW_RAM_WARN_MIB"""
        if not self.ram_on:
            return
        free = avail_ram_mib()
        if free is None:
            return
        self._ram = free
        if free >= LOW_RAM_WARN_MIB:
            self._ram_crit_shown = False
            return
        self.ram_low = True
        if free <= LOW_RAM_CRIT_MIB and not getattr(self, "_ram_crit_shown", False):
            self._ram_crit_shown = True
            self._say(f"RAM critically low: {free} MiB free. This answer may stall or freeze the PC: Esc stops it, /ram clean frees RAM (Alt+R shows what holds it)", "warn")

    def autosave(self, summary=None):
        """after every answer the conversation is written to chats/<id>.json (plus model/ctx/kv metadata for instant /resume)"""
        if not self.messages or not self.autosave_on:
            return
        try:
            d = self.chats_dir()
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{self.chat_id}.json"
            prev = {}
            if path.is_file():
                with contextlib.suppress(OSError, ValueError):
                    prev = json.loads(path.read_text(encoding="utf-8"))
            first = next((self._text_of(m) for m in self.messages if m["role"] == "user"), "")
            title = first[:80 - len(self.fork_mark)] + self.fork_mark  # a conversation that /fork made says so in the list
            payload = {"id": self.chat_id, "updated": time.strftime("%Y-%m-%d %H:%M"), "title": title,
                       "messages": self.messages, "model_id": self.model_id, "n_ctx": self.n_ctx, "kv_type": self.kv_type}
            if self._effort_lock:
                payload["effort_lock"] = self._effort_lock
            if summary or prev.get("summary"):
                payload["summary"] = summary or prev.get("summary")
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        except OSError as e:
            self._say(f"could not save the conversation: {e}", "warn")

    def saved_chats(self):
        out = []
        for f in sorted(self.chats_dir().glob("*.json"), key=lambda f: f.stat().st_mtime, reverse=True) if self.chats_dir().is_dir() else []:
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                out.append((f.stem, d.get("updated", ""), d.get("title", ""), d.get("messages", [])))
            except (OSError, ValueError):
                continue
        return out

    @staticmethod
    def _clean_title(title, limit=56):
        """one-line preview of a conversation title: strip newlines and markdown markers and cut on a word boundary"""
        t = re.sub(r"[*`]+", "", str(title or ""))
        t = re.sub(r"#+", " ", t)
        t = " ".join(t.split())
        if len(t) <= limit:
            return t
        cut = t[:max(1, limit - 3)]
        if " " in cut and cut.rfind(" ") >= limit // 2:
            cut = cut[:cut.rfind(" ")]
        return cut.rstrip(" ,;:-") + "..."

    def _resume_items(self):
        """all the saved conversations but the one that is open (newest first, at most 300) and the rows of the list that shows them. (A list of the last 10 looked as if a
        delete did nothing: the next older one took its place.)"""
        chats = [c for c in self.saved_chats() if c[0] != self.chat_id][:300]
        return chats, [(f"{n:>2}  {when}  {len(msgs):>3} messages  {self._clean_title(title, 72)}", str(n)) for n, (cid, when, title, msgs) in enumerate(chats, 1)]

    def _delete_saved_chat(self, cid):
        """a saved conversation is a file in ~/.kinetrex/chats: it goes for good. True when it is gone"""
        try:
            (self.chats_dir() / f"{cid}.json").unlink()
            return True
        except OSError as e:
            self._say(f"could not delete it: {e}", "warn")
            return False

    def resume_delete_pick(self, value):
        """Ctrl+D and then Enter in the list of /resume: the chosen conversation is deleted and the list shows what is left"""
        chats, _ = self._resume_items()
        if not (value.isdigit() and 1 <= int(value) <= len(chats)):
            return
        cid, when, title, msgs = chats[int(value) - 1]
        if self._delete_saved_chat(cid):
            self._del_count += 1
            short = self._clean_title(title, 52)
            chats, items = self._resume_items()
            ch = self.bar.choice if self.bar is not None else None
            empty = ch is not None and not items
            msg = f"deleted '{short}'" if self._del_count == 1 else f"deleted {self._del_count} conversations (last: '{short}')"
            if empty:
                msg += " · no saved conversations left"
                self._del_count = 0
            self._note(msg, "dim")
            if ch is not None:
                if items:
                    ch["items"], ch["sel"] = items, min(ch["sel"], len(items) - 1)
                else:
                    self.bar.choice = None
        self._draw()

    def _resume_delete(self, rest):
        """/resume delete N yes, /resume delete all yes: the typed way (the list has its own: Ctrl+D). It asks once more because it is for good"""
        parts = rest.split()
        yes = parts[-1:] == ["yes"]
        target = parts[0] if parts and parts[0] != "yes" else ""
        chats, _ = self._resume_items()
        if target == "all":
            every = [c for c in self.saved_chats() if c[0] != self.chat_id]
            if not every:
                self._say("no saved conversations to delete", "dim")
            elif not yes:
                self._say(f"this deletes all {len(every)} saved conversations (not the one that is open) for good: type /resume delete all yes to go on", "warn")
            else:
                n = sum(1 for c in every if self._delete_saved_chat(c[0]))
                self._say(f"deleted {n} saved conversations", "dim")
            return
        if not (target.isdigit() and 1 <= int(target) <= len(chats)):
            self._say("/resume delete N (the number in the list) or /resume delete all", "warn")
            return
        cid, when, title, msgs = chats[int(target) - 1]
        short = self._clean_title(title, 50)
        if not yes:
            self._say(f"this deletes '{short}' ({len(msgs)} messages) for good: type /resume delete {target} yes to go on", "warn")
        elif self._delete_saved_chat(cid):
            self._say(f"deleted '{short}'", "dim")

    def sessions_command(self, arg):
        """/sessions: the sessions saved with /save NAME and their size on disk (the server's memory of a conversation is 0.4-0.6 GiB each); /sessions delete NAME removes one"""
        parts = arg.split()
        if parts[:1] == ["delete"]:
            if len(parts) < 2:
                self._say("/sessions delete NAME", "warn")
                return
            binp, jsp = self._paths(parts[1])
            found = [f for f in (binp, jsp) if f.is_file()]
            if not found:
                self._say(f"no saved session '{parts[1]}'", "dim")
                return
            freed = 0
            for f in found:
                freed += f.stat().st_size
                f.unlink()
            self._say(f"deleted the session '{parts[1]}' ({freed / (1 << 20):.0f} MiB freed)", "dim")
            return
        names = self.sessions()
        if not names:
            self._say("no saved sessions yet: /save NAME", "dim")
            return
        for n in names:
            binp, _ = self._paths(n)
            self._say(f"{n}  " + kt_ui.paint(f"{binp.stat().st_size / (1 << 20):.0f} MiB" if binp.is_file() else "text only", "dim"))
        self._hint("/sessions delete NAME removes one, /load NAME continues one")

    def resume(self, arg):
        """/resume: saved conversations (newest first), picked with arrow keys; /resume N [compact] continues N (instant slot restore when matching, else full or summary)"""
        chats, items = self._resume_items()
        if arg.startswith("delete"):
            self._resume_delete(arg[6:])
            return
        if not chats:
            self._say("no saved conversations yet (every answer is saved; /resume lists them)", "dim")
            return
        if not arg and self.scr.mode == "pinned" and self.bar is not None:  # a list under the input: Up/Down choose, Enter continues it, Ctrl+D deletes it, Esc closes
            self._del_count = 0
            self._note_mark = None
            self.bar.choice = {"cmd": "resume", "sel": 0, "items": items, "armed": None, "title": "resume: choose a saved conversation", "deletable": True}
            self._draw()
            return
        if not arg:
            for n, (cid, when, title, msgs) in enumerate(chats, 1):
                self.scr.set_margin(2)
                self.scr.put(f"{n:>2}  ", "accent")
                self.scr.put(f"{when}  {len(msgs):>3} messages  ", "dim")
                self.scr.put(self._clean_title(title, 70))
                self.scr.newline()
            self._hint("/resume N continues conversation N (/resume N compact loads summary)")
            return
        parts = arg.split()
        want_compact = len(parts) > 1 and parts[1].lower().startswith("comp")
        if not (parts[0].isdigit() and 1 <= int(parts[0]) <= len(chats)):
            self._say(f"/resume takes a number 1..{len(chats)}", "warn")
            return
        cid, when, title, msgs = chats[int(parts[0]) - 1]
        meta = {}
        with contextlib.suppress(OSError, ValueError):
            meta = json.loads((self.chats_dir() / f"{cid}.json").read_text(encoding="utf-8"))
        self.autosave()
        self._save_chat_slot()
        self._turn_slots_clear()
        if want_compact and meta.get("summary"):
            msgs = [{"role": "user", "content": "A summary of our previous conversation:\n" + meta["summary"]},
                    {"role": "assistant", "content": "Understood, I will go on from this summary."}]
            self._effort_lock = None
        else:
            self._effort_lock = self._valid_effort_lock(meta.get("effort_lock"), meta.get("model_id"))
        self.messages, self.chat_id, self.ctx_used = msgs, cid, 0
        self.fork_mark = " (fork)" if title.endswith(" (fork)") else ""
        restored_n = 0
        slot_name = self._chat_slot_name(cid)
        slot_ok = (not want_compact and (self.dir / slot_name).is_file()
                   and meta.get("model_id") == self.model_id and meta.get("n_ctx") == self.n_ctx and meta.get("kv_type") == self.kv_type)
        if slot_ok:
            try:
                r = self._slot("restore", slot_name)
                restored_n = int(r.get("n_restored") or 0)
                if restored_n > 0:
                    self.ctx_used = restored_n
            except Exception:
                restored_n = 0
        if not restored_n:
            try:
                self._slot("erase")
            except Exception:
                pass
        if self.scr.mode == "pinned" and self.bar is not None:
            self.thoughts, self.folds, self._marks, self._ruled = [], [], [], False
            self.scr.clear_all()
            self._draw()
            self._start_screen(animate=False)
            self._replay()
            self.scr.blank()
        else:
            for m in msgs[-2:]:
                self._say((self._arrow() + " " if m["role"] == "user" else "● ") + self._text_of(m)[:90].strip(), "dim")
        if restored_n:
            self._say(f"resumed '{title[:60]}' ({len(msgs)} messages): instant slot restore ({restored_n} tokens, 0 re-read)", "dim")
        else:
            n = sum(len(self._text_of(m)) for m in msgs) // 4
            eta = f", ~{n / self.prefill_tps:.0f} s" if self.prefill_tps else ""
            extra = " (summary)" if want_compact and meta.get("summary") else ""
            self._say(f"resumed '{title[:60]}' ({len(msgs)} messages{extra}): the next question reads it (~{n} tokens{eta})", "dim")

    def _new_chat_id(self):
        """the name of the file of a new conversation (the time, with a number when that name is taken)"""
        base, n = time.strftime("%Y%m%d-%H%M%S"), 1
        cid = base
        while cid == self.chat_id or (self.chats_dir() / f"{cid}.json").exists():
            n += 1
            cid = f"{base}-{n}"
        return cid

    def _banner(self):
        """(version, the lines next to the dino): what `kinetrex chat` printed at its start (kt_ui.start_banner), with the context and the cache type as they are now"""
        b = kt_ui.start_banner or {}
        sep = " · " if kt_ui.state["glyphs"] != "ascii" else ", "
        bits = list(b.get("facts") or [])
        ctx = (self.n_ctx or b["ctx"]) if b.get("ctx") else None  # only when the banner at the start said it (a chat attached to a server does not know it then)
        if ctx:
            bits.append(f"ctx {short_k(ctx)}" + (f" · kv {self.kv}" if self.kv else ""))
        return b.get("version") or "v1.0.0", [b.get("first") or self.model_name or "KineT-rex"] + ([sep.join(bits)] if bits else [])

    def _start_screen(self, animate=True):
        """the dino banner at the top of the screen and one empty line under it: the start of a chat (fullscreen: the alternate screen starts empty, so it is drawn here, walking)
        and a fresh screen after /clear (standing)"""
        self._banner_at = self.scr.row_mark()
        frames = kt_ui.banner_frames(*self._banner(), animate=animate)
        self.scr.play(frames, delay=0.085 if len(frames) > 1 else 0)
        self.scr.blank()
        self.scr.flush()

    def _refresh_banner(self):
        """the facts line of the banner on the screen says the context and the cache type as they are now (after /kv or Alt+K restarted the model with another cache)"""
        if self._banner_at is None or self.scr.shadow is None:
            return
        rows = kt_ui.banner_frames(*self._banner(), animate=False)[-1]
        lo, hi = (1, 3) if len(rows) >= 3 else (0, 1)  # (the line that says the model, and the facts line)
        with self.scr.atomic():
            if self.scr.edit_rows(self._banner_at + lo, hi - lo, rows[lo:hi]) is None:
                self._banner_at = None  # (it is out of the screen's model: dropped from the history)
                return
            self.scr.show_edits()

    def clear(self):
        """/clear: a new conversation on a fresh screen, as if the chat had just started (the banner at the top, nothing of the old conversation under or above it, not in the
        scrollback either). The conversation that ends is saved as it is: /resume opens it again"""
        self.autosave()
        self._warm_cancel()
        self._turn_slots_clear()
        self.messages, self.ctx_used = [], 0
        self._effort_lock = None
        self.chat_id, self.fork_mark = self._new_chat_id(), ""
        self.thoughts, self.folds, self._marks, self._ruled = [], [], [], False
        try:
            self._slot("erase")
        except Exception:
            pass
        if self.scr.mode == "pinned" and self.bar is not None:
            self.scr.clear_all()
            self._draw()
            self._start_screen(animate=False)
            self._say("ready. type a question, or / for the commands", "dim")
        else:
            self._say("new conversation", "dim")

    def fork(self):
        """/fork: the conversation goes on in a copy of itself. The original is saved as it is now (/resume opens it again) and the copy under a name of its own from this
        moment on: try another way from here without losing the one that was taken. The model's memory of the conversation is the same, nothing is read again"""
        if not self.messages:
            self._say("nothing to fork yet: the conversation is empty", "dim")
            return
        if not self.autosave_on:
            self._say("this conversation is not saved (--no-save): a fork would lose the original, so it needs the saved conversations", "warn")
            return
        self.autosave()
        self.chat_id, self.fork_mark = self._new_chat_id(), " (fork)"
        self.autosave()
        self._say(f"forked: you go on in a copy of this conversation ({len(self.messages)} messages); the original stays in /resume", "dim")

    def toggle_mouse(self, busy=False):
        """Alt+M (fullscreen): the mouse wheel scrolls the conversation, or the mouse is the terminal's own again (select text, right-click paste)"""
        if self.scr.shadow is None:
            note = ("this chat is not fullscreen: the terminal's own scroll bar and mouse work as they are", "dim")
        else:
            self.mouse = not self.mouse
            set_mouse = getattr(self.inp, "set_mouse", None)
            if set_mouse:
                set_mouse(self.mouse)
            note = (("mouse: the wheel scrolls the conversation, a drag selects text and copies it. Alt+M gives the mouse back to the terminal", "dim") if self.mouse else
                    ("mouse: the terminal's own (select text, right-click paste); the wheel does not scroll the conversation, PgUp/PgDn do. Alt+M takes it back", "dim"))
        if busy:
            self._after_notes.append(note)
        else:
            self._note(*note)

    def compact(self, warm=True):
        """/compact: the whole conversation is replaced by a short summary the model writes (drawn as it comes). The summary is asked for at the end of the conversation, which
        the server has already read, so it costs only the summary itself; one question and one answer are enough to compact. When the conversation is so long that the server
        refuses the request, the last question and answer are left out of the summary and stay as they are"""
        if not self.messages:
            self._say("nothing to compact yet: the conversation is empty", "dim")
            return
        before = list(self.messages)
        i = self._last_user()
        # first try: all of it; second try (the server said it does not fit): everything before the last question, which then stays word for word
        tries = [(before, [])] + ([(before[:i], before[i:])] if i is not None and i >= 2 else [])
        for old, keep in tries:
            self.messages = list(old)
            self._say(f"compacting {len(old)} messages: the model writes a summary of them", "dim")
            self.last_text, self.last_stopped = "", True  # what an answer that did not happen would leave behind
            self._generate(COMPACT_ASK, echo=False, record=False)
            summary = (self.last_text or "").strip()
            if summary and not self.last_stopped:
                self.messages = [{"role": "user", "content": "A summary of our conversation so far (made by /compact):\n" + summary},
                                 {"role": "assistant", "content": "Understood, I will go on from this summary."}] + keep
                self._effort_lock = None
                self.ctx_used = 0
                self._turn_slots_clear()
                ram = (self._ram if self._ram is not None else avail_ram_mib()) if self.ram_on else None
                will_warm = bool(warm and self.warmup_on and self.scr.mode not in ("plain", "line") and (ram is None or ram >= LOW_RAM_STALL_MIB))
                tail = "pre-warming cache in the background" if will_warm else "the next question reads the shorter conversation once"
                self._say(f"compacted: {len(old)} messages became a summary of ~{len(summary) // 4} tokens; {tail}", "dim")
                self.autosave(summary=summary)
                if will_warm:
                    self._warm_start(after_compact=True)
                return
            if not self.refused:  # stopped by the user (or the connection broke): not tried again with less
                break
        self.messages = before
        self._say("no complete summary came back: the conversation is as it was", "warn")

    def export(self, arg):
        """/export FILE: the conversation as Markdown (the questions, the answers, the web searches; images by name)"""
        if not arg:
            self._say("/export FILE: the conversation as a Markdown file", "dim")
            return
        if not self.messages:
            self._say("nothing to export yet", "dim")
            return
        from pathlib import Path
        lines = [f"# KineT-rex conversation, {time.strftime('%Y-%m-%d %H:%M')}", ""]
        for m in self.messages:
            if m["role"] == "user":
                lines += ["## You", "", self._text_of(m), ""]
            elif m["role"] == "assistant":
                if m.get("tool_calls"):
                    q = kt_search.tool_query(m["tool_calls"][0]["function"].get("arguments", "")) or "?"
                    lines += [f"> searched the web: {q}", ""]
                if (m.get("content") or "").strip():
                    lines += ["## Model", "", m["content"], ""]
        path = Path(arg.strip().strip('"')).expanduser()
        try:
            path.write_text("\n".join(lines), encoding="utf-8", newline="\n")
        except OSError as e:
            self._say(f"could not write {path}: {e}", "warn")
            return
        self._say(f"exported {len(self.messages)} messages to {path.resolve()}", "dim")

    def open_feedback(self, quiet=False):
        """Alt+F: open the KineT-rex feedback page in the default browser and show the URL."""
        say = (lambda text, kind="dim": self._after_notes.append((text, kind))) if quiet else self._say
        opened = False
        try:
            opened = bool(webbrowser.open(FEEDBACK_URL))
        except Exception:
            opened = False
        if opened:
            say(f"feedback page opened in browser: {FEEDBACK_URL}", "dim")
        else:
            say(f"feedback page: {FEEDBACK_URL}", "dim")

    def _key(self, name, busy=False):
        """a shortcut key: Alt+W web search, Alt+T thinking, Alt+V paste an image, Alt+K more context, Alt+R the RAM panel, Alt+F feedback, Ctrl+O the thinking in full
        (what cannot be done while an answer is being written waits for its end)"""
        if name == "alt+w":
            self.set_web("", quiet=busy)
        elif name == "alt+t":
            self.set_think("", quiet=busy)
        elif name == "alt+v":
            self.paste(quiet=busy)
        elif name == "alt+f":
            self.open_feedback(quiet=busy)
        elif name == "ctrl+o":
            self.toggle_thinking(busy)
        elif name == "alt+m":
            self.toggle_mouse(busy)
        elif name == "alt+r":
            if busy:
                self._after_notes.append(("__ram__", None))
            else:
                self.ram_panel()

    # ------------------------------------------------------------------ context & cache type (/kv)
    def kv_options(self):
        """[(cache type, max context it leaves room for in this layout)] across f16, q8, lowloss, q4"""
        order = ("f16", "q8", "lowloss", "q4")
        return [(k, self.ctx_fits[k]) for k in order if self.ctx_fits.get(k)]

    def kv_text(self):
        return " · ".join(f"{k} max {short_k(n)}" + (" (now)" if k == self.kv_type else "") for k, n in self.kv_options())

    def _kv_picker_grid(self):
        """build 2D side-by-side (ctx x kv) choices for /kv: columns are f16, q8, lowloss, q4; rows are context sizes that fit"""
        opts = dict(self.kv_options())
        cols = ("f16", "q8", "lowloss", "q4")
        headers = ("f16 (exact)", "q8 (default)", "lowloss (+1.0%)", "q4 (+1.8%)")
        steps = [4096, 8192, 16384, 24576, 32768, 49152, 65536]
        step_set = set(steps)
        items = []
        if not opts and self.kv_loader is not None:
            row_keys = [(c, False) for c in (4096, 8192, 16384)]
        else:
            row_keys = [(c, False) for c in steps if any(opts.get(k) and c <= opts.get(k) for k in cols)]
            extra_max = sorted({opts[k] for k in cols if opts.get(k) and opts[k] not in step_set})
            for mx_val in extra_max:
                row_keys.append((mx_val, True))

        grid_rows = []
        for rk, is_max in row_keys:
            row = []
            for k in cols:
                mx = opts.get(k)
                match = None
                if not opts and self.kv_loader is not None:
                    match = (rk, short_k(rk))
                elif is_max:
                    if mx == rk:
                        match = (mx, f"{short_k(mx)} max")
                elif mx and rk <= mx:
                    match = (rk, short_k(rk))
                if match is None:
                    row.append(None)
                else:
                    c, label = match
                    is_now = (k == self.kv_type and c == self.n_ctx)
                    idx = len(items)
                    tag = "  (now)" if is_now else ""
                    items.append((f"{short_k(c):<4} · cache {k:<7} ({KV_COST.get(k, 'exact cache')}){tag}", f"{c} {k}"))
                    row.append({"idx": idx, "text": f"{label}{' (now)' if is_now else ''}", "now": is_now})
            if any(cell is not None for cell in row):
                grid_rows.append(row)
        grid = {"cols": cols, "headers": headers, "short_headers": cols, "rows": grid_rows}
        return items, grid

    def _kv_picker_items(self):
        """build independent (ctx, kv) choices that fit this GPU so users can pick e.g. 4k or 32k + q8 without being forced into q4"""
        return self._kv_picker_grid()[0]

    @staticmethod
    def _parse_ctx_tok(tok):
        s = tok.strip().lower()
        if s.endswith("k") and s[:-1].isdigit():
            return int(s[:-1]) * 1024
        if s.isdigit():
            v = int(s)
            return v * 1024 if v <= 256 else v
        return None

    def kv_command(self, arg):
        """/kv [CTX] [f16|q8|lowloss|q4]: pick context size and cache type independently; /kv with no args opens a picker"""
        opts = dict(self.kv_options())
        if self.kv_loader is None:
            self._say("context/cache cannot be changed here (this chat did not start its model)", "dim")
            return
        avail = tuple(opts) if opts else ("f16", "q8", "lowloss", "q4")
        arg = arg.strip()
        if not arg:
            items, grid = self._kv_picker_grid()
            if self.scr.mode == "pinned" and self.bar is not None and items:
                sel = next((i for i, (_, val) in enumerate(items) if val == f"{self.n_ctx} {self.kv_type}"), 0)
                self.bar.choice = {"cmd": "kv", "sel": sel, "items": items, "grid": grid, "armed": None,
                                   "title": "kv: choose context size and cache type (server restarts)",
                                   "hints": ("Arrows choose · Enter restarts · Esc closes", "Arrows · Enter · Esc", "Esc")}
                self._draw()
                return
            limits = self.kv_text() or "4k, 8k, 16k"
            self._say("context limits by cache type: " + limits + ". Example: /kv 4k q8  or  /kv q4", "dim")
            return
        want_kv, want_ctx = self.kv_type or "q8", None
        want_compact = False
        for raw in arg.split():
            tok = {"q8_0": "q8", "q4_0": "q4", "f16": "f16", "fp16": "f16"}.get(raw.lower(), raw.lower())
            if tok in ("compact", "--compact", "-c"):
                want_compact = True
            elif tok in avail or tok in ("f16", "q8", "lowloss", "q4"):
                want_kv = tok
            else:
                c = self._parse_ctx_tok(tok)
                if c is None:
                    self._say(f"/kv takes context (e.g. 4k, 16k, 32k) and/or cache ({', '.join(avail)})", "warn")
                    return
                want_ctx = c
        if want_kv not in avail:
            self._say(f"{want_kv} is not available in this layout; available: {', '.join(avail)}", "warn")
            return
        if opts and want_ctx and want_ctx > opts[want_kv]:
            self._say(f"{short_k(want_ctx)} with {want_kv} exceeds this GPU's limit ({short_k(opts[want_kv])}); pick a smaller ctx or smaller cache", "warn")
            return
        if want_kv == self.kv_type and (want_ctx is None or want_ctx == self.n_ctx):
            self._say(f"already running ctx {short_k(self.n_ctx)} · cache {self.kv_type}", "dim")
            return
        if self.messages and not want_compact and (self.ctx_used >= 0.8 * (self.n_ctx or 1) or len(self.messages) >= 8):
            self._say("tip: run /compact first if you want a fast ~3 s re-read instead of re-reading the full chat", "dim")
        elif want_compact and self.messages:
            self.compact(warm=False)
        self.set_kv(want_kv, ctx=want_ctx)

    def _run_server_restart(self, fn, label):
        self._warm_cancel()
        self._turn_slots_clear()  # (a restarted server is another memory: the snapshots are of the old one)
        box = {}
        if self.scr.mode == "pinned" and self.bar is not None:
            self._wait_ready(lambda: box.setdefault("r", fn()) is not None, label=label, interruptible=False)
        else:
            box["r"] = fn()
        return box.get("r")

    def set_kv(self, profile, ctx=None):
        """restart the server with cache `profile` and optional explicit `ctx`"""
        target_ctx = ctx or self.ctx_fits.get(profile) or self.n_ctx
        self._say(f"restarting with ctx {short_k(target_ctx)} · cache {profile}: about 30 s"
                  + (", then the conversation is read again" if self.messages else ""), "dim")
        r = self._run_server_restart(lambda: self.kv_loader(profile, ctx), f"Restarting ({short_k(target_ctx)} · {profile})")
        self.vision = None
        n = self._n_ctx()
        if r:
            self.kv_type, self.kv = profile, r.get("kv") or profile
            self.n_ctx = n or r.get("n_ctx") or self.n_ctx
            self.ctx_used, self.prefill_tps = 0, None
            if r.get("pool_mib"):
                self.pool_mib = r["pool_mib"]
            if r.get("ctx_fits"):
                self.ctx_fits = dict(r["ctx_fits"])
            self._refresh_banner()
            self._say(f"the model is back: ctx {short_k(self.n_ctx)} · cache {self.kv}", "dim")
        else:
            self.n_ctx = n or self.n_ctx
            self._say("the restart did not work: the model is back as it was", "warn")
        self._draw()

    # ------------------------------------------------------------------ another model (/model)
    def _model_rows(self, models):
        """the rows of the list of models: the number, the title, the tier, the size, whether it has its pack, the speed measured on the dev laptop, and which one runs"""
        sep = "  "
        w = max((len(m["title"]) for m in models), default=10)
        rows = []
        for n, m in enumerate(models, 1):
            bits = [f"{m['title']:<{w}}", f"{m['tier']:<7}", f"{m['size_gb']:>5.1f} GB", "pack " + ("yes" if m.get("pack") == "yes" else "no ")]
            if m.get("tps"):
                bits.append(f"{m['tps']} t/s")
            if m["id"] == self.model_id:
                bits.append("(running)")
            rows.append((f"{n:>2}{sep}" + sep.join(bits), m["id"]))
        return rows

    def model_command(self, arg):
        """/model: the models on this machine, picked with the arrow keys (the one that runs is marked); /model N or /model NAME switches. The server stops and starts with the other
        model (two do not fit the RAM), about 30 s and minutes for a big one, and the conversation stays here: the new model has no memory of it, so it reads it again with the
        next question"""
        if self.model_loader is None or self.model_list is None:
            self._say("the model cannot be changed here (this chat did not start its model: `kinetrex chat MODEL` does, --attach does not)", "dim")
            return
        models = self.model_list()
        if not models:
            where = f" ({self.models_dir})" if self.models_dir else ""
            self._say(f"no supported presets found in your models folder{where}. Run: kinetrex pull flint", "warn")
            return
        arg = arg.strip()
        if not arg:
            rows = self._model_rows(models)
            where = f" · folder: {self.models_dir}" if self.models_dir else ""
            hint = "choose a model (server restarts)" + where
            if self.scr.mode == "pinned" and self.bar is not None:
                sel = next((i for i, m in enumerate(models) if m["id"] == self.model_id), 0)
                self.bar.choice = {"cmd": "model", "sel": sel, "items": rows, "armed": None, "title": f"model: {hint}",
                                   "hints": ("Up/Down choose · Enter switches · Esc closes", "Up/Down · Enter · Esc", "Esc")}
                self._draw()
                return
            if self.models_dir:
                self._say(f"models folder: {self.models_dir} (install presets with: kinetrex pull <preset>)", "dim")
            for label, _ in rows:
                self._say(label)
            self._hint("/model N switches to model N")
            return
        pick = models[int(arg) - 1] if arg.isdigit() and 1 <= int(arg) <= len(models) else None
        if pick is None:
            key = arg.lower()
            names = lambda m: {m["id"].lower(), m["id"].lower().removeprefix("file:"), m["title"].lower()} | set(str(m.get("aliases") or "").lower().split())  # noqa: E731
            hits = [m for m in models if key in names(m)] or [m for m in models if any(n.startswith(key) for n in names(m))]
            pick = hits[0] if len(hits) == 1 else None
        if pick is None:
            self._say(f"/model takes a number 1..{len(models)} or the name of a model: " + ", ".join(m["id"] for m in models), "warn")
            return
        if pick["id"] == self.model_id:
            self._say(f"{pick['title']} is the model that runs", "dim")
            return
        self.set_model(pick)

    def set_model(self, pick):
        """stop the server and start it with the model `pick`; the conversation stays here and is read again, by the new model, with the next question"""
        n = self.ctx_used or sum(len(self._text_of(m)) for m in self.messages) // 4
        self._say(f"switching to {pick['title']}: the server stops and starts with it, about 30 s (a big model takes minutes)"
                  + (f", then it reads the conversation again (~{n} tokens)" if self.messages else "")
                  + ("; a model that streams from the SSD and has no pack yet gets it made first (a copy of its experts: minutes and as much disk as they are)" if pick.get("pack") != "yes" else ""), "dim")
        r = self._run_server_restart(lambda: self.model_loader(pick.get("spec") or pick["id"]), f"Loading {pick['title']}") or {"error": "the server did not start"}
        self.vision = None
        if r.get("error"):
            n_ctx = self._n_ctx()
            self.n_ctx = n_ctx or self.n_ctx
            self._say(f"the switch did not work: {r['error']}. The model that ran before is back", "warn")
            self._draw()
            return
        self.model_id = r.get("id") or pick["id"]
        self.model_name = r.get("name") or pick["title"]
        self._sys_mode = "system"  # (another chat template: it may take the system role)
        self._effort_mode = "auto"
        self._effort_levels = None
        self._off_effort = "none"
        self._effort_lock = None
        self._supports_system = True
        self._tmpl_is_flint = False
        self._tmpl_is_inkling = False
        self._has_enable_thinking = None
        self._tmpl_prefix_thinking = False
        self._tmpl_native_off = False
        n_ctx = self._n_ctx()  # /props again: the context, capabilities, and whether it can see
        self.kv_type, self.kv = r.get("kv_type") or self.kv_type, r.get("kv") or self.kv
        self.n_ctx = n_ctx or r.get("n_ctx") or self.n_ctx
        self.ctx_fits = dict(r.get("ctx_fits") or {})
        if "pool_mib" in r:
            self.pool_mib = r["pool_mib"]
        if "experts_mib" in r:
            self.experts_mib = r["experts_mib"]
        if r.get("ram_others") is not None:
            self.ram_others = r["ram_others"]
        if r.get("ram_reserve") is not None:
            self.ram_reserve = r["ram_reserve"]
        self.ram_low = None  # (the note of the start was about the other model)
        self.vision_loader = self._vision_loader0 if r.get("can_vision") else None
        self.ctx_used, self.prefill_tps = 0, None
        b = kt_ui.start_banner
        if isinstance(b, dict) and r.get("banner_first"):
            b["first"] = r["banner_first"]
        self._refresh_banner()
        self._say(f"{self.model_name} is running: context {short_k(self.n_ctx)}, cache {self.kv}"
                  + (". The next question makes it read the conversation again" if self.messages else ""), "dim")
        self._draw()

    def ram_panel(self):
        """/ram, Alt+R: a few lines in the conversation, read only: used and free, the expert pool, the five biggest programs, what /ram clean does"""
        if os.name != "nt":
            self._say("the RAM panel is for Windows", "dim")
            return
        import kt_ram
        self._notes = False
        s = kt_ram.snapshot()
        G = 1024.0
        used = s["total"] - s["avail"]
        scr = self.scr
        scr.set_margin(2)
        scr.blank()
        scr.put("RAM  ", "accent")
        scr.put(kt_ui.bar(used / max(1, s["total"]), 24, "fill"))
        scr.put(f"  {used / G:.1f} of {s['total'] / G:.1f} GiB used · {s['avail'] / G:.1f} free", None)
        scr.put(f" (standby {s['standby'] / G:.1f})" if s.get("standby") else "", "dim")
        scr.newline()
        if self.pool_mib:
            scr.line(f"     the expert pool of kinetrex: {self.pool_mib / G:.1f} GiB, locked in RAM", "dim")
        try:
            top = kt_ram.top_processes(5)
        except ImportError:
            top = []
            self._say("the list of programs is unavailable (psutil missing)", "dim")
        if top:
            scr.put("top  ", "accent")
            scr.put(" · ".join(f"{n.removesuffix('.exe')} {m / G:.1f}" for n, m in top) + " GiB", None)
            scr.newline()
        scr.hint("/ram clean does what RAMMap's Empty menu does, nothing is closed (Windows asks once for administrator rights) · /ram deep also empties the standby list")
        scr.flush()

    def ram_clean(self, arg):
        """/ram clean: what RAMMap's Empty menu does, for all programs at once (kt_ram.smart_clean: the working sets of every program, the system working set, the modified
        list, the priority 0 standby list). That needs administrator rights, so Windows asks once (UAC); nothing is closed or killed. When the prompt is declined the clean of
        your own programs is done instead. /ram deep also empties the whole standby list (asked once more). Never while the model works"""
        if os.name != "nt":
            self._say("/ram clean is for Windows", "dim")
            return
        import kt_ram
        G = 1024.0
        deep = arg.startswith("deep")
        model_up = self.ram_runner is None and kt_ram.llama_running()
        if deep and model_up:
            self._say("/ram deep empties the standby file cache (cannot purge while a model is running; use /ram clean to trim other apps safely)", "warn")
            return
        if deep and arg.split()[-1:] != ["yes"]:
            self._say("/ram deep also empties the standby list: Windows then drops its file cache, so the model files are read from the SSD again at the next "
                      "load (slower). Type /ram deep yes to go on", "warn")
            return
        self._say("cleaning RAM (keeping model pool & OS file cache hot)..." if model_up else "cleaning RAM (nothing is closed)...", "dim")
        try:
            min_mib = int(self.ram_cfg.get("min_mib", 16))
            if self.ram_runner:
                rep = self.ram_runner(deep)
            else:
                rep = kt_ram.smart_clean(deep, allow=self.ram_cfg.get("allow", ()), min_mib=min_mib, protect_model=model_up)
        except ImportError:
            self._say("the clean is unavailable (psutil missing)", "warn")
            return
        if self.results_dir:
            kt_ram.log_clean(rep, os.path.join(self.results_dir, "ram_clean.jsonl"))
        b, a = rep["before"]["avail"], rep["after"]["avail"]
        uni = kt_ui._uni()
        ok_mark = "✓" if uni else "ok"
        dot = " · " if uni else " - "
        arr = "→" if uni else "->"
        if rep.get("full"):
            self._say(f"{ok_mark} freed {rep['gain_mib'] / G:.1f} GiB (available {b / G:.2f} {arr} {a / G:.2f} GiB){dot}nothing closed", "dim")
            failed = [n for n, ok, _ in rep["steps"] if not ok]
            if failed:
                self._say("did not work: " + ", ".join(failed), "warn")
        else:
            if rep.get("fallback"):
                self._say(f"{rep['fallback']}: only your own programs were trimmed", "warn")
            self._say(f"{len(rep.get('trimmed', []))} programs trimmed (nothing closed): available {b / G:.2f} {arr} {a / G:.2f} GiB ({rep['gain_mib']:+d} MiB)", "dim")
        if rep["gain_mib"] < kt_ram.SMALL_GAIN_MIB:
            self._say("Windows already gives unused memory back by itself (the standby list), so the gain is small", "dim")
        self._ram = kt_ram.snapshot()["avail"]
        self._ram_judge()
        if (not deep and self.pool_loader is not None and self.experts_mib and self.pool_mib
                and self.pool_mib < self.experts_mib and rep["gain_mib"] >= 1024):
            old_p = self.pool_mib / G
            est_p = min(self.experts_mib, self.pool_mib + rep["gain_mib"]) / G
            est_s = max(3, int(round(getattr(self, "load_s", 0) or (self.pool_mib / 2048.0))))
            prompt = f"Restart the model to grow the expert pool {old_p:.1f} {arr} ~{est_p:.1f} GiB? (~{est_s} s, chat kept) [y/N]"
            if self._confirm_restart(prompt):
                self._reload_for_pool()
        self._draw()

    def _confirm_restart(self, prompt):
        """Ask [y/N] in either pinned raw mode or simple line mode."""
        self._say(prompt, "warn")
        if self.scr.mode == "pinned" and self.inp is not None:
            self.scr.flush()
            while True:
                for ev in self.inp.events(0.05):
                    name = getattr(ev, "name", "")
                    ch = getattr(ev, "ch", "")
                    if name == "char":
                        c = str(ch).lower()
                        if c == "y":
                            return True
                        if c == "n":
                            return False
                    elif name in ("enter", "esc") or (name == "ctrl" and str(ch).lower() == "c"):
                        return False
        try:
            return input(prompt + " ").strip().lower() in ("y", "yes")
        except (EOFError, KeyboardInterrupt):
            return False

    def _reload_for_pool(self):
        r = self._run_server_restart(self.pool_loader, "Restarting (growing expert pool)")
        if r and r.get("pool_mib"):
            self.pool_mib = r["pool_mib"]
            if r.get("experts_mib"):
                self.experts_mib = r["experts_mib"]
            self.ctx_used, self.prefill_tps = 0, None
            self._refresh_banner()
            self._say(f"the model is back: expert pool {self.pool_mib / 1024:.1f} GiB", "dim")
        else:
            self._say("the restart did not work: the model is back as it was", "warn")

    def _speed_line(self, t, secs, stopped):
        sep = " · " if kt_ui.state["glyphs"] != "ascii" else ", "
        parts = []
        if t and t.get("predicted_n"):
            parts += [f"{t['predicted_per_second']:.1f} t/s", f"{t['predicted_n']} tokens"]
        parts.append(f"{secs:.1f} s")
        # one simple line for every answer: generation speed, tokens, time (the "read N tokens" part was removed on purpose: it only confused)
        if stopped:
            parts.append("stopped")
        return sep.join(parts)

    def _clip(self, body, what, closed=True):
        """put `body` on the clipboard and say so"""
        if not body.strip():
            self._say("nothing to copy yet", "dim")
            return
        try:
            set_clipboard(body)
            self._say(f"copied {what} to the clipboard", "dim")
        except OSError as e:
            self._say(f"could not use the clipboard ({e}); /copy FILE saves it instead", "warn")
        if not closed:
            self._say("the answer was cut off, so this code is incomplete", "warn")

    def _save_code(self, body, what, closed, file):
        """write `body` to a file (as the model wrote it, UTF-8, LF) and say so"""
        if not body.strip():
            self._say("nothing to copy yet", "dim")
            return
        from pathlib import Path
        path = Path(file.strip().strip('"')).expanduser()
        try:
            path.write_text(body if body.endswith("\n") else body + "\n", encoding="utf-8", newline="\n")
        except OSError as e:
            self._say(f"could not write {path}: {e}", "warn")
            return
        self._say(f"saved {what} to {path.resolve()}", "dim")
        if not closed:
            self._say("the answer was cut off, so this code is incomplete", "warn")

    def _copy(self, arg):
        """/copy copies the last answer (or /copy FILE saves it); /copy code [N] [FILE] copies the last (or Nth) code block."""
        arg = arg.strip()
        if not arg:
            self._clip(self.last_text, "the answer")
            return
        head, _, rest = arg.partition(" ")
        hl = head.lower()
        if hl == "code":
            sub = rest.strip()
            s_head, _, s_rest = sub.partition(" ")
            sel, file = ("", sub)
            if s_head.isdigit():
                sel, file = s_head, s_rest
            file = file.strip()
            if file and not re.search(r"[./\\]", file):
                self._say("/copy code takes an optional block number or a file name with a dot (/copy code, /copy code 2, /copy code app.py)", "warn")
                return
        elif hl == "all":
            file = rest.strip()
            if file and not re.search(r"[./\\]", file):
                self._say("/copy takes 'code', a file name with a dot, or nothing for the whole answer", "warn")
                return
            if file:
                self._save_code(self.last_text, "the answer", True, file)
            else:
                self._clip(self.last_text, "the answer")
            return
        elif hl.isdigit():
            sel, file = hl, rest.strip()
            if file and not re.search(r"[./\\]", file):
                self._say("/copy takes a block number, 'code', or a file name with a dot", "warn")
                return
        else:
            if not re.search(r"[./\\]", arg):
                self._say("/copy copies the last answer; use /copy code for the last code block, or /copy FILE to save", "warn")
                return
            self._save_code(self.last_text, "the answer", True, arg)
            return
        blocks = code_blocks(self.last_text)
        if not blocks:
            self._say("no code in the last answer (/copy copies the whole answer)", "dim")
            return
        if sel and not (sel.isdigit() and 1 <= int(sel) <= len(blocks)):
            self._say(f"/copy code takes a block number 1..{len(blocks)}", "warn")
            return
        n = int(sel) if sel else len(blocks)
        lang, body, closed = blocks[n - 1]
        which = f"code block {n} of {len(blocks)}" if len(blocks) > 1 else "the code block"
        what = f"{which} ({len(body.splitlines())} lines of {lang or 'code'})"
        if file:
            self._save_code(body, what, closed, file)
        else:
            self._clip(body, what, closed)

    def _code(self, arg):
        """/code (the old name, no longer listed): the longest code block of the last answer on the clipboard, /code FILE saves it to a file"""
        blocks = code_blocks(self.last_text)
        if not blocks:
            self._say("no code in the last answer", "dim")
            return
        lang, body, closed = max(blocks, key=lambda b: len(b[1]))
        what = f"{len(body.splitlines())} lines of {lang or 'code'}"
        if not arg:
            self._clip(body, what, closed)
            return
        self._save_code(body, what, closed, arg)

    def _after(self, timings, secs, stopped):
        """under an answer: its real speed, and the reason when it did not end by itself"""
        scr = self.scr
        scr.set_margin(2)
        if scr.col > 0 or scr.blank_lines == 0:  # (an answer that was only thinking already stands over an empty row: one is enough)
            scr.newline()
        scr.line(self._speed_line(timings, secs, stopped), "dim")
        if self.trace_path and self.trace and self.trace.rows:  # --trace-tokens: when the engine really delivered the pieces
            self.n_answers += 1
            scr.line(kt_smooth.describe(self.trace.report()), "dim")
            try:
                self.trace.save(self.trace_path, n=self.n_answers, smooth=self.smooth, tokens=(timings or {}).get("predicted_n"), engine_tps=(timings or {}).get("predicted_per_second"))
            except OSError as e:
                scr.line(f"could not write {self.trace_path}: {e}", "warn")
        if self.sources:
            scr.line("sources", "dim")
            for i, r in enumerate(self.sources, 1):
                scr.line(f"[{i}] {kt_search.clean(r.get('title'))[:90]} · {r.get('url', '')}", "dim")
        blocks = code_blocks(self.last_text)
        if len(blocks) == 1:
            lang, body, _ = blocks[0]
            self._hint(f"/copy code copies the {len(body.splitlines())} lines of {lang or 'code'} to the clipboard, /copy code FILE saves them")
        elif blocks:
            lang, body, _ = blocks[-1]
            self._hint(f"/copy code copies the last code block ({len(body.splitlines())} lines of {lang or 'code'}), /copy code 1 .. /copy code {len(blocks)} another one, /copy code FILE saves it")
        more = " · /kv gives more context" if self.kv_loader is not None and self.kv_options() else ""
        if self.n_ctx and self.ctx_used > 0.95 * self.n_ctx and self.finish != "length":
            self._hint(f"the context is {self.ctx_used * 100 // self.n_ctx}% full: /compact replaces the conversation by a short summary, /clear starts anew{more}")
        if self.finish == "length":
            n = self._n_ctx()
            self._hint(f"the answer is cut off: the context ({n or 'its'} tokens) is full. /compact makes room, /clear starts anew{more}"
                       + ("" if more else "; a bigger context: kinetrex chat --ctx auto (Qwen3.8: --long gives about 23000)"))
        scr.flush()

    # ------------------------------------------------------------------ commands and the loop
    def _command(self, line):
        self._warm_cancel()
        cmd, _, arg = line[1:].partition(" ")
        arg = arg.strip()
        try:
            if cmd in ("exit", "quit", "q"):
                return False
            if cmd == "help":
                if self.scr.mode == "pinned" and self.bar is not None:  # under the input, until Esc: not printed into the conversation
                    self.bar.panel = list(HELP)
                    self._draw()
                else:
                    for name, args, desc in visible_commands():
                        self.scr.set_margin(2)
                        self.scr.put(("/" + name + (" " + args if args else "")).ljust(24), "accent")
                        self.scr.put(desc, "dim")
                        self.scr.newline()
                    for k, v in HELP:
                        self.scr.set_margin(2)
                        self.scr.put(k.ljust(24), "accent")
                        self.scr.put(v, "dim")
                        self.scr.newline()
                    self.scr.flush()
            elif cmd == "retry":
                self.retry()
            elif cmd == "undo":
                self.undo()
            elif cmd == "rewind":
                self.rewind(arg)
            elif cmd == "compact":
                self.compact()
            elif cmd == "resume":
                self.resume(arg)
            elif cmd == "export":
                self.export(arg)
            elif cmd == "clear":
                self.clear()
            elif cmd == "fork":
                self.fork()
            elif cmd == "reload":
                return self.reload(arg)
            elif cmd == "save":
                n = self.save(arg or self.name or "")
                self.name = arg or self.name
                self._say(f"saved '{self.name}': {n} tokens", "dim")
            elif cmd == "load":
                n, secs = self.load(arg)
                self.name = arg
                self.ctx_used = n
                self._say(f"loaded '{arg}': {len(self.messages)} messages, {n} tokens back in {secs:.1f} s", "dim")
            elif cmd == "kv":
                self.kv_command(arg)
            elif cmd == "model":
                self.model_command(arg)
            elif cmd == "ram":
                if not arg:
                    self.ram_panel()
                elif arg.split()[0] in ("clean", "deep"):
                    self.ram_clean(arg)
                else:
                    self._say("Alt+R, /ram clean or /ram deep", "warn")
            elif cmd == "copy":
                self._copy(arg)
            elif cmd == "code":  # the old name of /copy FILE, no longer listed
                self._code(arg)
            elif cmd == "sessions":
                self.sessions_command(arg)
            elif cmd in MOVED:  # taken out as commands: the switch does it
                self._say(MOVED[cmd], "dim")
            else:
                self._say("unknown command: type / to see them", "dim")
        except (ValueError, FileNotFoundError) as e:
            self._say(str(e), "warn")
        except Exception as e:
            self._say(f"{cmd} failed: {e}", "bad")
        return True

    def _generate(self, line, echo=True, content=None, record=True, msg=None):
        """one question: echo it, let the model answer, show the speed under the answer. The pinned layout runs the answer in a thread and keeps the bar alive.
        The images that wait (Alt+V, @file.png) go with it as image parts of the message. msg: the message of the question when it is asked again (/retry)"""
        self._warm_cancel()
        row = None
        if content is None:
            text, refs = kt_image.find_refs(line)
            for path in refs:
                if not self.attach(path):
                    self.images = []
                    return
            images, self.images = self.images, []
            content = kt_image.message(text, images)
            if echo:
                self._echo(text + "".join(f"  [image {im['name']}]" for im in images))
                row = self.scr.row_mark()  # (fullscreen) where the answer starts: /retry takes the rows from here back
        msg = msg or {"role": "user", "content": content}
        turn_mode = self._turn_mode()
        self._turn_snapshot = self.think
        self.messages.append(msg)
        if row is not None:
            self._marks.append({"msg": msg, "row": row})
        self._turn_save_wait()  # (a snapshot that is being written is the server's before this question, not after it)
        self._low_ram_note()
        t0 = time.time()
        box = {}

        def work():
            try:
                box["r"] = self._answer()
            except Exception as e:  # noqa: BLE001  (one line under the question, the chat goes on)
                box["err"] = e
        try:
            if self.scr.mode == "pinned":
                th = threading.Thread(target=work, daemon=True)
                self.bar.busy = True
                self._draw()
                th.start()
                while th.is_alive():
                    for act in self.bar.apply(self.inp.events(0.03)):
                        if act[0] in ("interrupt", "stop"):  # Ctrl+C or Esc stops the answer
                            self._abort()
                        elif act[0] == "key":
                            self._key(act[1], busy=True)
                        elif act[0] in ("scroll", "mouse"):  # back through the conversation, or select text of it, while the answer is written
                            self._view_act(act)
                    self._housekeeping()
                th.join()
                self.bar.busy = False
                self._draw()
            else:
                work()
        finally:
            self._turn_snapshot = None
        text, timings, stopped = box.get("r", (None, None, True))
        self.last_stopped = stopped
        extra, self.extra = self.extra, []
        if "err" in box:
            e = box["err"]
            self._say(kt_ui.paint(f"the answer failed: {type(e).__name__}: {e}", "bad"))
        if text is None:  # the server refused or the answer failed: forget the question
            self.messages.pop()
            return
        if stopped and not text.strip() and not self.last_reasoning.strip():
            self.messages.pop()
            if self._stall_low_ram:
                self._say("stopped: the model had written nothing and the RAM is critically low. /ram clean frees RAM, then ask again (the question was not kept)", "warn")
            else:
                self._say("stopped before the model wrote anything: the question was not kept, ask it again", "dim")
            return
        if not stopped and not text.strip():
            self._say("the model finished thinking without writing an answer — try a higher Alt+T level or /retry", "warn")
            self.messages.pop()
            return
        answer = {"role": "assistant", "content": text}
        if self.last_reasoning.strip():  # kept: the next question then matches what the server has in its cache (the template renders it again)
            answer["reasoning_content"] = self.last_reasoning
        if record:
            self.messages += extra + [answer]
            if self._effort_lock is None:
                self._effort_lock = self._baseline_effort_lock(turn_mode)
        else:
            self.messages.pop()
        if timings and timings.get("prompt_n", 0) >= 32 and timings.get("prompt_per_second"):
            self.prefill_tps = timings["prompt_per_second"]
        self._after(timings, (self.t_end or time.time()) - t0, stopped)  # the engine's time: the end of the smoothing is not part of it
        if record:
            self.autosave()
            if not stopped:
                self._turn_save_start()
        notes, self._after_notes = self._after_notes, []
        for note in notes:
            if note[0] == "__ram__":
                self.ram_panel()
            elif note[0] == "__paste__":
                self.paste()
            else:
                self._note(*note)
        self._normalize_think()
        if self.scr.mode == "pinned":
            self._draw()

    def _tail_server_fatal(self, max_lines=3):
        """last fatal / error lines from the active llama-server log when the connection drops unexpectedly"""
        if not self.server_log:
            return []
        try:
            with open(self.server_log, encoding="utf-8", errors="replace") as f:
                lines = [ln.strip() for ln in f.read().splitlines()[-30:] if ln.strip()]
        except OSError:
            return []
        hits = [ln for ln in lines if any(k in ln.lower() for k in ("error", "cuda", "fail", "abort", "0x800705ad", "out of memory", "vram", "exception"))]
        return (hits or lines)[-max_lines:]

    def _restore_session(self):
        if not self.name:
            return
        try:
            n, secs = self.load(self.name)
            self._say(f"conversation '{self.name}' restored: {len(self.messages)} messages, {n} tokens back in {secs:.1f} s", "dim")
            for m in self.messages[-2:]:
                who = self._arrow() if m["role"] == "user" else "●"
                txt = self._text_of(m).strip()
                self._say(f"{who} {txt[:90]}{'…' if len(txt) > 90 else ''}", "dim")
        except FileNotFoundError:
            self._say(f"conversation '{self.name}' is new, it is saved when you leave", "dim")
        except Exception as e:
            self._say(f"could not restore '{self.name}': {e}", "warn")

    def run(self, wait=None, notes=None):
        """the chat until /exit or Ctrl+C at the prompt. wait: a function that returns True once the server is up (False: it failed); while it runs the model
        loads, and in the pinned layout the bar already stands at the bottom and says so. Returns False when the server did not come up.
        /reload ends one run and starts the next in the reloaded code (a new Chat with this one's state); when the reload fails the old one goes on"""
        chat, resumed = self, False
        while True:
            res = chat._run_once(wait, notes, resumed)
            if res != "reload":
                return res
            wait = notes = None
            try:
                chat = chat._reloaded()
            except Exception as e:  # noqa: BLE001  (a module that does not run, or the new chat that cannot be made: the old code goes on, as it was)
                chat._reload_requested = False
                chat._reload_note = (f"reload failed, the code that was running goes on: {e}", "warn")
            resumed = True

    def _run_once(self, wait, notes, resumed):
        """one run of the chat (see run); resumed: it starts after a /reload, so the conversation is drawn again instead of the 'ready' of a start"""
        scr = self.scr
        pinned = scr.mode == "pinned" or (resumed and scr.fullscreen)  # (a screen that was given back says "simple" until start_pinned)
        with contextlib.ExitStack() as stack:
            if pinned:
                self.inp = stack.enter_context(self._inp_factory() if self._inp_factory else __import__("kt_console").ConsoleInput(mouse=self.mouse and scr.fullscreen))
                self.bar = kt_screen.PromptBar()
                self.bar.commands = visible_commands()
                if self._history_keep:
                    self.bar.history = list(self._history_keep)
                scr.start_pinned()
                stack.callback(scr.stop_pinned)  # the terminal is given back whatever happens: /exit, Ctrl+C, an error
                self._ram = avail_ram_mib() if self.ram_on else None
                self._t_ram = time.perf_counter()
                self._draw()
                if scr.fullscreen:  # the alternate screen starts empty: the banner is drawn here, walking
                    self._start_screen(animate=kt_ui.state["anim"] == "on" and not resumed)
            if wait is not None and not self._wait_ready(wait):
                return False
            n = self._n_ctx()
            self.n_ctx = self.n_ctx or n
            self._draw()
            if resumed:
                self._replay()
                if self._reload_note:
                    self._note(*self._reload_note)
            else:
                self._say("ready. type a question, or / for the commands", "dim")
                for note in notes or []:  # what the start had to change (a cache type without a kernel in this build)
                    self._say(note, "warn")
                if self.ram_note:
                    self._say(self.ram_note, "warn")
                self._restore_session()
            if not resumed:
                self._warm_start()
            try:
                self._loop(pinned)
            finally:
                self._warm_cancel()
                if not self._reload_requested:
                    self._turn_slots_clear()
                if self.name and self.messages and not self._reload_requested:
                    try:
                        n = self.save(self.name)
                        self._bye(f"conversation '{self.name}' saved: {n} tokens", "dim")
                    except Exception as e:
                        self._bye(f"could not save '{self.name}': {e}", "warn")
        if self._reload_requested:
            return "reload"
        for text, style in self.farewell:  # the screen is given back: these lines stand under the shell's command line
            self._say(text, style)
        self.farewell = []
        return True

    def reload(self, arg=""):
        """/reload: the code of the chat is read again and the chat goes on in it, with the conversation, the switches and the model as they are (the model is not restarted). A
        file that does not compile is reported and nothing changes. False when the loop is to end for the reload (run does the rest)"""
        if kt_ui.is_compiled():
            self._say("/reload is unavailable in packaged builds", "dim")
            return True
        if not self.scr.fullscreen or self._ctor.get("screen") is not None:
            self._say("/reload works in the fullscreen chat that kinetrex starts (the other screens cannot draw the conversation again): restart this one", "dim")
            return True
        bad = kt_reload.check()
        if bad:
            self._say(f"reload: {bad}. Nothing was changed", "warn")
            return True
        names = kt_reload.changed()
        restart = kt_reload.restart_files()
        tail = f" ({', '.join(restart)} changed too: it is read once at the start, only a restart brings it in)" if restart else ""
        if not names and arg.strip() != "force":
            self._say("reload: no file of the chat changed since it was loaded (/reload force reads it again anyway)" + tail, "dim")
            return True
        self._reload_names = names or kt_reload.loaded()
        self._reload_note = None
        self._reload_requested = True
        self._reload_tail = tail
        return False

    def _reloaded(self):
        """the chat of the reloaded code, with the state of this one: the conversation, the switches, the context, the history of the input"""
        names, undo = kt_reload.reload_modules()
        try:
            cls = sys.modules[type(self).__module__].Chat
            new = cls(**self._ctor)
            for k in cls.RELOAD_KEEP:
                if k in self.__dict__:
                    setattr(new, k, self.__dict__[k])
            new._history_keep = list(self.bar.history) if self.bar is not None else []
            new._reload_note = ("reloaded: the model kept running, the conversation is as it was" + self._reload_tail, "dim")
        except Exception:
            undo()
            raise
        return new

    def _replay(self):
        """the conversation drawn again on a fresh screen (after /reload), by the new code: the questions, and the answers in markdown. The speed lines and the folded thinking were not kept"""
        scr = self.scr
        for m in self.messages:
            text = self._text_of(m)
            if m.get("role") == "user":
                self._echo(text)
                row = scr.row_mark()
                if row is not None:
                    self._marks.append({"msg": m, "row": row})
            elif m.get("role") == "assistant" and text.strip():
                scr.set_margin(2)
                scr.blank()
                fmt = kt_md.MarkdownStream(scr, line_numbers=self.line_numbers)
                fmt.feed(text)
                fmt.finish()
                if scr.col > 0 or scr.blank_lines == 0:
                    scr.newline()
        scr.flush()

    def _bye(self, text, style=None):
        """a line for the end of the chat. The alternate screen of the fullscreen chat goes with what is on it, so the line waits until the screen is given back"""
        if self.scr.fullscreen:
            self.farewell.append((text, style))
        else:
            self._say(text, style)

    def _loop(self, pinned):
        while True:
            if pinned:
                evs = self.inp.events(0.03)
                self._housekeeping()
                if not evs:
                    continue
                acts = self.bar.apply(evs)
                if any(a[0] in ("send", "choose", "delete") for a in acts):
                    self._warm_cancel()
                self._draw()
                line = None
                for act in acts:
                    if act[0] == "interrupt":
                        if self._quits():
                            return
                        self._draw()
                    if act[0] == "key":
                        self._key(act[1])
                    if act[0] in ("scroll", "mouse"):
                        self._view_act(act)
                    if act[0] in ("choose", "delete", "send"):  # what is printed now is printed at the bottom: the view that is scrolled back comes down first
                        self.scr.snap()
                    if act[0] == "choose" and act[1] == "resume":  # picked in the list that /resume opened
                        self._echo(f"/resume {act[2]}")
                        self.resume(act[2])
                    if act[0] == "choose" and act[1] == "model":  # picked in the list that /model opened
                        self._echo(f"/model {act[2]}")
                        self.model_command(act[2])
                    if act[0] == "choose" and act[1] == "kv":  # picked in the list that /kv opened
                        self._echo(f"/kv {act[2]}")
                        self.kv_command(act[2])
                    if act[0] == "choose" and act[1] == "rewind":  # picked in the list that /rewind opened
                        self._echo("/rewind")
                        self.rewind(act[2])
                    if act[0] == "delete" and act[1] == "resume":  # Ctrl+D, then Enter, on a row of that list
                        self.resume_delete_pick(act[2])
                    if act[0] == "send":
                        line = act[1].strip()
                if not line:
                    continue
            else:
                try:
                    line = self._read().strip()
                except KeyboardInterrupt:
                    if self._quits():
                        return
                    continue
                except EOFError:
                    return
                if not line:
                    continue
            self._warm_cancel()
            if line.startswith("/"):
                self._echo(line)
                if not self._command(line):
                    return
                continue
            self._generate(line)
