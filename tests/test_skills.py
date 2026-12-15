"""Tests for the skill matrix: discovery, the write channel, snapshots, conflicts."""
import json
import os
import tempfile
import unittest
from pathlib import Path

from agent_atlas.skills import Skills

FRONT = '---\nname: {name}\ndescription: {desc}\n---\n\n# {name}\n\n{body}\n'


def make_skill(parent, name, body='正文内容。', desc=None):
    """Create <parent>/<name>/SKILL.md and return the directory."""
    folder = Path(parent) / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / 'SKILL.md').write_text(
        FRONT.format(name=name, desc=desc or f'{name} 的说明', body=body), encoding='utf-8')
    return folder


class SkillTests(unittest.TestCase):
    """Each test owns a fake home and a fake data directory."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.home = self.root / 'home'
        self.data = self.root / 'data'
        self.data.mkdir()
        self.skills = Skills(self.data, self.home)
        self.codex = self.home / '.codex' / 'skills'
        self.claude = self.home / '.claude' / 'skills'
        self.codex.mkdir(parents=True)
        self.claude.mkdir(parents=True)

    def tearDown(self):
        self._tmp.cleanup()

    # ---- helpers --------------------------------------------------------
    def scan(self):
        return self.skills.scan()

    def row(self, name):
        for item in self.skills.manifest()['skills']:
            if item['name'] == name:
                return item
        raise AssertionError(f'没有找到 skill：{name}')

    def audit(self):
        return self.skills.store.read_audit(200)

    # ---- discovery ------------------------------------------------------
    def test_scan_counts_agents_and_cells(self):
        make_skill(self.codex, 'alpha')
        make_skill(self.codex, 'beta')
        make_skill(self.claude, 'alpha')
        result = self.scan()
        self.assertEqual(result['skills'], 2, '同名 skill 应合并成一行')
        alpha = self.row('alpha')
        self.assertEqual(alpha['enabled_count'], 2)
        self.assertEqual(sorted(alpha['origins']), ['claude', 'codex'])
        self.assertEqual(self.row('beta')['enabled_count'], 1)
        self.assertEqual(self.row('beta')['cells']['claude']['state'], 'missing')

    def test_scan_ignores_folders_without_skill_md(self):
        (self.codex / 'empty').mkdir()
        (self.codex / 'notes').mkdir()
        (self.codex / 'notes' / 'readme.md').write_text('hi', encoding='utf-8')
        self.assertEqual(self.scan()['skills'], 0)

    def test_scan_reads_frontmatter(self):
        make_skill(self.codex, 'gamma', desc='把长文档切成小块')
        row = self.row('gamma')
        self.assertEqual(row['description'], '把长文档切成小块')
        self.assertEqual(row['has_frontmatter'], 1)

    # ---- disable / enable ----------------------------------------------
    def test_toggle_roundtrip_really_moves_the_folder(self):
        folder = make_skill(self.codex, 'alpha')
        self.scan()
        skill_id = self.row('alpha')['id']

        off = self.skills.toggle(skill_id, 'codex', False)
        self.assertFalse(off['noop'])
        self.assertFalse(folder.exists(), '禁用后原目录应该不在了')
        stored = self.data / 'skills-store' / 'codex' / 'alpha'
        self.assertTrue((stored / 'SKILL.md').is_file(), 'SKILL.md 必须移动到暂存区，而不是删除')
        self.assertEqual(self.row('alpha')['cells']['codex']['state'], 'disabled')

        on = self.skills.toggle(skill_id, 'codex', True)
        self.assertFalse(on['noop'])
        self.assertTrue((folder / 'SKILL.md').is_file(), '启用后应该回到原位')
        self.assertFalse(stored.exists())
        self.assertEqual(self.row('alpha')['cells']['codex']['state'], 'enabled')

    def test_toggle_is_idempotent(self):
        make_skill(self.codex, 'alpha')
        self.scan()
        skill_id = self.row('alpha')['id']
        self.skills.toggle(skill_id, 'codex', False)
        again = self.skills.toggle(skill_id, 'codex', False)
        self.assertTrue(again['noop'], '重复禁用应当什么都不做')
        self.skills.toggle(skill_id, 'codex', True)
        twice = self.skills.toggle(skill_id, 'codex', True)
        self.assertTrue(twice['noop'], '重复启用应当什么都不做')
        self.assertEqual(self.scan()['links'], 1)

    def test_write_switch_blocks_every_write(self):
        make_skill(self.codex, 'alpha')
        self.scan()
        skill_id = self.row('alpha')['id']
        self.skills.set_write(False)
        with self.assertRaises(PermissionError):
            self.skills.toggle(skill_id, 'codex', False)
        self.skills.set_write(True)
        self.assertFalse(self.skills.toggle(skill_id, 'codex', False)['noop'])

    # ---- whitelist ------------------------------------------------------
    def test_write_outside_whitelist_is_refused_and_audited(self):
        outside = self.root / 'elsewhere' / 'skills'
        make_skill(outside, 'alpha')
        self.skills.add_root(outside)          # discovered + whitelisted
        skill_id = self.row('alpha')['id']
        # Revoke the whitelist entry but keep the in-memory inventory.
        self.skills.store.save_settings(extra_roots=[])
        before = len(self.audit())
        with self.assertRaises(PermissionError):
            self.skills.toggle(skill_id, 'custom', False)
        events = self.audit()
        self.assertGreater(len(events), before, '拒绝写操作必须留下审计记录')
        refused = [e for e in events if e['result'] == 'refused']
        self.assertTrue(refused, '审计里要有 refused')
        self.assertTrue((outside / 'alpha' / 'SKILL.md').is_file(), '被拒绝时不能动磁盘')

    def test_audit_records_every_write(self):
        make_skill(self.codex, 'alpha')
        self.scan()
        self.skills.toggle(self.row('alpha')['id'], 'codex', False)
        actions = [e['action'] for e in self.audit()]
        self.assertIn('disable', actions)
        self.assertEqual(self.audit()[0]['result'], 'ok')

    # ---- snapshots ------------------------------------------------------
    def test_snapshot_restore_undoes_a_disable(self):
        folder = make_skill(self.codex, 'alpha')
        self.scan()
        result = self.skills.toggle(self.row('alpha')['id'], 'codex', False)
        snapshot = result['snapshot']
        self.assertTrue(snapshot)
        manifest = self.data / 'skill-snapshots' / snapshot / 'manifest.json'
        self.assertTrue(manifest.is_file(), '写操作前必须留 manifest.json')
        self.assertTrue((self.data / 'skill-snapshots' / snapshot / 'files').is_dir(),
                        '快照要真的拷贝文件')

        self.skills.decide(snapshot, keep=False)      # undo
        self.assertTrue((folder / 'SKILL.md').is_file(), '撤销后目录应该回来')
        self.assertFalse((self.data / 'skills-store' / 'codex' / 'alpha').exists())

    # ---- conflicts ------------------------------------------------------
    def test_conflict_detects_different_content_only(self):
        make_skill(self.codex, 'same', body='完全一样的正文')
        make_skill(self.claude, 'same', body='完全一样的正文')
        make_skill(self.codex, 'diff', body='第一版')
        make_skill(self.claude, 'diff', body='第二版，改了不少')
        self.scan()
        self.assertFalse(self.row('same')['conflict'], '内容相同就不算冲突')
        conflict = self.row('diff')['conflict']
        self.assertTrue(conflict, '同名不同内容必须标成冲突')
        self.assertEqual(conflict['variants'], 2)

    def test_conflict_pair_returns_a_line_diff(self):
        make_skill(self.codex, 'diff', body='第一版')
        make_skill(self.claude, 'diff', body='第二版，改了不少')
        self.scan()
        pair = self.skills.conflict_pair(self.row('diff')['id'])
        self.assertNotEqual(pair['left']['hash'], pair['right']['hash'])
        self.assertEqual(len(pair['left']['hash']), 64)
        kinds = {row['kind'] for row in pair['rows']}
        self.assertTrue(kinds & {'replace', 'insert', 'delete'}, '删改行要能被 diff 标出来')
        self.assertTrue(any(row['kind'] == 'same' for row in pair['rows']), '未变行要保留')
        self.assertEqual(pair['rows'][0]['left'] is None, pair['rows'][0]['right'] is None)

    # ---- distribute -----------------------------------------------------
    def test_distribute_copies_to_a_missing_agent(self):
        make_skill(self.codex, 'alpha')
        self.scan()
        result = self.skills.distribute(self.row('alpha')['id'], ['claude'], 'copy')
        self.assertEqual(result['copied'], ['claude'])
        copied = self.claude / 'alpha' / 'SKILL.md'
        self.assertTrue(copied.is_file(), '分发要在目标 Agent 目录里真的生成副本')
        row = self.row('alpha')
        self.assertEqual(row['cells']['claude']['state'], 'enabled')
        self.assertEqual(row['cells']['claude']['kind'], 'copy', '分发出来的副本要标成 copy，不能冒充原生目录')
        links = [e for e in self.audit() if e['action'] == 'distribute']
        self.assertEqual(links[0]['result'], 'ok')

    # ---- settings + persistence ----------------------------------------
    def test_settings_survive_a_restart(self):
        make_skill(self.codex, 'alpha')
        self.skills.set_write(False)
        fresh = Skills(self.data, self.home)
        self.assertFalse(fresh.public_settings()['write_enabled'])
        self.assertEqual(json.loads((self.data / 'settings.json').read_text(encoding='utf-8'))['write_enabled'],
                         False)

    def test_manifest_persists_into_index_sqlite(self):
        import contextlib
        import sqlite3
        make_skill(self.codex, 'alpha')
        self.scan()
        with contextlib.closing(sqlite3.connect(self.data / 'index.sqlite')) as con:
            rows = con.execute('SELECT name, origin FROM skills').fetchall()
            links = con.execute('SELECT agent, link_kind, state FROM skill_links').fetchall()
        self.assertEqual(rows, [('alpha', 'codex')])
        self.assertEqual(links, [('codex', 'native', 'enabled')])


if __name__ == '__main__':
    unittest.main(verbosity=2)
