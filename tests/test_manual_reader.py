import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent_atlas.core import Atlas
from agent_atlas.adapters import session


class ManualReader(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name) / 'data'
        self.home = Path(tmp.name) / 'home'
        self.home.mkdir()
        self.app = Atlas(self.data, self.home)

    def test_cold_then_cached(self):
        self.assertFalse(self.app.skills.manifest(False)['stats']['scanned_at'])
        path = self.home / '.codex/skills/example'
        path.mkdir(parents=True)
        (path / 'SKILL.md').write_text('---\nname: example\ndescription: Example\n---\nTest')
        with patch('agent_atlas.skills.inventory', return_value=([], {})):
            self.app.skills.scan()
        self.app.last_scan = 1234
        self.app.save_index()
        with patch('agent_atlas.skills.inventory', side_effect=AssertionError), patch.object(Atlas,'start_scan',side_effect=AssertionError):
            app = Atlas(self.data, self.home)
            self.assertEqual(app.last_scan, 1234)
            self.assertIn('example', [s['name'] for s in app.skills.manifest(False)['skills']])

    def test_cross_page_questions_ignore_tools(self):
        f = self.home / 'chat.json'
        messages = [{'role':'user', 'content':[{'type':'tool_result','content':'tool'}]},
                    {'role':'user','content':'<turn_aborted>interrupted</turn_aborted>'}]
        for n in range(120):
            messages += [dict(role='user', content=f'question {n}'), dict(role='assistant', content='ok')]
        f.write_text(json.dumps(dict(messages=messages)))
        s = session('imported', 'test', path=f)
        s['kind'] = 'generic_json'
        self.app.sessions[s['id']] = s
        page = self.app.detail(s['id'], 200)
        self.assertEqual(len(page['questions']), 120)
        self.assertEqual(page['questions'][-1]['index'], 240)
        self.assertEqual(page['messages'][40]['text'], 'question 119')
