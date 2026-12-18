"""/reload: the code of the chat is read again while the model keeps running, so a change of a file is seen without a restart (the model needs ~30 s to load again, the chat does not).
The modules of the chat are compiled first (a typo is reported and nothing changes), then run again in their own namespaces, dependencies first; what they hold as the state of the
running program (kt_ui.state, the banner) is put back; when a module fails every one that was touched is put back as it was.
This module itself, kinetrex.py (the plan, the server), kt_config.py and kt_job.py are read once at the start: a change there needs a restart."""
import os
import sys
import time

ORDER = ("kt_ui", "kt_screen", "kt_vt", "kt_code", "kt_md", "kt_smooth", "kt_search", "kt_image", "kt_console", "kt_ram", "kt_chat")  # dependencies first
KEEP = {"kt_ui": ("state", "start_banner", "_saved_console")}  # module data that is the state of the running program, not code
RESTART = ("kinetrex.py", "kt_config.py", "kt_job.py", "kt_reload.py")
T0 = time.time()   # the code that runs was read at about this time ...
LOADED = {}        # ... or, for a module that was run again, at this one: name -> time


class ReloadError(Exception):
    """a module does not compile or fails when it runs: the message says which and what"""


def _path(name):
    mod = sys.modules.get(name)
    f = getattr(mod, "__file__", None) if mod is not None else None
    return f if f and f.endswith(".py") and os.path.exists(f) else None


def loaded():
    """the modules that are loaded and can be run again, in the order they are run"""
    return [n for n in ORDER if _path(n)]


def changed():
    """the modules whose file is newer than the code that runs"""
    return [n for n in loaded() if os.path.getmtime(_path(n)) > LOADED.get(n, T0)]


def restart_files():
    """the files that are read once at the start and have changed since: only a restart brings them in"""
    here = os.path.dirname(_path("kt_chat") or _path("kt_ui") or "")
    return [f for f in RESTART if os.path.exists(os.path.join(here, f)) and os.path.getmtime(os.path.join(here, f)) > T0]


def _compile(name):
    p = _path(name)
    try:
        with open(p, encoding="utf-8") as f:
            return compile(f.read(), p, "exec")
    except SyntaxError as e:
        raise ReloadError(f"{os.path.basename(p)} line {e.lineno}: {e.msg}") from e
    except (OSError, ValueError) as e:  # (ValueError: a byte the file's encoding does not have)
        raise ReloadError(f"{os.path.basename(p)}: {e}") from e


def check():
    """None when every module compiles, else the first error ('kt_chat.py line 12: invalid syntax'): nothing is run"""
    try:
        for n in loaded():
            _compile(n)
    except ReloadError as e:
        return str(e)
    return None


def reload_modules():
    """run the code of the modules again: (the names that were run, undo). ReloadError when one does not compile or fails when it runs; then every module is as it was.
    undo() puts all of them back as they were (the caller uses it when what comes after the reload fails)"""
    t = time.time()
    plan = [(n, sys.modules[n], _compile(n)) for n in loaded()]
    saved = {n: dict(m.__dict__) for n, m, _ in plan}
    times = dict(LOADED)
    touched = []

    def undo():
        for n, m, _ in plan:
            if n in touched:
                m.__dict__.clear()
                m.__dict__.update(saved[n])
        LOADED.clear()
        LOADED.update(times)
    try:
        for n, m, code in plan:
            touched.append(n)  # (a module that stops half way is put back too)
            exec(code, m.__dict__)
            for k in KEEP.get(n, ()):
                if k in saved[n]:
                    m.__dict__[k] = saved[n][k]
    except Exception as e:
        undo()
        raise ReloadError(f"{n}.py: {type(e).__name__}: {e}") from e
    except BaseException:  # (Ctrl+C, SystemExit)
        undo()
        raise
    for n, _, _ in plan:
        LOADED[n] = t
    return [n for n, _, _ in plan], undo
