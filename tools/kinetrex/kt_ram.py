"""kt_ram - what the Empty menu of Sysinternals RAMMap does, for the expert pool (Windows, stdlib only).

Windows keeps pages in lists: in use (working sets of programs), modified (waiting to be written), standby (cached, reusable at once) and free/zeroed.
The standby list already counts as available memory (the planner sizes the pool from it), so purging it frees nothing the model can use. What really
gives the pool room is shrinking the working sets of the programs you leave open: their pages move to standby/modified and the memory becomes available.

  trim     empty the working set of big programs (browsers, editors...); they fault their pages back in when used, a short stutter, nothing is lost
  flush    write the modified list to disk so those pages become standby (needs administrator)
  standby  purge the standby list (needs administrator; only for the benchmark purist: it also throws away the file cache of the model files)
"""

import ctypes
import os
import subprocess
import sys
import time
from ctypes import wintypes

MiB = 1 << 20
PAGE = 4096
PROTECTED = {"system", "registry", "memcompression", "secure system", "smss.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe",
             "dwm.exe", "explorer.exe", "fontdrvhost.exe", "svchost.exe", "windowsterminal.exe", "pwsh.exe", "powershell.exe", "cmd.exe", "conhost.exe",
             "python.exe", "pythonw.exe", "py.exe", "kinetrex.exe", "kt-pack.exe", "kt-probe.exe",
             "nvidia-smi.exe", "llama-server.exe", "llama-cli.exe", "llama-completion.exe", "llama-bench.exe", "llama-perplexity.exe", "nsys.exe"}
MEMORY_EMPTY_WORKING_SETS, MEMORY_FLUSH_MODIFIED, MEMORY_PURGE_STANDBY, MEMORY_PURGE_LOW_STANDBY = 2, 3, 4, 5
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if os.name == "nt" else 0


def _is_compiled():
    return bool(
        getattr(sys, "frozen", False)
        or "__compiled__" in globals()
        or not __file__.lower().endswith(".py")
        or os.path.basename(sys.executable).lower() == "kinetrex.exe"
    )


def available():
    return os.name == "nt"


if os.name == "nt":
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _psapi = ctypes.WinDLL("psapi", use_last_error=True)
    _nt = ctypes.WinDLL("ntdll")
    _adv = ctypes.WinDLL("advapi32", use_last_error=True)
    _sh = ctypes.WinDLL("shell32")
    HANDLE = ctypes.c_void_p

    class PMC(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD), ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]

    class MEMSTATUS(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD), ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong), ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong), ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class TOKEN_PRIVILEGES(ctypes.Structure):
        _fields_ = [("Count", wintypes.DWORD), ("Luid", LUID), ("Attributes", wintypes.DWORD)]

    _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _k32.OpenProcess.restype = HANDLE
    _k32.CloseHandle.argtypes = [HANDLE]
    _k32.GetCurrentProcess.restype = HANDLE
    _k32.QueryFullProcessImageNameW.argtypes = [HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
    _psapi.EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    _psapi.GetProcessMemoryInfo.argtypes = [HANDLE, ctypes.POINTER(PMC), wintypes.DWORD]
    _psapi.EmptyWorkingSet.argtypes = [HANDLE]
    _nt.NtQuerySystemInformation.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
    _nt.NtQuerySystemInformation.restype = ctypes.c_long
    _nt.NtSetSystemInformation.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_ulong]
    _nt.NtSetSystemInformation.restype = ctypes.c_long
    _adv.OpenProcessToken.argtypes = [HANDLE, wintypes.DWORD, ctypes.POINTER(HANDLE)]
    _adv.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.POINTER(LUID)]
    _adv.AdjustTokenPrivileges.argtypes = [HANDLE, wintypes.BOOL, ctypes.POINTER(TOKEN_PRIVILEGES), wintypes.DWORD, ctypes.c_void_p, ctypes.c_void_p]


def is_admin():
    try:
        return bool(_sh.IsUserAnAdmin())
    except Exception:
        return False


