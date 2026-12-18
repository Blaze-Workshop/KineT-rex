"""A program in a real Windows pseudo console (ConPTY, what Windows Terminal and VS Code use), with a pyte screen on the terminal side: what the user would see.

    s = ConPty('"python" -I -m kt_chat', cols=120, rows=30, env={...})
    s.type_line("hi"); s.wait_for(lambda rows: any("t/s" in r for r in rows)); s.rows(); s.resize(80, 24); s.close()

The child gets the pseudo console as its console even when this process runs with pipes (pytest, CI): STARTF_USESTDHANDLES with no handles, so it does not
inherit ours. The console host re-draws what the program writes (as it does for Windows Terminal), so the screen here is checked as text, not as escape codes."""
import ctypes
import os
import threading
import time
from ctypes import wintypes

import pyte

K = ctypes.WinDLL("kernel32", use_last_error=True)
HANDLE = ctypes.c_void_p


class COORD(ctypes.Structure):
    _fields_ = [("X", ctypes.c_short), ("Y", ctypes.c_short)]


class STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR), ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD),
                ("dwY", wintypes.DWORD), ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("wShowWindow", wintypes.WORD),
                ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p), ("hStdInput", HANDLE), ("hStdOutput", HANDLE), ("hStdError", HANDLE)]


class STARTUPINFOEXW(ctypes.Structure):
    _fields_ = [("StartupInfo", STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]


class PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", HANDLE), ("hThread", HANDLE), ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


K.CreatePipe.argtypes = [ctypes.POINTER(HANDLE), ctypes.POINTER(HANDLE), ctypes.c_void_p, wintypes.DWORD]
K.CreatePseudoConsole.argtypes = [COORD, HANDLE, HANDLE, wintypes.DWORD, ctypes.POINTER(HANDLE)]
K.ResizePseudoConsole.argtypes = [HANDLE, COORD]
K.ClosePseudoConsole.argtypes = [HANDLE]
K.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(ctypes.c_size_t)]
K.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
K.CreateProcessW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, wintypes.BOOL, wintypes.DWORD, ctypes.c_void_p, wintypes.LPCWSTR,
                             ctypes.POINTER(STARTUPINFOEXW), ctypes.POINTER(PROCESS_INFORMATION)]
