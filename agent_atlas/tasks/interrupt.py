"""One short-lived sender for a private console. No class-wide WM_CLOSE or PID sweep."""
import os
import sys
import time
import win32console as console
import win32api
import win32job
import win32event

def send(pid,name):
    job=win32job.OpenJobObject(win32job.JOB_OBJECT_QUERY,False,name)
    try: console.FreeConsole()
    except Exception: pass
    console.AttachConsole(pid)
    try:
        win32api.SetConsoleCtrlHandler(None,True)
        pids=set(console.GetConsoleProcessList())-{os.getpid()}
        if pid not in pids: return
        handles=[win32api.OpenProcess(0x101000,False,p) for p in pids]
        if any(not win32job.IsProcessInJob(h,job) or win32event.WaitForSingleObject(h,0)!=258 for h in handles): return
        if set(console.GetConsoleProcessList())-{os.getpid()}!=pids: return
        console.GenerateConsoleCtrlEvent(0,0)
        time.sleep(.15)
    finally:
        console.FreeConsole()

if __name__=='__main__': send(int(sys.argv[1]),sys.argv[2])
