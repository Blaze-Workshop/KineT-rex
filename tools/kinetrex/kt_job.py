"""kt_job - the model server ends with kinetrex, however kinetrex ends (Windows job object with KILL_ON_JOB_CLOSE).

A loaded 125B model holds ~12 GB of locked RAM and most of the GPU. Without this, a server whose kinetrex was killed (Task Manager, a crashed terminal, a closed window
that never delivered its close event) keeps running, the next start finds no memory and the user finds a 12 GB `llama-server.exe` in the task list. The job handle lives
in this module for as long as kinetrex lives; when the process ends for any reason Windows closes the handle and ends every process in the job.

    kt_job.bind(popen)      # right after subprocess.Popen(...): True when the process is now tied to this one
"""
import os

_job = None  # the job handle: closed by Windows when this process ends, not before


def _api():
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    k.SetInformationJobObject.restype = wintypes.BOOL
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k.OpenProcess.restype = wintypes.HANDLE
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    return ctypes, wintypes, k


def _create():
    ctypes, wintypes, k = _api()

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD), ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class IO(ctypes.Structure):
        _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount", "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class EXTENDED(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC), ("IoInfo", IO), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    job = k.CreateJobObjectW(None, None)
    if not job:
        return None
    info = EXTENDED()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not k.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):  # JobObjectExtendedLimitInformation
        k.CloseHandle(job)
        return None
    return job


def bind(proc):
    """tie a subprocess.Popen to this process: True when done, False where it cannot be (not Windows, or the process sits in a job that forbids nesting: then it is
    simply not tied, as before)"""
    global _job
    if os.name != "nt":
        return False
    try:
        ctypes, wintypes, k = _api()
        if _job is None:
            _job = _create()
            if _job is None:
                return False
        h = k.OpenProcess(0x0100 | 0x0001, False, proc.pid)  # PROCESS_SET_QUOTA | PROCESS_TERMINATE
        if not h:
            return False
        try:
            return bool(k.AssignProcessToJobObject(_job, h))
        finally:
            k.CloseHandle(h)
    except Exception:  # noqa: BLE001  (never a reason to stop a chat)
        return False
