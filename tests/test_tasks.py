"""Offline Windows integration checks. Never signal a process from the machine inventory."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

if os.name=='nt':
    import pythoncom
    from agent_atlas.tasks import commands as cm, observe, external, console_guard
    from agent_atlas.tasks.control import Refused
    from agent_atlas.tasks.panel import Panel


@unittest.skipUnless(os.name=='nt','Windows tasks')
class TaskTests(unittest.TestCase):
    def test_unknown_action(self):
        x=external.External()
        with self.assertRaises(Refused): x.call(dict(op='prepare',ticket='',action='100'))
        with self.assertRaises(Refused): x.call(dict(op='apply',ticket='',action='end',pid=100))

    def test_managed_cycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            inst=Panel(Path(tmp))
            def data(op,gen):
                return dict(op=op,src='demo',generation=gen,force='')
            slot=inst.ctrl.slots['demo']
            old=data('start',slot.generation)
            inst.call(old,[])
            try:
                time.sleep(.45)
                first=slot.ids()
                self.assertGreaterEqual(len(first),2)
                with self.assertRaises(Refused):inst.call(old,[])
                inst.call(data('restart',slot.generation),[])
                self.assertTrue(set(slot.ids()).isdisjoint(first))
                restored=Panel(Path(tmp))
                self.assertEqual(restored.ctrl.slots['demo'].ids(),slot.ids())
                inst.call(data('stop',slot.generation),[])
                self.assertFalse(slot.ids())
            finally:
                if slot.ids():slot.stop()

    def test_mcp_instance_only(self):
        from agent_atlas.tasks import services
        with tempfile.TemporaryDirectory() as tmp:
            script=Path(tmp)/'server.py'
            script.write_text('import time;time.sleep(45)',encoding='utf8')
            exe=os.path.normcase(sys.executable)
            launcher=Path(tmp)/'host.py'
            launcher.write_text('''import subprocess,sys,time
from pathlib import Path
p=Path(__file__).parent
jobs=[subprocess.Popen([sys.executable,str(p/"server.py")]) for _ in range(2)]
(p/"ids").write_text(" ".join(str(x.pid) for x in jobs))
for i in range(300):
 if (p/"exit").exists():break
 time.sleep(.1)
for j in jobs:
 if j.poll() is None:j.terminate()
 j.wait()
''',encoding='utf8')
            host=subprocess.Popen([sys.executable,str(launcher)],creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                for n in range(100):
                    if (Path(tmp)/'ids').exists():break
                    time.sleep(.05)
                a,b=map(int,(Path(tmp)/'ids').read_text().split())
                pythoncom.CoInitialize()
                observe.configure([])
                with patch.dict(observe.EXACT,{exe:'codex'}),patch.object(services,'configs',lambda:{'codex':[('fixture',exe,[str(script)])]}):
                    def sample():
                        return {i:r for i,r in observe.sample().items() if i in (a,b,host.pid)}
                    rows=sample()
                    self.assertTrue(all(rows[i]['ppid']==host.pid for i in (a,b)))
                    actions={}
                    found=services.identify(rows,actions)
                    self.assertEqual({x['pid'] for x in found},{a,b})
                    act=actions[next(x['stop'] for x in found if x['pid']==a)]
                    services.stop(*act.target)
                    left=sample()
                    self.assertNotIn(a,left)
                    self.assertIn(b,left)
                    self.assertIn(host.pid,left)
            finally:
                (Path(tmp)/'exit').touch()
                host.wait(6)

    def test_two_local_commands(self):
        # The two test parents are private Python processes, never the user's Orca or Codex.
        # Restrict every sample to our own children and exercise real WMI, handles and confirmation flow.
        with tempfile.TemporaryDirectory() as tmp:
            done=Path(tmp)/'done'
            runner=Path(tmp)/'fixture.py'
            runner.write_text("""import sys,time,subprocess,os
from pathlib import Path
f=Path(sys.argv[1])
ps=os.path.join(os.environ['SystemRoot'],'System32','WindowsPowerShell','v1.0','powershell.exe')
def launch(*args,console=False):
 s=subprocess.STARTUPINFO()
 s.dwFlags|=subprocess.STARTF_USESHOWWINDOW
 s.wShowWindow=0
 return subprocess.Popen(list(args),startupinfo=s,creationflags=subprocess.CREATE_NEW_CONSOLE if console else subprocess.CREATE_NO_WINDOW)
