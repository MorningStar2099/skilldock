import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '.runtime'))
from agent_atlas.core import Atlas, normalized
from agent_atlas.adapters import session


class DesktopFeatures(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.atlas = Atlas(self.root / 'data', self.root / 'home')

    def test_create_and_duplicate(self):
        skills = self.atlas.skills
        result = skills.create('demo-kit', 'codex', '演示工具', '说明')
        doc = Path(result['path']) / 'SKILL.md'
        self.assertIn('演示工具', doc.read_text(encoding='utf8'))
        self.assertEqual(skills.manifest()['skills'][0]['name'], 'demo-kit')
        with self.assertRaises(ValueError):
            skills.create('demo-kit', 'codex', '覆盖', '不应成功')
        self.assertNotIn('覆盖', doc.read_text(encoding='utf8'))

    def test_invalid_or_disabled_create(self):
        skills = self.atlas.skills
        for name in ('../escape', '', 'a--b', 'a' * 65):
            with self.assertRaises(ValueError):
                skills.create(name, 'codex', 'demo', 'body')
        skills.set_write(False)
        with self.assertRaises(PermissionError):
            skills.create('test-kit', 'codex', 'demo', 'body')

    def test_export_whole_conversation(self):
        from unittest.mock import patch
        record = dict(session={'title': '对话'}, note='', messages=[dict(role='user', text=str(i)) for i in range(205)])
        with patch.object(self.atlas, 'detail', return_value=record) as detail:
            path = self.atlas.export_markdown('sample')
            self.assertGreater(detail.call_args.kwargs['limit'], 204)
            self.assertIn('204', path.read_text(encoding='utf8'))
            self.assertEqual(path.parent, self.root / 'data' / 'exports')

    def test_workspace_groups(self):
        for i in range(3):
            s = session('demo', str(i), cwd=str(self.root))
            s['updated'] = i
            self.atlas.sessions[s['id']] = s
        self.atlas.workspaces[normalized(self.root)] = dict(files=[{}], limited=True)
        row, = self.atlas.workspace_summary()['items']
        self.assertEqual((row['sessions'], row['files'], row['updated']), (3, 1, 2))
        self.assertTrue(row['limited'])
