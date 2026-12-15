"""Capture a local check and stop its process tree on timeout or interruption."""
from __future__ import annotations

from contextlib import ExitStack
import os
import signal
import subprocess
import tempfile
import time


def run_check_command(argv, *, cwd, env, timeout):
    """Like subprocess.run(capture_output=True), scoped to one test invocation."""
    if os.name == "nt":
        return _windows_check(argv, cwd, env, timeout)

    deadline = time.monotonic() + timeout
    with subprocess.Popen(argv, cwd=cwd, env=env, start_new_session=True,
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE) as process:
        try:
            stdout, stderr = process.communicate(timeout=max(0, deadline - time.monotonic()))
        except BaseException:
            # The session leader may already have exited while a descendant
            # still holds a pipe. Never target the agent's own process group.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()
            # POSIX communicate attaches partial byte streams to TimeoutExpired.
            raise
        return subprocess.CompletedProcess(argv, process.returncode, stdout, stderr)


def _windows_check(argv, cwd, env, timeout):
    import _winapi
    import ctypes
    from ctypes import wintypes
    import msvcrt

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.AssignProcessToJobObject.restype = wintypes.BOOL
    kernel.TerminateJobObject.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel.TerminateJobObject.restype = wintypes.BOOL
    kernel.ResumeThread.argtypes = (wintypes.HANDLE,)
    kernel.ResumeThread.restype = wintypes.DWORD

    class Accounting(ctypes.Structure):
        # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        _fields_ = [("cpu_times", ctypes.c_int64 * 4), ("page_faults", wintypes.DWORD),
                    ("total", wintypes.DWORD), ("active", wintypes.DWORD),
                    ("terminated", wintypes.DWORD)]

    kernel.QueryInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.POINTER(Accounting), wintypes.DWORD, ctypes.c_void_p)
    kernel.QueryInformationJobObject.restype = wintypes.BOOL

    def wait_empty(job, until):
        info = Accounting()
        while True:
            if not kernel.QueryInformationJobObject(job, 1, ctypes.byref(info), ctypes.sizeof(info), None):
                raise ctypes.WinError(ctypes.get_last_error())
            if not info.active:
                return True
            remaining = until - time.monotonic()
            if remaining <= 0:
                return False
            time.sleep(min(0.01, remaining))

    # Popen closes the primary thread handle before returning. Keep it until
    # assignment succeeds, so even a very fast child cannot outrun the job.
    create_suspended = 0x00000004
    deadline = time.monotonic() + timeout
    with ExitStack() as stack:
        job = kernel.CreateJobObjectW(None, None)
        if not job:
            raise ctypes.WinError(ctypes.get_last_error())
        stack.callback(_winapi.CloseHandle, job)

        # Separate binary files avoid waiting for EOF from inherited pipes.
        # Only these three standard handles are inherited, never the job.
        stdin = stack.enter_context(open(os.devnull, "rb"))
        stdout = stack.enter_context(tempfile.TemporaryFile())
        stderr = stack.enter_context(tempfile.TemporaryFile())
        handles = [msvcrt.get_osfhandle(f.fileno()) for f in (stdin, stdout, stderr)]
        startup = subprocess.STARTUPINFO(
            dwFlags=_winapi.STARTF_USESTDHANDLES, hStdInput=handles[0],
            hStdOutput=handles[1], hStdError=handles[2],
            lpAttributeList={"handle_list": handles},
        )
        process = None
        assigned = False
        try:
            with ExitStack() as inheritable:
                for handle in handles:
                    os.set_handle_inheritable(handle, True)
                    inheritable.callback(os.set_handle_inheritable, handle, False)
                process, thread, _, _ = _winapi.CreateProcess(
                    None, subprocess.list2cmdline(argv), None, None, True,
                    create_suspended | _winapi.CREATE_NO_WINDOW, env, os.fspath(cwd), startup)
                stack.callback(_winapi.CloseHandle, process)
                stack.callback(_winapi.CloseHandle, thread)

            if not kernel.AssignProcessToJobObject(job, process):
                raise ctypes.WinError(ctypes.get_last_error())
            assigned = True
            if kernel.ResumeThread(thread) == 0xffffffff:
                raise ctypes.WinError(ctypes.get_last_error())
            # Short waits also allow Python to deliver KeyboardInterrupt.
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                wait_ms = max(1, min(100, int(remaining * 1000)))
                if _winapi.WaitForSingleObject(process, wait_ms) == _winapi.WAIT_OBJECT_0:
                    break
            code = _winapi.GetExitCodeProcess(process)
            # The direct command can exit while grandchildren are still writing.
            if not wait_empty(job, deadline):
                raise subprocess.TimeoutExpired(argv, timeout)
        except BaseException as exc:
            if process is None:
                raise
            if assigned:
                if not kernel.TerminateJobObject(job, 1):
                    raise ctypes.WinError(ctypes.get_last_error()) from exc
                if not wait_empty(job, time.monotonic() + 1):
                    raise OSError("Check job did not terminate") from exc
            else:
                # Fail closed if this host cannot nest jobs. The suspended
                # process has not executed any repository code.
                _winapi.TerminateProcess(process, 1)
                if _winapi.WaitForSingleObject(process, 1000) != _winapi.WAIT_OBJECT_0:
                    raise OSError("Suspended check process did not terminate") from exc
            if isinstance(exc, subprocess.TimeoutExpired):
                exc.output, exc.stderr = _read(stdout), _read(stderr)
            raise
        return subprocess.CompletedProcess(argv, code, _read(stdout), _read(stderr))


def _read(stream):
    stream.seek(0)
    return stream.read()
