import json, os, tempfile, time, threading, unittest
from pathlib import Path
from unittest.mock import patch
from agent_atlas.core import Atlas
from agent_atlas.discovery import Discovery, drives
from agent_atlas.skills import Skills

class ScanAndClean(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.home=Path(t.name)/'home'
        self.home.mkdir()
        self.a=Atlas(Path(t.name)/'data',self.home)
        self.a.headless=True
        self.a.start_scan=lambda:None
        self.m=self.a.management
        self.scan=Discovery(self.a)
    def put(self,name,text='---\nname: short-form\n---\ncontent'):
        f=self.home/name
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_text(text,encoding='utf8')
        return f
    def wait(self):
        for _ in range(500):
            s=self.scan.call(dict(op='status'))
            if s['status'] not in ('running','indexing','stopping'):return s
            time.sleep(.02)
        self.fail('scan timed out')
    def test_scope_and_persistence(self):
        a=self.put('folder/one/two/three/alpha/SKILL.md')
        b=self.put('folder/copy/alpha/SKILL.md')
        self.put('folder/.git/not-a-skill/SKILL.md')
        c=self.put('other/renamed/SKILL.md')
        self.scan.call(dict(op='start',scope='folder',path=str(self.home/'folder')))
        self.assertEqual(self.wait()['found'],2)
        self.assertEqual(len(self.a.skills.detail('alpha')['locations']),2)
        self.assertNotIn(str(a.parent),self.a.skills.public_settings()['allowed_roots'])
        with self.assertRaises(ValueError):self.m.skill_choices('alpha')
        self.scan.call(dict(op='start',scope='all'))
        self.assertEqual(self.wait()['found'],3)
        reloaded=Skills(self.a.data_dir,self.home)
        self.assertEqual(len(reloaded.detail('alpha')['locations']),3)
        b.write_text('changed')
        reloaded.scan()
        row=next(x for x in reloaded.manifest()['skills'] if x['name']=='alpha')
        self.assertEqual((row['version_count'],row['location_count']),(2,3))
        self.assertTrue(c.exists())
    def test_renamed_without_header(self):
        self.put('one/alpha/SKILL.md','Check the table cells and headers')
        self.put('two/beta/SKILL.md','Check the table cells and headers')
        self.scan.call(dict(op='start',scope='all'))
        self.assertEqual(self.wait()['found'],2)
        self.assertEqual(len(self.a.skills.detail('alpha')['locations']),2)

    def test_no_double_count(self):
        self.put('.codex/skills/alpha/SKILL.md')
        self.scan.call(dict(op='start',scope='all'))
        self.assertEqual(self.wait()['found'],1)
        self.assertEqual(len(self.a.skills.detail('alpha')['locations']),1)
    def test_cancel_no_commit(self):
        entered=threading.Event()
        ready=threading.Event()
        original=os.scandir
        def pause(folder):
            entered.set();ready.wait(2)
            return original(folder)
        with patch('agent_atlas.discovery.os.scandir',side_effect=pause):
            self.scan.call(dict(op='start',scope='all'))
            self.assertTrue(entered.wait(2))
            self.scan.call(dict(op='stop'))
            ready.set()
            self.assertEqual(self.wait()['status'],'cancelled')
        self.assertFalse((self.a.data_dir/'discovery.json').exists())
    def clean(self):
        return self.m.plan(dict(op='clean',kind='desktop',id='trae',ref=str(self.home/'.trae')))
    def test_reveal_is_bound_to_preview(self):
        path=self.put('.trae/test.log')
        p=self.clean()
        for i in [-1,'0',True,1]:
            with self.assertRaises(ValueError):self.m.reveal(dict(ticket=p['ticket'],index=i))
        self.assertEqual(self.m.reveal(dict(ticket=p['ticket'],index=0,path='wrong'))['path'],str(path))
        if os.name=='nt':
            self.a.headless=False
            with patch('agent_atlas.management.subprocess.Popen') as run:
                self.m.reveal(dict(ticket=p['ticket'],index=0))
                self.assertEqual(run.call_args.args[0][1:],['/select,',str(path)])
    def test_changed_busy_partial(self):
        a=self.put('.trae/a.log')
        b=self.put('.trae/b.log')
        c=self.put('.trae/c.log')
        p=self.clean()
        a.write_text('changed')
        old=Path.rename
        def busy(src,dst):
            if src==b:raise PermissionError('busy')
            return old(src,dst)
        with patch.object(Path,'rename',busy):
            r=self.m.apply(dict(ticket=p['ticket'],selected=[2,0,1]))
        self.assertEqual(r['moved'],1)
        self.assertEqual(len(r['failures']),2)
        self.assertTrue(a.exists() and b.exists() and not c.exists())
        self.assertEqual(self.a.history.trashed()[0]['moved'],1)
        self.assertEqual(self.a.history.undo(r['trash'])['restored'],1)
        self.assertTrue(c.exists())
        self.assertEqual(a.read_text(),'changed')
    def test_legacy_payload_and_invalid_destinations(self):
        history=self.a.history
        root=history.trash_dir/'20261214-182457-efb123ab'
        legacy=self.home/'AppData/Local/SkillDock/Recycle'/root.name
        def stored(directory):return dict(kind='clean',moves=[dict(dst=str(directory/'1'))])
        self.assertEqual(history.clean_payload(root,stored(legacy)),legacy)
        self.assertEqual(history.clean_payload(root,stored(root/'payload')),root/'payload')
        with self.assertRaises(ValueError):history.clean_payload(root,stored(self.home/'Documents'))
        with self.assertRaises(ValueError):history.clean_payload(root,stored(legacy.parent/'unrelated'))
        from agent_atlas.paths import real
        def virtual(path):
            return real(self.home/'AppData/Local/Packages/Example/LocalCache/Local/SkillDock/Recycle'/root.name) if path==legacy else real(path)
        with patch('agent_atlas.history.real',side_effect=virtual):
            with self.assertRaises(ValueError):history.clean_payload(root,stored(legacy))
            new=self.home/'.skilldock/Recycle'/root.name
            self.assertEqual(history.clean_payload(root,stored(new)),new)

    def test_cross_drive_if_available(self):
        target=Path(__file__).resolve().parents[1]/'evidence'
        if os.name!='nt' or target.drive==self.home.drive:self.skipTest('needs two drives')
        with tempfile.TemporaryDirectory(dir=target) as tmp:
            a=Atlas(Path(tmp),self.home)
            a.headless=True
            a.start_scan=lambda:None
            x=self.put('.trae/cache/data.txt')
            m=a.management
            for action in ('undo','purge'):
                d=m.plan(dict(op='clean',kind='desktop',id='trae',ref=str(self.home/'.trae')))
                out=m.apply(dict(ticket=d['ticket'],selected=[0]))
                self.assertFalse(x.exists())
                folder=a.history.local_payload(a.history.trash_dir/out['trash'])
                self.assertTrue((folder/'0/data.txt').is_file())
                getattr(a.history,action)(out['trash'])
                self.assertEqual(x.exists(),action=='undo')
                self.assertFalse(folder.exists())