def enable_privilege(name):
    token = HANDLE()
    if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), 0x20 | 0x08, ctypes.byref(token)):  # TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY
        return False
    try:
        luid = LUID()
        if not _adv.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
            return False
        tp = TOKEN_PRIVILEGES(1, luid, 2)  # SE_PRIVILEGE_ENABLED
        _adv.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
        return ctypes.get_last_error() == 0  # ERROR_NOT_ALL_ASSIGNED (1300) when the account does not hold it
    finally:
        _k32.CloseHandle(token)


# ----------------------------------------------------------------------------------------------- what is where

def snapshot():
    """MiB per Windows memory list: in_use, modified, standby (by priority too), free (zeroed + free), plus total and available"""
    m = MEMSTATUS()
    m.dwLength = ctypes.sizeof(m)
    _k32.GlobalMemoryStatusEx(ctypes.byref(m))
    total, avail = m.ullTotalPhys // MiB, m.ullAvailPhys // MiB
    buf = (ctypes.c_size_t * 22)()
    rl = ctypes.c_ulong()
    s = dict(total=total, avail=avail)
    if _nt.NtQuerySystemInformation(80, buf, ctypes.sizeof(buf), ctypes.byref(rl)) == 0:
        v = list(buf)
        mib = lambda n: n * PAGE // MiB
        standby = [mib(x) for x in v[5:13]]
        s.update(free=mib(v[0] + v[1]), modified=mib(v[2] + v[3]), standby=sum(standby), standby_by_priority=standby)
        s["in_use"] = max(0, total - s["free"] - s["modified"] - s["standby"])
    else:  # no breakdown: the available figure alone
        s.update(free=avail, modified=0, standby=0, standby_by_priority=[0] * 8, in_use=total - avail)
    return s


def _open(pid, access):
    h = _k32.OpenProcess(access, False, pid)
    return h or None