K.ReadFile.argtypes = [HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
K.WriteFile.argtypes = [HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
K.WaitForSingleObject.argtypes = [HANDLE, wintypes.DWORD]
K.GetExitCodeProcess.argtypes = [HANDLE, ctypes.POINTER(wintypes.DWORD)]
K.TerminateProcess.argtypes = [HANDLE, wintypes.UINT]
K.CloseHandle.argtypes = [HANDLE]

PSEUDOCONSOLE = 0x00020016
EXTENDED_STARTUPINFO_PRESENT, CREATE_UNICODE_ENVIRONMENT, STARTF_USESTDHANDLES = 0x00080000, 0x00000400, 0x00000100


class ConPty:
    def __init__(self, cmdline, cols=120, rows=30, env=None, drop_env=("WT_SESSION", "WT_PROFILE_ID", "TERM_PROGRAM", "NO_COLOR", "ConEmuANSI")):
        in_r, in_w, out_r, out_w = HANDLE(), HANDLE(), HANDLE(), HANDLE()
        K.CreatePipe(ctypes.byref(in_r), ctypes.byref(in_w), None, 0)
        K.CreatePipe(ctypes.byref(out_r), ctypes.byref(out_w), None, 0)
        self.hpc = HANDLE()
        hr = K.CreatePseudoConsole(COORD(cols, rows), in_r, out_w, 0, ctypes.byref(self.hpc))
        if hr != 0:
            raise OSError(f"CreatePseudoConsole failed 0x{hr & 0xFFFFFFFF:08X}")
        size = ctypes.c_size_t()
        K.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        self.attr = ctypes.create_string_buffer(size.value)
        K.InitializeProcThreadAttributeList(self.attr, 1, 0, ctypes.byref(size))
        K.UpdateProcThreadAttribute(self.attr, 0, PSEUDOCONSOLE, self.hpc, ctypes.sizeof(HANDLE), None, None)
        si = STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(si)
        si.StartupInfo.dwFlags = STARTF_USESTDHANDLES  # no handles of ours: the child's console is the pseudo console, even when we run with pipes
        si.lpAttributeList = ctypes.cast(self.attr, ctypes.c_void_p)
        pi = PROCESS_INFORMATION()
        e = {k: v for k, v in os.environ.items() if k not in drop_env}  # what a terminal launched by the default-terminal handoff gives: no WT_SESSION
        e.update(env or {})
        envblock = ctypes.create_unicode_buffer("\0".join(f"{k}={v}" for k, v in e.items()) + "\0\0")
        if not K.CreateProcessW(None, cmdline, None, None, False, EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT, envblock, None, ctypes.byref(si),
                                ctypes.byref(pi)):
            raise OSError(f"CreateProcess failed {ctypes.get_last_error()}")
        self.proc = pi.hProcess
        K.CloseHandle(pi.hThread)
        self.inp, self.out = in_w, out_r
        K.CloseHandle(in_r)
        K.CloseHandle(out_w)
        self.lock = threading.Lock()
        self.screen = pyte.Screen(cols, rows)
        self.stream = pyte.ByteStream(self.screen)
        self.raw = bytearray()
        self.alive = True
        threading.Thread(target=self._reader, daemon=True).start()

    def _reader(self):
        buf = ctypes.create_string_buffer(65536)
        n = wintypes.DWORD()
        while K.ReadFile(self.out, buf, 65536, ctypes.byref(n), None) and n.value:
            data = buf.raw[:n.value]
            with self.lock:
                self.raw += data
                self.stream.feed(data)
        self.alive = False

    # ------------------------------------------------------------------ input
    def send(self, s):
        b = s.encode("utf-8")
        n = wintypes.DWORD()
        K.WriteFile(self.inp, b, len(b), ctypes.byref(n), None)

    def type_line(self, text, enter=True):
        """type like a person: the chat takes 8 or more characters in ONE read as a paste (Enter inside it is a new line), so 4 at a time, then Enter alone"""
        for i in range(0, len(text), 4):
            self.send(text[i:i + 4])
            time.sleep(0.04)
        if enter:
            time.sleep(0.25)
            self.send("\r")

    # ------------------------------------------------------------------ the screen
    def rows(self):
        with self.lock:
            return [line.rstrip() for line in self.screen.display]

    def cursor(self):
        with self.lock:
            return self.screen.cursor.y, self.screen.cursor.x, self.screen.cursor.hidden

    def wait_for(self, pred, timeout=20.0, settle=0.3):
        """wait until pred(rows) is true, then a moment for the rest of the drawing; returns the rows (or raises TimeoutError with the screen)"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            if pred(self.rows()):
                time.sleep(settle)
                return self.rows()
            time.sleep(0.05)
        raise TimeoutError("the screen never got there:\n" + "\n".join(self.rows()))

    def resize(self, cols, rows):
        with self.lock:
            self.screen.resize(rows, cols)
        K.ResizePseudoConsole(self.hpc, COORD(cols, rows))

    # ------------------------------------------------------------------ the process
    def wait_exit(self, seconds):
        return K.WaitForSingleObject(self.proc, int(seconds * 1000)) == 0

    def exit_code(self):
        c = wintypes.DWORD()
        K.GetExitCodeProcess(self.proc, ctypes.byref(c))
        return c.value

    def close(self):
        if not self.wait_exit(0):
            K.TerminateProcess(self.proc, 1)
        K.ClosePseudoConsole(self.hpc)
        K.CloseHandle(self.proc)
