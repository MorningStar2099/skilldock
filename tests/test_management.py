import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from agent_atlas.core import Atlas
from agent_atlas.management import uninstaller, npm_package


class ManagementTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home=Path(temp.name)/'home'
        self.home.mkdir()
        self.a=Atlas(self.home.parent/'data', self.home)
        self.a.headless=True
        self.a.start_scan=lambda: None
        self.m=self.a.management

    def put(self, name, text='test'):
        f=self.home/name
        f.parent.mkdir(parents=True,exist_ok=True)
        f.write_text(text,'utf8')
        return f

    def test_skill_choose_one_of_two(self):
        left=self.put('.codex/skills/sample/SKILL.md')
        right=self.put('.claude/skills/sample/SKILL.md')
        self.a.skills.scan()
        result=self.m.plan(dict(op='skill',id='sample'))
        self.assertEqual(len(result['items']),2)
        index=next(i for i,x in enumerate(result['items']) if x['agent']=='codex')
        ticket=dict(ticket=result['ticket'],selected=[index])
        trash=self.m.apply(ticket)['trash']
        self.assertFalse(left.exists())
        self.assertTrue(right.exists())
        with self.assertRaises(ValueError):self.m.apply(ticket)
        self.a.history.undo(trash)
        self.assertTrue(left.exists())

    def test_builtin_and_settings_protected(self):
        self.put('.codex/skills/.system/core/SKILL.md')
        self.put('.codex/skills/sample/SKILL.md')
        self.a.skills.scan()
        with self.assertRaises(ValueError):self.m.plan(dict(op='skill',id='core'))
        ticket=self.m.plan(dict(op='skill',id='sample'))['ticket']
        self.a.skills.set_write(False)
        with self.assertRaises(PermissionError):self.m.apply(dict(ticket=ticket,selected=[0]))

    def clean(self):
        return self.m.plan(dict(op='clean',kind='desktop',id='trae',ref=str(self.home/'.trae')))

    def test_safe_choices_and_undo(self):
        x=self.put('.trae/browser/Cache/1')
        self.put('.trae/browser/Cookies')
        self.put('.trae/auth.json')
        self.put('.trae/prefs.json')
        work=self.put('.trae/project/file.txt')
        self.a.sessions['x']=dict(cwd=str(work.parent))
        p=self.clean()
        self.assertEqual({i['label'] for i in p['items']},{str(Path('browser')/'Cache'),'prefs.json'})
        self.assertTrue(p['items'][0]['cache'])
        trash=self.m.apply(dict(ticket=p['ticket'],selected=[0]))['trash']
        self.assertFalse(x.exists())
        self.assertTrue(work.exists())
        self.a.history.undo(trash)
        self.assertTrue(x.exists())

    def test_install_or_data_change_cancels_cleanup(self):
        x=self.put('.trae/cache/test')
        p=self.clean()
        x.write_text('changed')
        with self.assertRaises(ValueError):self.m.apply(dict(ticket=p['ticket'],selected=[0]))
        p=self.clean()
        self.put('AppData/Local/Programs/Trae/Trae.exe')
        with self.assertRaises(ValueError):self.m.apply(dict(ticket=p['ticket'],selected=[0]))
        self.assertTrue(x.exists())

    def test_uninstall_requires_confirmation_and_desktop(self):
        x=self.put('AppData/Local/Programs/Trae/Trae.exe')
        other=self.put('elsewhere/Uninstall Trae.exe')
        exe=self.put('AppData/Local/Programs/Trae/Uninstall Trae.exe')
        row=dict(id='trae',kind='desktop',path=str(x))
        self.assertEqual(uninstaller(row,self.home,[str(other)])[0],'windows')
        self.assertEqual(uninstaller(row,self.home,['"'+str(exe)+'" /S']),('installer',[str(exe)]))
        with patch('agent_atlas.management.subprocess.Popen') as run:
            p=self.m.plan(dict(op='uninstall',kind='desktop',id='trae',ref=str(x)))
            with self.assertRaises(PermissionError):self.m.apply(dict(ticket=p['ticket']))
            run.assert_not_called()

    def test_npm_fixed_package_and_prefix(self):
        self.put('Node/nodejs/node.exe')
        self.put('Node/nodejs/node_modules/npm/bin/npm-cli.js')
        self.put('AppData/Roaming/npm/node_modules/@anthropic-ai/claude-code/package.json',
                 json.dumps(dict(name='@anthropic-ai/claude-code')))
        cmd=self.put('AppData/Roaming/npm/claude.cmd','node_modules/@anthropic-ai/claude-code/cli.js')
        with patch.dict('os.environ',{'ProgramFiles':str(self.home/'Node')}):
            args=npm_package('claude',cmd,self.home)
            self.assertEqual(args[-1],'@anthropic-ai/claude-code')
            self.assertIn('--ignore-scripts',args)
            self.assertIsNone(npm_package('codex',cmd,self.home))
            self.assertIsNone(npm_package('claude',self.home/'fake.cmd',self.home))

    def test_trash_parent_rejected(self):
        for name in ('','..','.','../xyz'):
            with self.assertRaises(ValueError):self.a.history.purge(name)
