"""Batch-deletion tests: the write channel must be reversible and never touch the workspace by accident."""
import contextlib
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '.runtime'))
from agent_atlas.adapters import session
from agent_atlas.core import Atlas, normalized, walk_workspace


def make_home(root):
    """A throwaway home with two codex-style threads and a shared workspace."""
    home = root / 'home'
    (home / '.codex' / 'skills').mkdir(parents=True)
    (home / '.codex' / 'sessions').mkdir(parents=True)
    db = home / '.codex' / 'state_1.sqlite'
    con = sqlite3.connect(db)
    con.execute('CREATE TABLE threads (id TEXT PRIMARY KEY, title TEXT, rollout_path TEXT, cwd TEXT)')
    con.execute('INSERT INTO threads VALUES (?,?,?,?)', ('t1', '第一段对话', str(home / '.codex' / 'sessions' / 'a.jsonl'), ''))
    con.execute('INSERT INTO threads VALUES (?,?,?,?)', ('t2', '第二段对话', str(home / '.codex' / 'sessions' / 'b.jsonl'), ''))
    con.commit()
    con.close()
    for name in ('a', 'b'):
        (home / '.codex' / 'sessions' / f'{name}.jsonl').write_text(
            '{"type":"session_meta","payload":{"id":"%s"}}\n' % name, encoding='utf-8')
    return home


def make_session(atlas, sid, title, cwd='', path='', **extra):
    """sid is the full index id, e.g. 'codex:t1'."""
    source, native = sid.split(':', 1)
    s = session(source, native, title, cwd, path)
    s.update(kind='codex', **extra)
    atlas.sessions[s['id']] = s
    return s


class DeleteTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.home = make_home(self.root)
        self.atlas = Atlas(self.root / 'data', self.home)
        self.atlas.workspaces = {}

    def tearDown(self):
        self.temp.cleanup()

    def rows(self, table='threads'):
        con = sqlite3.connect(self.home / '.codex' / 'state_1.sqlite')
        try:
            return [r[0] for r in con.execute(f'SELECT id FROM {table} ORDER BY id')]
        finally:
            con.close()

    def test_plan_lists_records_without_touching_disk(self):
        rollout = self.home / '.codex' / 'sessions' / 'a.jsonl'
        make_session(self.atlas, 'codex:t1', '第一段对话', path=str(rollout))
        plan = self.atlas.history.plan(['codex:t1'])
        self.assertEqual(plan['totals']['sessions'], 1)
        self.assertIn(str(rollout), [r['path'] for r in plan['records']])
        self.assertTrue(rollout.exists(), 'a plan must never modify the disk')
        self.assertEqual(self.rows(), ['t1', 't2'])

    def test_delete_moves_records_and_rows_into_trash(self):
        rollout = self.home / '.codex' / 'sessions' / 'a.jsonl'
        make_session(self.atlas, 'codex:t1', '第一段对话', path=str(rollout))
        result = self.atlas.history.execute(['codex:t1'])
        self.assertTrue(result['ok'])
        self.assertFalse(rollout.exists(), 'the rollout should leave its original place')
        self.assertNotIn('t1', self.rows(), 'the index row should be gone')
        self.assertIn('codex:t1', [x['id'] for x in json.loads(
            (self.root / 'data' / 'trash' / result['trash'] / 'manifest.json').read_text(encoding='utf-8'))['sessions']])
        self.assertTrue(any((self.root / 'data' / 'trash' / result['trash'] / 'payload').iterdir()))

    def test_undo_restores_files_and_database_rows(self):
        rollout = self.home / '.codex' / 'sessions' / 'a.jsonl'
        make_session(self.atlas, 'codex:t1', '第一段对话', path=str(rollout))
        result = self.atlas.history.execute(['codex:t1'])
        undo = self.atlas.history.undo(result['trash'])
        self.assertTrue(undo['ok'], undo['failures'])
        self.assertTrue(rollout.exists(), 'undo must put the record file back')
        self.assertEqual(self.rows(), ['t1', 't2'], 'undo must put the index row back')

    def test_workspace_is_kept_unless_explicitly_dropped(self):
        work = self.root / 'work'
        work.mkdir()
        (work / 'result.md').write_text('内容', encoding='utf-8')
        make_session(self.atlas, 'codex:t1', '第一段对话', cwd=str(work))
        self.atlas.workspaces[normalized(work)] = walk_workspace(work)
        result = self.atlas.history.execute(['codex:t1'])
        self.assertTrue(work.is_dir(), 'the workspace stays unless the caller asks to drop it')
        self.assertEqual(result['totals']['workspaces'], 0)

    def test_workspace_drop_requires_a_single_owner(self):
        work = self.root / 'shared'
        work.mkdir()
        (work / 'a.md').write_text('a', encoding='utf-8')
        make_session(self.atlas, 'codex:t1', '第一段对话', cwd=str(work))
        make_session(self.atlas, 'codex:t2', '第二段对话', cwd=str(work))
        plan = self.atlas.history.plan(['codex:t1'], drop_workspace=True)
        self.assertEqual(plan['totals']['workspaces'], 0, 'shared workspaces must not be deleted')
        self.assertTrue(any('共用' in x['reason'] for x in plan['skipped']))

    def test_workspace_drop_removes_a_single_owner_tree(self):
        work = self.root / 'solo'
        work.mkdir()
        (work / 'a.md').write_text('a', encoding='utf-8')
        make_session(self.atlas, 'codex:t1', '第一段对话', cwd=str(work))
        self.atlas.workspaces[normalized(work)] = walk_workspace(work)
        self.atlas.history.execute(['codex:t1'], drop_workspace=True)
        self.assertFalse(work.exists(), 'an exclusive workspace is removed when asked for')

    def test_products_are_removed_only_when_attributed(self):
        work = self.root / 'work'
        work.mkdir()
        made = work / 'made.md'
        made.write_text('生成物', encoding='utf-8')
        other = work / 'other.md'
        other.write_text('别人', encoding='utf-8')
        s = make_session(self.atlas, 'codex:t1', '第一段对话', cwd=str(work))
        files = walk_workspace(work)['files']
        for f in files:
            f['attributed'] = f['path'].endswith('made.md')
        self.atlas.sessions[s['id']]['linked_files'] = files
        self.atlas.workspaces[normalized(work)] = dict(files=files, limited=False, reason='')
        self.atlas.history.execute(['codex:t1'], drop_products=True)
        self.assertFalse(made.exists(), 'an attributed product goes with its conversation')
        self.assertTrue(other.exists(), 'an unattributed file is not a product')

    def test_secrets_are_never_deleted(self):
        secret = self.home / '.codex' / 'sessions' / '.env'
        secret.write_text('TOKEN=1', encoding='utf-8')
        make_session(self.atlas, 'codex:t1', '第一段对话', path=str(secret))
        plan = self.atlas.history.plan(['codex:t1'])
        self.assertTrue(secret.exists())
        self.assertNotIn(str(secret), [r['path'] for r in plan['records']])
        self.assertTrue(any('敏感' in x['reason'] for x in plan['skipped']))

    def test_purge_removes_the_trash_entry(self):
        rollout = self.home / '.codex' / 'sessions' / 'a.jsonl'
        make_session(self.atlas, 'codex:t1', '第一段对话', path=str(rollout))
        result = self.atlas.history.execute(['codex:t1'])
        self.atlas.history.purge(result['trash'])
        self.assertFalse((self.root / 'data' / 'trash' / result['trash']).exists())
        self.assertEqual(self.atlas.history.trashed(), [])

    def test_unknown_ids_raise_instead_of_deleting_nothing(self):
        with self.assertRaises(ValueError):
            self.atlas.history.execute(['codex:missing'])
        self.assertEqual(self.rows(), ['t1', 't2'])

    def test_every_write_is_audited(self):
        make_session(self.atlas, 'codex:t1', '第一段对话')
        self.atlas.history.execute(['codex:t1'])
        events = self.atlas.history.read_audit()
        self.assertEqual(events[0]['action'], 'delete')
        self.assertEqual(events[0]['target'], 'codex:t1')


class OverviewFilterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.home = make_home(self.root)
        self.atlas = Atlas(self.root / 'data', self.home)
        for sid, title, updated, cwd, extra in [
                ('codex:a', 'Alpha', 300, '', {}),
                ('codex:b', 'beta', 200, str(self.root), {}),
                ('codex:c', 'Gamma', 100, '', {'subagent': True}),
                ('codex:d', 'delta', 50, '', {'archived': True})]:
            s = session('codex', sid.split(':')[1], title, cwd)
            s.update(kind='codex', updated=updated, **extra)
            self.atlas.sessions[s['id']] = s

    def tearDown(self):
        self.temp.cleanup()

    def titles(self, **kw):
        return [s['title'] for s in self.atlas.overview(**kw)['sessions']]

    def test_default_order_is_still_newest_first(self):
        self.assertEqual(self.titles(), ['Alpha', 'beta', 'Gamma', 'delta'])

    def test_sort_by_title_and_direction(self):
        self.assertEqual(self.titles(sort='title', direction='asc'), ['Alpha', 'beta', 'delta', 'Gamma'])
        self.assertEqual(self.titles(sort='title', direction='desc'), ['Gamma', 'delta', 'beta', 'Alpha'])

    def test_sort_by_updated_ascending(self):
        self.assertEqual(self.titles(sort='updated', direction='asc'), ['delta', 'Gamma', 'beta', 'Alpha'])

    def test_time_window_filters(self):
        self.assertEqual(self.titles(after=150), ['Alpha', 'beta'])
        self.assertEqual(self.titles(before=150), ['Gamma', 'delta'])

    def test_has_flags_filter(self):
        self.assertEqual(self.titles(has='subagent'), ['Gamma'])
        self.assertEqual(self.titles(has='archived'), ['delta'])
        self.assertEqual(self.titles(has='workspace'), ['beta'])

    def test_existing_scope_behaviour_is_unchanged(self):
        self.assertEqual(self.titles(scope='main'), ['Alpha', 'beta', 'delta'])
        self.assertEqual(self.titles(scope='active'), ['Alpha', 'beta', 'Gamma'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
