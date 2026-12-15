"""Short-lived private helper for the windowless build, never a second server."""
import sys
import os
import re
import subprocess
import win32event
from pathlib import Path

if __name__=='__main__':
    sys.path.insert(0,str(Path(__file__).resolve().parents[2]))


def run(args):
    import pythoncom
    from agent_atlas.tasks.control import worker
    from agent_atlas.tasks import console_guard, interrupt, commands
    from agent_atlas.tasks.observe import sample
    if len(args) not in (2,3): return 2
    op,value=args[:2]
    if op=='exercise' and re.fullmatch(r'Local\\AiTask-[a-f0-9]{48}-end',value):
        signal=win32event.OpenEvent(0x100000,False,value)
        child=None
        if len(args)==2:
            child=subprocess.Popen([*worker('exercise'),value,'child'],creationflags=subprocess.CREATE_NO_WINDOW)
        win32event.WaitForSingleObject(signal,600000)
        if child: child.wait(5)
        return 0
    if len(args)!=3 or not value.isdecimal(): return 2
    pid=int(value)
    if op=='interrupt' and re.fullmatch(r'Local\\AiTask-[a-f0-9]{48}',args[2]):
        interrupt.send(pid,args[2])
        return 0
    if op=='console':
        return 0 if console_guard.run(pid,int(args[2])) else 1
    if op=='signal':
        rows=sample()
        actions={}
        commands.identify(rows,actions)
        if not any(a.op=='cancel' and a.target[0]['pid']==pid for a in actions.values()): return 1
        h=commands.pin(rows[pid])
        if commands.pid_info(h)[1]!=int(args[2]): return 1
        return 0 if console_guard.private_signal(pid,h) else 1
    return 2

if __name__=='__main__': sys.exit(run(sys.argv[1:]))