def processes(min_mib=64):
    """programs by working set, grouped by image name: [(name, count, working_set_mib, pids, protected)] biggest first"""
    cap = 4096
    while True:
        ids = (wintypes.DWORD * cap)()
        cb = wintypes.DWORD()
        if not _psapi.EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(cb)):
            return []
        if cb.value < ctypes.sizeof(ids) or cap >= 65536:
            break
        cap *= 2
    groups = {}
    for pid in ids[:cb.value // 4]:
        if pid == 0:
            continue
        h = _open(pid, 0x1000)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            pmc = PMC()
            pmc.cb = ctypes.sizeof(pmc)
            if not _psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                continue
            buf = ctypes.create_unicode_buffer(1024)
            n = wintypes.DWORD(1024)
            name = os.path.basename(buf.value) if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)) else f"pid{pid}"
            g = groups.setdefault(name.lower(), [name, 0, 0, []])
            g[1] += 1
            g[2] += pmc.WorkingSetSize // MiB
            g[3].append((pid, pmc.WorkingSetSize // MiB))
        finally:
            _k32.CloseHandle(h)
    rows = [(g[0], g[1], g[2], g[3], g[0].lower() in PROTECTED) for g in groups.values() if g[2] >= min_mib]
    rows.sort(key=lambda r: -r[2])
    return rows


# ----------------------------------------------------------------------------------------------- actions

def trim_processes(min_mib=64, protect=()):
    """EmptyWorkingSet on every unprotected program with a working set of at least min_mib. Returns [(name, freed_mib, ok_count, count)]"""
    skip = {p.lower() for p in protect}
    me = os.getpid()
    done = []
    for name, count, ws, pids, prot in processes(min_mib=0):
        if prot or name.lower() in skip or ws < min_mib:
            continue
        freed = 0
        ok = 0
        for pid, size in pids:
            if pid == me or size < 8:
                continue
            h = _open(pid, 0x0400 | 0x0100)  # PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA
            if not h:
                continue
            try:
                if _psapi.EmptyWorkingSet(h):
                    ok += 1
                    freed += size
            finally:
                _k32.CloseHandle(h)
        if ok:
            done.append((name, freed, ok, count))
    return done


def system_command(cmd):
    """NtSetSystemInformation(SystemMemoryListInformation, command): True on success, otherwise the NTSTATUS (0xC0000061 = privilege not held)"""
    enable_privilege("SeProfileSingleProcessPrivilege")
    c = ctypes.c_int(cmd)
    st = _nt.NtSetSystemInformation(80, ctypes.byref(c), ctypes.sizeof(c))
    return True if st == 0 else (st & 0xFFFFFFFF)


def llama_running():
    r = subprocess.run(["tasklist", "/FO", "CSV", "/NH"], capture_output=True, text=True, creationflags=NO_WINDOW)
    return any(n in r.stdout.lower() for n in ("llama-server.exe", "llama-cli.exe", "llama-completion.exe", "llama-bench.exe"))


def clean(standby=False, min_mib=64, protect=(), trim=True, flush=True):
    """trim the programs, flush the modified list (admin), optionally purge the standby list (admin). Returns a report with the numbers before and after."""
    rep = dict(before=snapshot(), steps=[], admin=is_admin())
    if trim:
        t0 = time.time()
        done = trim_processes(min_mib, protect)
        rep["steps"].append(("trim", True, f"{len(done)} programs, {sum(d[1] for d in done)} MiB of working sets given back", done, time.time() - t0))
    if flush:
        r = system_command(MEMORY_FLUSH_MODIFIED)
        rep["steps"].append(("flush", r is True, "modified list written out" if r is True else f"needs administrator (status 0x{r:08X})", [], 0.0))
    if standby:
        r = system_command(MEMORY_PURGE_STANDBY)
        rep["steps"].append(("standby", r is True, "standby list purged" if r is True else f"needs administrator (status 0x{r:08X})", [], 0.0))
    time.sleep(0.6)
    rep["after"] = snapshot()
    return rep


def elevate(argv):
    """run this program again in an administrator window (UAC prompt); the window stays open until a key is pressed"""
    if _is_compiled():
        argv = [a for a in argv if a != "-I" and not a.lower().endswith("kinetrex.py")]
    params = " ".join(f'"{a}"' for a in argv)
    cmdline = f'/c ""{sys.executable}" {params} & pause"'
    _sh.ShellExecuteW.argtypes = [HANDLE, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
    _sh.ShellExecuteW.restype = HANDLE
    return (_sh.ShellExecuteW(None, "runas", "cmd.exe", cmdline, None, 1) or 0) > 32


# ----------------------------------------------------------------------------------------------- the safe clean of v0.2 (/ram clean in the chat, kinetrex ram --clean)

SMALL_GAIN_MIB = 200   # less than this: say that Windows reclaims memory by itself (the standby list), the gain is small
NEVER = {"system", "registry", "memcompression", "secure system", "smss.exe", "csrss.exe", "wininit.exe", "services.exe", "lsass.exe", "winlogon.exe", "dwm.exe",
         "fontdrvhost.exe", "sihost.exe", "ctfmon.exe", "audiodg.exe", "searchindexer.exe", "msmpeng.exe", "kinetrex.exe", "kt-pack.exe", "kt-probe.exe",
         "llama-server.exe", "llama-cli.exe", "llama-completion.exe", "llama-bench.exe", "llama-perplexity.exe"} | (PROTECTED - {"python.exe", "pythonw.exe", "py.exe", "explorer.exe"})
# (kinetrex's own python and its parents are kept by pid: keep_pids; other python programs are the user's and may be trimmed)


def plan_clean(procs, keep_pids=(), allow=(), my_user=None, min_mib=64):
    """which programs a safe clean trims, and why the others are left alone: a pure function (the dry run and the tests use it as it is).
    procs: [{"pid", "name", "ws_mib", "user"}]; keep_pids: never touched (this process and its parents, the model server and its children, the foreground app);
    allow: names never trimmed (config ram.allow); my_user: only programs of this user are trimmed (system and other users' processes are not).
    Returns (trim, skipped): trim = [proc], skipped = [(proc, reason)]"""
    keep = set(keep_pids)
    allow = {a.lower() for a in allow}
    trim, skipped = [], []
    for p in procs:
        name = (p.get("name") or "").lower()
        reason = None
        if p["pid"] in keep:
            reason = "kinetrex, the model server or the app in front"
        elif name in NEVER:
            reason = "system or model process"
        elif name in allow:
            reason = "on the allow list (config ram.allow)"
        elif my_user is not None and p.get("user") != my_user:
            reason = "not your program (system or another user)"
        elif p.get("ws_mib", 0) < min_mib:
            reason = "small"
        if reason:
            skipped.append((p, reason))
        else:
            trim.append(p)
    return trim, skipped


def _foreground_pid():
    try:
        u = ctypes.windll.user32
        u.GetForegroundWindow.restype = ctypes.c_void_p
        pid = wintypes.DWORD()
        u.GetWindowThreadProcessId(ctypes.c_void_p(u.GetForegroundWindow()), ctypes.byref(pid))
        return pid.value or None
    except Exception:
        return None


def keep_pids(server_pids=()):
    """the processes a clean never touches: this one and its parents (the shell, the terminal), the model servers and all their children, the foreground app"""
    import psutil
    keep = set()
    try:
        p = psutil.Process()
        while p is not None:
            keep.add(p.pid)
            p = p.parent()
    except Exception:
        pass
    servers = set(server_pids)
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower().startswith("llama-"):
            servers.add(p.pid)
    for pid in servers:
        keep.add(pid)
        try:
            keep.update(c.pid for c in psutil.Process(pid).children(recursive=True))
        except Exception:
            pass
    fg = _foreground_pid()
    if fg:
        keep.add(fg)
    return keep


def user_processes():
    """[{"pid", "name", "ws_mib", "user"}] of every process that can be read (psutil)"""
    import psutil
    out = []
    for p in psutil.process_iter(["pid", "name", "username", "memory_info"]):
        mi = p.info.get("memory_info")
        out.append({"pid": p.info["pid"], "name": p.info.get("name") or "", "ws_mib": (mi.rss >> 20) if mi else 0, "user": p.info.get("username")})
    return out


def top_processes(n=5):
    """the n biggest programs by RAM (working set), grouped by name: [(name, mib)]"""
    groups = {}
    for p in user_processes():
        groups[p["name"]] = groups.get(p["name"], 0) + p["ws_mib"]
    return sorted(groups.items(), key=lambda kv: -kv[1])[:n]


def my_user():
    import psutil
    try:
        return psutil.Process().username()
    except Exception:
        return None


def _trim_pids(procs):
    trimmed = []
    for p in procs:
        h = _open(p["pid"], 0x0400 | 0x0100)  # PROCESS_QUERY_INFORMATION | PROCESS_SET_QUOTA
        if not h:
            continue
        try:
            if _psapi.EmptyWorkingSet(h):
                trimmed.append((p["name"], p["pid"], p["ws_mib"]))
        finally:
            _k32.CloseHandle(h)
    return trimmed


def safe_clean(allow=(), server_pids=(), min_mib=16, dry_run=False):
    """the safe clean: EmptyWorkingSet on the other programs of this user (their pages go to standby and come back when used; nothing is closed or killed),
    never this process and its parents, the model server and its children, the foreground app, system processes or the allow list. Returns a report:
    before / after (snapshot), gain_mib (available after - before), trimmed [(name, pid, ws_mib)], skipped [(name, reason)], small (the gain < 200 MiB)"""
    procs = user_processes()
    trim, skipped = plan_clean(procs, keep_pids(server_pids), allow, my_user(), min_mib)
    rep = {"before": snapshot(), "trimmed": [], "skipped": [(p["name"], r) for p, r in skipped if r != "small"], "dry_run": dry_run, "deep": False}
    if not dry_run:
        rep["trimmed"] = _trim_pids(trim)
        time.sleep(0.6)
    else:
        rep["trimmed"] = [(p["name"], p["pid"], p["ws_mib"]) for p in trim]
    rep["after"] = snapshot()
    rep["gain_mib"] = rep["after"]["avail"] - rep["before"]["avail"]
    rep["small"] = not dry_run and rep["gain_mib"] < SMALL_GAIN_MIB
    return rep


def deep_clean():
    """the standby list purged (administrator only). It also drops the file cache: the model files are read from the SSD again at the next load"""
    if not is_admin():
        return {"ok": False, "why": "needs an administrator terminal"}
    before = snapshot()
    r = system_command(MEMORY_PURGE_STANDBY)
    time.sleep(0.6)
    after = snapshot()
    return {"ok": r is True, "why": "" if r is True else f"status 0x{r:08X}", "before": before, "after": after, "gain_mib": after["avail"] - before["avail"], "deep": True}


# ----------------------------------------------------------------------------------------------- the full clean (/ram clean in the chat): the whole Empty menu of RAMMap

def flush_system_cache():
    """RAMMap's Empty System Working Set: the working set of the kernel's file cache is trimmed (SetSystemFileCacheSize with -1, -1; administrator).
    True, or the Windows error code"""
    enable_privilege("SeIncreaseQuotaPrivilege")
    _k32.SetSystemFileCacheSize.argtypes = [ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]
    _k32.SetSystemFileCacheSize.restype = wintypes.BOOL
    return True if _k32.SetSystemFileCacheSize(ctypes.c_size_t(-1), ctypes.c_size_t(-1), 0) else ctypes.get_last_error()


def _safe_service_trim(allow=(), min_mib=16):
    """elevated per-process trim for model-safe cleaning: trims background apps and non-core services with SeDebugPrivilege
    without touching llama-server, kinetrex/terminal, foreground app, critical OS processes, or standby file caches"""
    enable_privilege("SeDebugPrivilege")
    core = (NEVER | {"python.exe", "pythonw.exe", "py.exe", "windowsterminal.exe", "pwsh.exe", "powershell.exe", "cmd.exe", "conhost.exe"}) - {"explorer.exe", "svchost.exe"}
    allow_set = {a.lower() for a in allow}
    keep = keep_pids()
    targets = [p for p in user_processes() if p["pid"] not in keep and p["ws_mib"] >= min_mib
               and (p["name"] or "").lower() not in core and (p["name"] or "").lower() not in allow_set]
    return _trim_pids(targets)


def full_clean(deep=False, protect_model=False, allow=(), min_mib=16):
    """what RAMMap's Empty menu does, all of it in one go (needs an administrator process). When protect_model=True (while a model is loaded),
    uses SeDebugPrivilege per-process working-set trim (apps + non-core services) + modified page flush, preserving llama-server and the standby file cache."""
    rep = {"before": snapshot(), "steps": [], "deep": deep and not protect_model, "full": True, "admin": is_admin()}
    if protect_model:
        rep["protect_model"] = True
    if not rep["admin"]:
        rep.update(ok=False, why="needs an administrator process", after=rep["before"], gain_mib=0)
        return rep
    if protect_model:
        trimmed = _safe_service_trim(allow=allow, min_mib=min_mib)
        rep["trimmed"] = trimmed
        rep["steps"].append(("working sets of other apps and services", True, f"{len(trimmed)} processes ({sum(x[2] for x in trimmed)} MiB)"))
        r = system_command(MEMORY_FLUSH_MODIFIED)
        rep["steps"].append(("modified page list", r is True, "" if r is True else f"status 0x{r & 0xFFFFFFFF:08X}"))
        time.sleep(0.8)
        rep["after"] = snapshot()
        rep["gain_mib"] = rep["after"]["avail"] - rep["before"]["avail"]
        rep["ok"] = bool(trimmed) or any(ok for _, ok, _ in rep["steps"])
        return rep
    plan = [("working sets of all programs", lambda: system_command(MEMORY_EMPTY_WORKING_SETS)),
            ("system working set", flush_system_cache),
            ("modified page list", lambda: system_command(MEMORY_FLUSH_MODIFIED)),
            ("priority 0 standby list", lambda: system_command(MEMORY_PURGE_LOW_STANDBY))]
    if deep:
        plan.append(("standby list", lambda: system_command(MEMORY_PURGE_STANDBY)))
    for name, fn in plan:
        r = fn()
        rep["steps"].append((name, r is True, "" if r is True else f"status 0x{r & 0xFFFFFFFF:08X}"))
    time.sleep(0.8)
    rep["after"] = snapshot()
    rep["gain_mib"] = rep["after"]["avail"] - rep["before"]["avail"]
    rep["ok"] = any(ok for _, ok, _ in rep["steps"])
    return rep


def _self_exe_path():
    if os.name == "nt" and _is_compiled():
        try:
            buf = ctypes.create_unicode_buffer(32768)
            n = _k32.GetModuleFileNameW(None, buf, 32768)
            if n > 0 and buf.value:
                return buf.value
        except Exception:
            pass
    return os.path.abspath(sys.executable)


def elevated_clean(deep=False, timeout=120, protect_model=False):
    """full_clean in an administrator process of its own: Windows asks the user once (UAC), the window is hidden, this process waits for its report. Returns the report,
    or {"ok": False, "why": ...} when the prompt was declined, administrator rights are not available, or no answer came in time"""
    import json
    import shutil
    import tempfile
    tmpdir = tempfile.mkdtemp(prefix="kinetrex-ram-")
    path = os.path.join(tmpdir, "report.json")
    try:
        extra = (" --deep-clean" if deep else "") + (" --protect-model" if protect_model else "")
        exe_path = _self_exe_path()
        exe_dir = os.path.dirname(exe_path) or None
        if _is_compiled():
            params = f'ram --elevated-clean "{path}"' + extra
        else:
            script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "kinetrex.py")
            params = f'-X utf8 -I "{script}" ram --elevated-clean "{path}"' + extra
        _sh.ShellExecuteW.argtypes = [HANDLE, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_int]
        _sh.ShellExecuteW.restype = HANDLE
        r = _sh.ShellExecuteW(None, "runas", exe_path, params, exe_dir, 0) or 0  # 0 = hidden
        if r <= 32 and r not in (5, 1223):
            # Fallback via cmd.exe /c for environments where direct runas on the executable returns SE_ERR_FNF (2)
            cmd_line = f'/c ""{exe_path}" {params}"'
            r = _sh.ShellExecuteW(None, "runas", "cmd.exe", cmd_line, exe_dir, 0) or 0
        if r <= 32:
            return {"ok": False, "why": "the administrator prompt was declined" if r in (5, 1223) else f"could not start an administrator process (error {r})"}
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                with open(path, encoding="utf-8") as f:
                    return json.load(f)
            except (OSError, ValueError):
                time.sleep(0.4)
        return {"ok": False, "why": "the administrator process did not answer in time"}
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


def smart_clean(deep=False, allow=(), min_mib=16, elevated=None, protect_model=False):
    """/ram clean: the full clean (an administrator process, one UAC prompt, or this process when it is one already); when that cannot be done the safe clean of your
    own programs, with the reason in rep["fallback"]. `elevated` replaces elevated_clean (tests)"""
    if is_admin():
        rep = full_clean(deep, protect_model=True, allow=allow, min_mib=min_mib) if protect_model else full_clean(deep)
    else:
        fn = elevated or elevated_clean
        rep = fn(deep, protect_model=True) if protect_model else fn(deep)
    if rep.get("ok"):
        return rep
    why = rep.get("why") or "administrator rights were not given"
    rep = safe_clean(allow=allow, min_mib=min_mib)
    rep["fallback"] = why
    return rep


def log_clean(rep, path):
    """one JSON line per clean: when, what, available before and after, the gain, what was trimmed"""
    import json
    rec = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "deep": rep.get("deep", False), "dry_run": rep.get("dry_run", False),
           "avail_before_mib": rep.get("before", {}).get("avail"), "avail_after_mib": rep.get("after", {}).get("avail"), "gain_mib": rep.get("gain_mib"),
           "trimmed": [{"name": n, "pid": pid, "ws_mib": ws} for n, pid, ws in rep.get("trimmed", [])]}
    if rep.get("full"):  # the full clean: the steps of RAMMap's Empty menu and whether each worked
        rec["full"] = True
        rec["steps"] = [{"name": n, "ok": ok, "detail": d} for n, ok, d in rep.get("steps", [])]
    if rep.get("fallback"):
        rec["fallback"] = rep["fallback"]
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass
    return rec
