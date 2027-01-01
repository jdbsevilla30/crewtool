"""Own worker and archive process trees, including children retaining pipe handles."""
from contextlib import contextmanager
import os
import signal
import subprocess
import time

if __package__:
    from . import execution
else:
    import execution


def windows_job(proc):
    import ctypes as c
    from ctypes import wintypes as win

    class Basic(c.Structure):
        _fields_ = [("process_time", c.c_longlong), ("job_time", c.c_longlong),
                    ("flags", win.DWORD), ("minimum", c.c_size_t), ("maximum", c.c_size_t),
                    ("processes", win.DWORD), ("affinity", c.c_size_t),
                    ("priority", win.DWORD), ("scheduling", win.DWORD)]

    class Extended(c.Structure):
        _fields_ = [("basic", Basic), ("io", c.c_ulonglong * 6), ("memory", c.c_size_t * 4)]

    api = c.WinDLL("kernel32", use_last_error=True)
    api.CreateJobObjectW.restype = win.HANDLE
    handle = api.CreateJobObjectW(None, None)
    if not handle:
        raise c.WinError(c.get_last_error())
    job = win.HANDLE(handle)
    info = Extended()
    info.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    try:
        if not api.SetInformationJobObject(job, 9, c.byref(info), c.sizeof(info)):
            raise c.WinError(c.get_last_error())
        if not api.AssignProcessToJobObject(job, win.HANDLE(int(proc._handle))) and proc.poll() is None:
            raise c.WinError(c.get_last_error())
    except BaseException:
        api.CloseHandle(job)
        raise
    return lambda: api.CloseHandle(job)


@contextmanager
def tree(args, **kwargs):
    execution.guard()
    with subprocess.Popen(args, start_new_session=os.name != "nt", **kwargs) as proc:
        close = None
        released = False

        def release():
            nonlocal released
            if released:
                return
            released = True
            if close:
                close()
            elif os.name != "nt" and hasattr(proc, "pid"):
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if hasattr(proc, "poll") and proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)

        try:
            if os.name == "nt" and hasattr(proc, "_handle"):
                close = windows_job(proc)
            proc.release_tree = release
            yield proc
        finally:
            release()
            if hasattr(proc, "release_tree"):
                del proc.release_tree


def wait(proc, args, timeout, operation):
    deadline = time.monotonic() + timeout
    try:
        while True:
            execution.guard()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(args, timeout)
            try:
                result = operation(timeout=min(remaining, 0.5))
            except subprocess.TimeoutExpired:
                if proc.poll() is not None:
                    # The parent exited but a descendant may still own stdout.
                    proc.release_tree()
                continue
            execution.guard()
            return result
    finally:
        # Close inherited handles before the caller joins its pipe readers.
        proc.release_tree()


def archive(args, *, timeout, **kwargs):
    if execution.CURRENT.get() is None:
        return subprocess.run(args, timeout=timeout, **kwargs)
    with tree(args, **kwargs) as proc:
        out, err = wait(proc, args, timeout, proc.communicate)
        return subprocess.CompletedProcess(args, proc.returncode, out, err)
