"""Artifact archive tests: the listing is read-only, deletion is a reversible move, secrets are skipped."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '.runtime'))
from agent_atlas.adapters import session
from agent_atlas.core import Atlas, describe_file, normalized


def fill(folder, files):
    folder.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return folder


class AssetTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.atlas = Atlas(self.root / 'data', self.root / 'home')
        self.atlas.start_scan = lambda: None
        self.atlas.sessions = {}
        self.atlas.workspaces = {}
        self.alpha = fill(self.root / 'alpha', {'shot.png': b'i' * 4096, 'notes.md': b'# hello', 'blob.bin': b'b' * 40})
        self.beta = fill(self.root / 'beta', {'clip.mp4': b'v' * 2048})
        self.add_workspace(self.alpha)
        self.add_workspace(self.beta)

    def tearDown(self):
        self.temp.cleanup()

    # ---- helpers ---------------------------------------------------------
    def add_workspace(self, folder):
        records = [describe_file(p, str(folder)) for p in sorted(folder.iterdir())]
        self.atlas.workspaces[normalized(folder)] = dict(files=records, limited=False, reason='')
        return records

    def add_session(self, sid, title, cwd='', linked=()):
        source, native = sid.split(':', 1)
        s = session(source, native, title, str(cwd), '')
        s.update(kind='codex', linked_files=[describe_file(p, str(cwd), evidence='会话附件') for p in linked])
        self.atlas.sessions[s['id']] = s
        return s

    def asset(self, name):
        for item in self.atlas.assets.index().values():
            if item['name'] == name:
                return item
        raise AssertionError(f'{name} missing from the asset index')

    # ---- listing ---------------------------------------------------------
    def test_list_returns_files_and_folders(self):
        data = self.atlas.assets.list()
        self.assertEqual(data['total'], 4)
        self.assertEqual(data['totals']['folders'], 2)
        self.assertEqual(sorted(f['name'] for f in data['files']),
                         ['blob.bin', 'clip.mp4', 'notes.md', 'shot.png'])
        self.assertEqual(data['kind_counts']['image'], 1)
        self.assertEqual(data['kind_counts']['video'], 1)
        self.assertEqual(sorted(x['name'] for x in data['folders']), ['alpha', 'beta'])
        self.assertIsNone(data['next_offset'])

    def test_folder_and_kind_filters(self):
        key = normalized(self.alpha)
        self.assertEqual(self.atlas.assets.list(folder=key)['total'], 3)
        self.assertEqual(self.atlas.assets.list(kind='image')['total'], 1)
        self.assertEqual(self.atlas.assets.list(kind='image')['files'][0]['name'], 'shot.png')
        self.assertEqual(self.atlas.assets.list(kind='image,video')['total'], 2)

    def test_sizes_and_paging(self):
        page = self.atlas.assets.list(limit=2)
        self.assertEqual(len(page['files']), 2)
        self.assertEqual(page['next_offset'], 2)
        rest = self.atlas.assets.list(offset=page['next_offset'], limit=2)
        self.assertEqual(len(rest['files']), 2)
        self.assertIsNone(rest['next_offset'])

    def test_sort_and_search(self):
        biggest = self.atlas.assets.list(sort='size', direction='desc')['files'][0]
        self.assertEqual(biggest['name'], 'shot.png')
        self.assertEqual(self.atlas.assets.list(sort='size', direction='asc')['files'][0]['name'], 'notes.md')
        order = [f['name'] for f in self.atlas.assets.list(sort='size', direction='desc')['files']]
        self.assertEqual(order, ['shot.png', 'clip.mp4', 'blob.bin', 'notes.md'])
        self.assertEqual(self.atlas.assets.list(q='clip')['total'], 1)
        self.assertEqual(self.atlas.assets.list(q='nothing-here')['total'], 0)

    def test_products_come_from_linked_files(self):
        self.add_session('codex:t1', '第一段对话', cwd=self.beta, linked=[self.alpha / 'notes.md'])
        files = self.atlas.assets.list(scope='product')['files']
        self.assertEqual([f['name'] for f in files], ['notes.md'])
        self.assertTrue(files[0]['product'])
        self.assertEqual(files[0]['evidence'], '会话附件')
        self.assertEqual(files[0]['owners'][0]['id'], 'codex:t1')
        self.assertEqual(len(self.atlas.assets.list(scope='workspace')['files']), 3)

    def test_shared_folder_counts_conversations(self):
        self.add_session('codex:t1', '第一段对话', cwd=self.alpha)
        self.add_session('codex:t2', '第二段对话', cwd=self.alpha)
        shot = self.asset('shot.png')
        self.assertEqual(shot['shared'], 2)
        self.assertEqual(len(shot['owners']), 2)
        self.assertEqual(shot['folder_name'], 'alpha')

    def test_sensitive_files_stay_listed_but_are_never_deleted(self):
        secret = self.alpha / '.env'
        secret.write_text('TOKEN=1', encoding='utf-8')
        self.add_workspace(self.alpha)
        plan = self.atlas.assets.plan([self.asset('.env')['id']])
        self.assertEqual(plan['totals']['files'], 0)
        self.assertEqual(plan['skipped'][0]['reason'], '敏感文件不参与删除')

    # ---- deletion --------------------------------------------------------
    def test_plan_is_read_only(self):
        shot = self.alpha / 'shot.png'
        plan = self.atlas.assets.plan([self.asset('shot.png')['id']])
        self.assertEqual(plan['totals']['files'], 1)
        self.assertEqual(plan['totals']['bytes'], 4096)
        self.assertTrue(shot.exists(), '预览计划不能动磁盘')

    def test_delete_moves_file_into_trash_and_forgets_it(self):
        shot = self.alpha / 'shot.png'
        result = self.atlas.assets.delete([self.asset('shot.png')['id']])
        self.assertTrue(result['ok'])
        self.assertEqual(result['moved'], 1)
        self.assertFalse(shot.exists(), 'the file leaves its original place')
        manifest_path = self.root / 'data' / 'trash' / result['trash'] / 'manifest.json'
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        self.assertEqual(manifest['kind'], 'assets')
        self.assertEqual(manifest['rows'], [])
        self.assertEqual(manifest['moves'][0]['tip'], '产物文件')
        self.assertNotIn('shot.png', [f['name'] for f in self.atlas.assets.index().values()])
        self.assertEqual(self.atlas.assets.list()['total'], 3)

    def test_undo_restores_a_deleted_asset(self):
        shot = self.alpha / 'shot.png'
        result = self.atlas.assets.delete([self.asset('shot.png')['id']])
        undo = self.atlas.history.undo(result['trash'])
        self.assertTrue(undo['ok'], undo.get('failures'))
        self.assertTrue(shot.exists(), 'undo puts the file back where it came from')
        self.assertEqual(shot.read_bytes(), b'i' * 4096)
        self.assertIn('shot.png', [f['name'] for f in self.atlas.assets.index().values()])

    def test_missing_files_are_skipped_instead_of_failing(self):
        gone = self.alpha / 'ghost.md'
        gone.write_text('x', encoding='utf-8')
        self.add_workspace(self.alpha)
        gone.unlink()
        plan = self.atlas.assets.plan([self.asset('ghost.md')['id']])
        self.assertEqual(plan['totals']['files'], 0)
        self.assertEqual(plan['skipped'][0]['reason'], '文件已移动或删除')
        with self.assertRaises(ValueError):
            self.atlas.assets.delete([self.asset('ghost.md')['id']])

    def test_delete_keeps_the_workspace_folder(self):
        self.atlas.assets.delete([self.asset('notes.md')['id']])
        self.assertTrue(self.alpha.is_dir(), 'deleting a file never removes its folder')
        self.assertTrue((self.alpha / 'shot.png').exists())


if __name__ == '__main__':
    unittest.main()
