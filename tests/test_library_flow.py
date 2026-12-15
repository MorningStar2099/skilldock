"""End-to-end filesystem cases. Every test uses a new sandbox home."""
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from unittest import TestCase
import tempfile,json,time

from agent_atlas.canvas import Canvas,check_graph
from agent_atlas.library import Library
from agent_atlas.skills import Skills,_row_id
from agent_atlas.management import Management,uninstaller


class LibraryTest(TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.home=self.root/'home'
        data=self.root/'data'
        data.mkdir()
        self.a=a=SimpleNamespace(skills=Skills(data,self.home),home=self.home,data_dir=data,
                                 headless=True,sessions={},scanning=False,version=0)
        a.management=Management(a)
        self.sk=a.skills
        self.lib=Library(a)
        self.board=Canvas(self.lib)
        self.sid=_row_id('demo')
        self.src=self.home/'.config/agent-atlas/skills/demo'

    def put(self,rel,text='Example'):
        dest=self.home/rel
        dest.parent.mkdir(parents=True,exist_ok=True)
        dest.write_text(text,encoding='utf8')
        return dest

    def upload(self):
        t=self.lib.begin('demo')['ticket']
        self.lib.part(t,'SKILL.md',0,b'# example')
        self.lib.part(t,'scripts/run.txt',0,b'part1')
        self.lib.part(t,'scripts/run.txt',5,b'part2')
        self.lib.finish(t)

    def target(self,agent):
        return next(x for x in self.lib.targets(self.sid)['targets'] if x['agent']==agent)

    def move(self,agent,action):
        target=self.target(agent)
        self.assertEqual(target['state'],action)
        self.lib.change(dict(id=self.sid,key=target['key'],op=action))
        return Path(target['path'])

    def test_import_and_duplicates(self):
        self.upload()
        self.assertEqual((self.src/'scripts/run.txt').read_bytes(),b'part1part2')
        with self.assertRaises(ValueError):self.upload()
        self.assertFalse(self.lib.uploads)
        for name in ('..','a/b','x:stream','COM1','foo.','..\\demo'):
            with self.assertRaises(ValueError):self.lib.begin(name)
        t=self.lib.begin('bad')['ticket']
        for name in ('../other','a/../SKILL.md','x:stream','auth.json'):
            with self.assertRaises(ValueError):self.lib.part(t,name,0,b'x')
        with self.assertRaises(ValueError):self.lib.finish(t)

    def test_restore_each_copy(self):
        self.upload()
        first=self.move('codex','load')
        second=self.move('claude','load')
        self.assertTrue((second/'scripts/run.txt').is_file())
        (first/'scripts/run.txt').write_bytes(b'edited')
        self.move('codex','unload')
        self.assertFalse(first.exists())
        self.assertTrue(self.src.exists() and second.exists())
        self.assertEqual(self.target('claude')['state'],'unload')
        self.move('codex','restore')
        self.assertEqual((first/'scripts/run.txt').read_bytes(),b'edited')
        self.assertEqual((second/'scripts/run.txt').read_bytes(),b'part1part2')

    def test_custom_agent(self):
        custom=self.root/'myapp'/'skills'
        custom.mkdir(parents=True)
        self.sk.add_root(str(custom))
        self.upload()
        dest=self.move('custom','load')
        self.assertEqual(dest,custom/'demo')
        self.move('custom','unload')
        self.assertTrue(self.src.exists() and not dest.exists())
        self.move('custom','restore')
        self.assertTrue(dest.exists())

    def test_unload_only_copy(self):
        self.put('.claude/skills/demo/SKILL.md')
        self.sk.scan()
        self.move('claude','unload')
        self.assertTrue(self.sk.detail(self.sid)['local'])
        self.assertEqual(self.target('claude')['state'],'restore')
        self.assertTrue(self.a.management.skill_choices(self.sid)[1])
        self.assertTrue(self.move('claude','restore').is_dir())

    def test_bundles_and_cloud(self):
        self.put('.codex/skills/.system/demo/SKILL.md')
        base='AppData/Local/Qianwen/User Data/qwen-agent/001/skills/'
        self.put(base+'demo/SKILL.md')
        self.put(base+'.cloud-skills.json',json.dumps({'skills':{'a':{'slug':'demo'}}}))
        self.put(base+'personal/SKILL.md')
        self.sk.scan()
        self.assertFalse(self.sk.detail(self.sid)['local'])
        self.assertTrue(self.sk.detail('personal')['local'])
        for agent in ('codex','qwen'):
            target=self.target(agent)
            self.assertEqual(target['state'],'protected')
            with self.assertRaises(ValueError):
                self.lib.change(dict(id=self.sid,key=target['key'],op='unload'))
        with self.assertRaises(ValueError):self.a.management.skill_choices(self.sid)
        with self.assertRaises(ValueError):self.board.call(dict(id=self.sid,op='open'))
        self.assertFalse(self.board.root.exists())
        self.assertTrue(self.board.call(dict(id=self.sid,op='open',explicit=True))['graph'])
        self.move('claude','load')
        self.assertEqual(self.target('codex')['state'],'protected')
        self.move('claude','unload')
        self.assertTrue(self.sk.detail(self.sid)['local'])
        self.assertEqual(len(self.a.management.skill_choices(self.sid)[1]),1)

    def test_changed_entry_blocked(self):
        self.upload()
        path=self.move('codex','load')
        (path/'SKILL.md').write_text('changed')
        with self.assertRaises(ValueError):self.move('codex','unload')
        self.assertTrue(path.is_dir())

    def test_canvas_model_and_graph(self):
        self.upload()
        def call(op,**params):
            return self.board.call(dict(id=self.sid,op=op,**params))
        opened=call('open')
        g=opened['graph']
        with self.assertRaises(ValueError):
            check_graph(dict(g,edges=g['edges']+[['n3','n0']]))
        opts=dict(mode='codex',graph=g,hash=opened['hash'],form={f:'hello' for f in g['fields']})
        with self.assertRaises(ValueError):call('run',**opts)
        self.a.home=Path.home()
        self.a.headless=False
        self.board.exe=Path(__file__)
        with patch.object(self.board,'generate',return_value='draft') as model:
            run=call('run',confirmed=True,**opts)
            for _ in range(100):
                state=call('status')
                if state['status']!='running':break
                time.sleep(.01)
            self.assertEqual(state['status'],'review')
            self.assertEqual(state['outputs']['n1'],'draft')
            self.assertIn('# example',model.call_args.args[1])
            self.assertIn('hello',model.call_args.args[1])
            self.assertEqual(call('stop',run=run['run'])['status'],'stopped')

    def test_uninstaller_changed(self):
        exe=self.put('program/Uninstall.exe')
        row=dict(id='marvis',kind='desktop',name='Marvis',path=str(exe),verified=True)
        flags='--oem-uninstall=0 --uninstall-entry=2'
        reg=f'"{exe}" '+flags
        self.assertEqual(uninstaller(row,self.home,[reg]),('installer',[str(exe),*flags.split()]))
        self.assertEqual(uninstaller(row,self.home,[reg+' /S']),('windows',[]))
        m=self.a.management
        self.a.home=Path.home()
        with patch.object(m,'program',return_value=(row,[])),patch('agent_atlas.management.registered',return_value=[reg]),patch.object(m,'launch') as launch:
            p=m.plan(dict(op='uninstall',id='marvis',kind='desktop',ref=str(exe)))
            exe.write_text('entry changed')
            with self.assertRaises(ValueError):m.apply(p)
            launch.assert_not_called()
