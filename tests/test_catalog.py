import sys, tempfile, unittest, sqlite3
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'.runtime'))
from agent_atlas.skills import Skills
from agent_atlas.adapters import discover, transcript
from agent_atlas.core import Atlas
from agent_atlas.explain import explain
from agent_atlas.glossary import TERMS

class Discovery(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name)
        self.home=self.base/'home'
        self.home.mkdir()
        self.skills=Skills(self.base/'data',self.home)

    def put(self,path,text=''):
        target=self.home/path
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(text,'utf8')
        return target

    def test_manifest_uses_real_locations(self):
        self.put('.codex/skills/.system/imagegen/SKILL.md','builtin')
        self.put('.codex/plugins/cache/openai-curated-remote/gdrive/v1/skills/google-drive/SKILL.md','plugin')
        self.put('.codex/.tmp/demo/skills/not-installed/SKILL.md')
        self.put('.claude/skills/local/SKILL.md','---\ndescription: >\n  整理笔记和书签\n---')
        self.put('.agents/skills/orca-cli/SKILL.md')
        self.put('.workbuddy/plugins/marketplaces/test/skills/ignored/SKILL.md')
        self.put('.workbuddy-ai/skills/demo/SKILL.md')
        m=self.skills.manifest()
        rows={x['name']:x for x in m['skills']}
        self.assertEqual(set(rows),{'imagegen','google-drive','local','orca-cli','demo'})
        self.assertEqual(rows['imagegen']['cells']['codex']['origin'],'builtin')
        self.assertEqual(rows['google-drive']['cells']['codex']['origin'],'plugin')
        self.assertIn('安装者未知',rows['local']['cells']['claude']['note'])
        self.assertIn('整理笔记',rows['local']['meaning'])
        self.assertEqual(rows['orca-cli']['cells']['shared']['origin'],'shared')
        with self.assertRaises(PermissionError):
            self.skills.toggle(rows['imagegen']['id'],'codex',False)

    def test_two_runtimes_one_skill(self):
        self.put('AppData/Local/Programs/OpenAI/Codex/bin/codex.exe')
        self.put('AppData/Roaming/Codex/test')
        self.put('.codex/skills/demo/SKILL.md')
        m=self.skills.manifest()
        self.assertEqual({p['kind'] for p in m['programs'] if p['id']=='codex'},{'cli','desktop'})
        self.assertEqual(m['stats']['total'],1)

    def test_readonly_database(self):
        db=self.put('AppData/Local/hermes/state.db')
        c=sqlite3.connect(db)
        c.executescript("""create table sessions(id,title,cwd,started_at,last_activity_at,model,archived);
            insert into sessions values('1','demo','',1,2,'',0);
            create table messages(session_id,role,content,timestamp);
            insert into messages values('1','user','hello',1);""")
        c.close()
        record,=discover(self.home,'hermes')
        self.assertEqual(transcript(record)[0][0]['text'],'hello')
        a=Atlas(self.base/'data',self.home)
        a.sessions[record['id']]=record
        with self.assertRaises(PermissionError):
            a.history.execute([record['id']])
        self.assertTrue(db.is_file())

    def test_glossary(self):
        self.assertEqual(explain('example','这是测试技能的说明','')[0], '这是测试技能的说明。')
        for name in TERMS:
            summary,kind=explain(name,'','')
            self.assertRegex(summary,'[一-龥]')
            self.assertNotIn('无法判断',summary)
            self.assertLess(len(summary),50)