if len(sys.argv)==2: jobs=[launch(sys.executable,__file__,str(f),'parent')]
else:
 jobs=[launch(ps,'-NoProfile','-Command','Start-Sleep -Seconds '+str(n),console=True) for n in (40,41)]
 f.with_suffix('.pids').write_text(' '.join(str(p.pid) for p in jobs))
for n in range(350):
 if f.exists():break
 time.sleep(.1)
for j in jobs:
 try:j.wait(2)
 except subprocess.TimeoutExpired:j.terminate();j.wait(3)
""",encoding='utf8')
            host=subprocess.Popen([sys.executable,str(runner),str(done)],creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                for _ in range(100):
                    if done.with_suffix('.pids').exists(): break
                    time.sleep(.05)
                a,b=map(int,done.with_suffix('.pids').read_text().split())
                time.sleep(.6)
                pythoncom.CoInitialize()
                observe.configure([])
                raw=observe.sample()
                parent=raw[a]['ppid']
                self.assertEqual(raw[b]['ppid'],parent)
                self.assertEqual(raw[parent]['ppid'],host.pid)
                def fixture():
                    rows=observe.sample()
                    subset={pid:r.copy() for pid,r in rows.items() if pid in (a,b,parent,host.pid) or r['ppid'] in (a,b)}
                    subset[host.pid]['name']='orca.exe'
                    for pid in (a,b):
                        if pid in subset:
                            subset[pid]['cmd']=subprocess.list2cmdline([subset[pid]['path'],'-NoProfile','-Command','Start-Sleep -Seconds '+str(40+(pid==b))])
                    return subset
                rows=fixture()
                calls=[dict(owner=parent,birth=rows[parent]['birth'],when=rows[pid]['birth'],pattern=cm.canonical(cm.argv(rows[pid]['cmd'])),bot='fixture',chat='test',ref=str(pid)) for pid in (a,b)]
                self.assertTrue(all(c['pattern'] for c in calls))
                with patch.dict(cm.BIN,{'codex':Path(rows[parent]['path'])}),patch.object(cm,'source',lambda x:'orca' if x['pid']==host.pid else ''),patch.object(cm,'running_calls',lambda:calls),patch.object(external,'sample',fixture):
                    ext=external.External()
                    ext.snapshot(rows,[])
                    self.assertEqual([x['pid'] for x in ext.commands],[a,b])
                    self.assertFalse(cm.match(rows,{**calls[0],'birth':calls[0]['birth']-1}))
                    self.assertFalse(cm.match(rows,{**calls[0],'pattern':calls[1]['pattern'],'when':0}))
                    self.assertFalse(cm.alone({**rows,0:{'name':'shared.exe','ppid':a,'birth':time.time()}},rows[a]))
                    token=ext.commands[0]['end']
                    ticket=ext.call(dict(op='prepare',action=token,ticket=''))['ticket']
                    apply=dict(op='apply',action=token,ticket=ticket)
                    calls[0]['when']-=100
                    with self.assertRaises(Refused): ext.call(apply)
                    calls[0]['when']+=100
                    with self.assertRaises(Refused): ext.call(apply)
                    apply['ticket']=ext.call(dict(op='prepare',action=token,ticket=''))['ticket']
                    ext.call(apply)
                    with self.assertRaises(Refused):ext.call(apply)
                    after=fixture()
                    self.assertNotIn(a,after)
                    for pid in (b,parent,host.pid):
                        self.assertEqual(observe.identity(rows[pid]),observe.identity(after[pid]))
                    # Verify the private console sender separately in an isolated Python helper.
                    cmd='from agent_atlas.tasks.console_guard import private_signal; import win32api,sys; p=int(sys.argv[1]); sys.exit(0 if private_signal(p,win32api.OpenProcess(0x101000,False,p)) else 1)'
                    subprocess.run([sys.executable,'-c',cmd,str(b)],creationflags=subprocess.CREATE_NO_WINDOW,timeout=8,check=True)
                    time.sleep(.7)
                    self.assertNotIn(b,fixture())
                    self.assertIsNone(host.poll())
            finally:
                done.touch()
                host.wait(10)

if __name__=='__main__':unittest.main()
