"""Disposable Ctrl+C sender. Refuse ANY shared console, including one with a shell."""
import os
import sys
import time
from pathlib import Path
import win32api
import win32console
import win32event


from .external import cli_kind, pin, pid_info, shell_chain, sample


def private_signal(pid,handle):
    try: win32console.FreeConsole()
    except Exception: pass
    win32console.AttachConsole(pid)
    try:
        win32api.SetConsoleCtrlHandler(None,True)
        expected={os.getpid(),pid}
        if set(win32console.GetConsoleProcessList())!=expected: return False
        if win32event.WaitForSingleObject(handle,0)!=258: return False
        if set(win32console.GetConsoleProcessList())!=expected: return False
        win32console.GenerateConsoleCtrlEvent(0,0)
        time.sleep(.15)
        return True
    finally:
        win32console.FreeConsole()


def run(pid,birth):
    rows=sample()
    r=rows.get(pid)
    if not r or not cli_kind(r) or not shell_chain(rows,r): return False
    h=pin(r)
    return pid_info(h)[1]==birth and private_signal(pid,h)


if __name__=='__main__':
    try: ok=run(int(sys.argv[1]),int(sys.argv[2]))
    except Exception: ok=False
    sys.exit(0 if ok else 1)
