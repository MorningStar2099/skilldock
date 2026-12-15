"""Skill discovery and the controlled write channel.

Read paths scan the whitelisted agent skill folders and normalise them into
one skill inventory plus an Agent x Skill relation table. Every write goes
through this module: resolve, whitelist-check, snapshot, move, audit, undo.

Nothing here deletes a SKILL.md. Disabling moves a directory into
data/skills-store/, enabling moves it back.
"""
from __future__ import annotations

import contextlib
import difflib
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

SKIP_DIRS = {'node_modules', '.git', '__pycache__', '.venv', 'venv', 'site-packages',
             '.cache', '.next', 'dist', 'build', '.idea', '.pytest_cache', '.dsh-market'}
MAX_DEPTH = 2
FULL_TEXT_LIMIT = 256 * 1024
AUDIT_LIMIT = 2000
SNAPSHOT_KEEP = 20

# Agent definitions: key, label, colour, one or more glob roots ("*" expands one
# path level). Order drives the matrix column order.
AGENTS = [
    dict(id='claude', label='Claude Code', color='#b06a4e', origin='claude-code',
         roots=['~/.claude/skills/*']),
    dict(id='codex', label='Codex', color='#1b8b71', origin='codex',
         roots=['~/.codex/skills/*']),
    dict(id='dsh', label='DeepSeek Harness', color='#5368dc', origin='dsh',
         roots=['~/.dsh/skills/*', '~/.dsh/profiles/*/skills/*']),
    dict(id='gemini', label='Gemini CLI', color='#447cca', origin='gemini',
         roots=['~/.gemini/skills/*']),
    dict(id='workbuddy', label='WorkBuddy', color='#dd8942', origin='workbuddy',
         roots=['~/.workbuddy/skills/*']),
    dict(id='custom', label='自定义目录', color='#6b8291', origin='generic',
         roots=['~/.config/agent-atlas/skills/*']),
]
from .catalog import extend, inventory, NAMES
from .explain import explain, provenance
extend(AGENTS)
AGENT_IDS = [a['id'] for a in AGENTS]
AGENT_BY_ID = {a['id']: a for a in AGENTS}

# Only these trees may ever be written to (after realpath expansion).
DEFAULT_ALLOWED_ROOTS = [
    '~/.claude/skills',
    '~/.codex/skills',
    '~/.dsh/skills',
    '~/.gemini/skills',
    '~/.workbuddy/skills',
    '~/.config/agent-atlas/skills',
]


def _norm(path):
    """Case-folded, symlink-resolved path for every security decision."""
    return os.path.normcase(os.path.realpath(str(path)))


def _sha1(text):
    return hashlib.sha1(str(text).encode('utf-8')).hexdigest()


def _row_id(name):
    """Stable matrix-row id: the skill name, not the path (a path moves on disable)."""
    return _sha1('row:' + str(name).lower())


def _hash_file(path):
    try:
        digest=hashlib.sha256()
        with Path(path).open('rb') as stream:
            for chunk in iter(lambda:stream.read(262144),b''):digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return ''


def _within(child, parent):
    child, parent = _norm(child), _norm(parent)
    return child == parent or child.startswith(parent + os.sep)


def parse_frontmatter(text):
    """Minimal frontmatter reader: only `name` and `description`."""
    data = {'name': '', 'description': ''}
    if not text.startswith('---'):
        return data, False
    end = text.find('\n---', 3)
    if end < 0:
        return data, False
    block = text[3:end]
    has = False
    lines=block.splitlines()
    for index,line in enumerate(lines):
        match = re.match(r'^\s{0,2}(name|description)\s*:\s*(.*)$', line, re.I)
        if not match:
            continue
        key, value = match.group(1).lower(), match.group(2).strip()
        if value[:1] in ('>', '|'):
            more=[]
            for continuation in lines[index+1:]:
                if continuation and not continuation[0].isspace():break
                more.append(continuation.strip())
            value=' '.join(more)
        elif len(value) > 1 and value[0] == value[-1] and value[0] in '"\'':
            value = value[1:-1]
        data[key] = value.strip()
        has = True
    return data, has


def read_skill_text(directory):
    """Locate SKILL.md case-insensitively and return (path, text)."""
    directory = Path(directory)
    try:
        names = os.listdir(directory)
    except OSError:
        return None, ''
    for name in names:
        if name.lower() == 'skill.md' and Path(directory, name).is_file():
            p = Path(directory, name)
            try:
                with p.open('rb') as stream:raw = stream.read(FULL_TEXT_LIMIT + 1)
                return p, raw.decode('utf-8-sig', errors='replace')
            except OSError:
                return p, ''
    return None, ''


def _dir_stats(directory):
    total, newest = 0, 0.0
    for base, dirs, names in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in names:
            try:
                info = os.stat(os.path.join(base, name))
            except OSError:
                continue
            total += info.st_size
            newest = max(newest, info.st_mtime)
    return total, int(newest)


def _link_kind(leaf):
    p = Path(leaf)
    try:
        if p.is_symlink() or os.path.islink(p):
            return 'symlink'
        if os.name == 'nt' and hasattr(p, 'is_junction') and p.is_junction():
            return 'symlink'
        # Windows junctions are reparse points; treat them as links too.
        if os.name == 'nt' and (os.stat(p, follow_symlinks=False).st_file_attributes & 0x400):
            return 'symlink'
    except (OSError, AttributeError):
        pass
    return 'native'


class Store:
    """data/ layout owner: skills-store, skill-snapshots, audit log, settings."""

    def __init__(self, data_dir, home=None):
        self.data_dir = Path(data_dir)
        self.home = Path(home or Path.home())
        self.store_dir = self.data_dir / 'skills-store'
        self.snapshot_dir = self.data_dir / 'skill-snapshots'
        self.audit_path = self.data_dir / 'skill-audit.jsonl'
        self.settings_path = self.data_dir / 'settings.json'
        self.copies_path = self.data_dir / 'skill-copies.json'
        for d in (self.store_dir, self.snapshot_dir):
            d.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    # ---- distributed copies ---------------------------------------------
    def copies(self):
        """dest(normalised) -> {agent, source, time}: folders we copied, not native ones."""
        try:
            data = json.loads(self.copies_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def add_copy(self, dest, source, agent):
        with self.lock:
            data = self.copies()
            data[_norm(dest)] = dict(agent=agent, source=str(source), time=int(time.time()))
            try:
                self.copies_path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                            encoding='utf-8')
            except OSError:
                pass
            return data

    def drop_copy(self, dest):
        with self.lock:
            data = self.copies()
            if data.pop(_norm(dest), None) is not None:
                try:
                    self.copies_path.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                                                encoding='utf-8')
                except OSError:
                    pass
            return data

    # ---- settings -------------------------------------------------------
    def settings(self):
        cfg = {}
        try:
            cfg = json.loads(self.settings_path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            cfg = {}
        roots = cfg.get('allowed_roots') or list(DEFAULT_ALLOWED_ROOTS)
        extra = cfg.get('extra_roots') or []
        return dict(write_enabled=bool(cfg.get('write_enabled', True)),
                    onboarding_done=bool(cfg.get('onboarding_done', False)),
                    allowed_roots=roots, extra_roots=extra)

    def save_settings(self, **changes):
        cfg = self.settings()
        cfg.update({k: v for k, v in changes.items() if v is not None})
        self.settings_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding='utf-8')
        return cfg

    def allowed_roots(self):
        cfg = self.settings()
        out = []
        for raw in cfg['allowed_roots'] + cfg['extra_roots']:
            if not str(raw).strip():
                continue
            out.append(Path(str(raw).replace('~', str(self.home))))
        return out

    def expand(self, pattern):
        """Expand a root pattern against this store's home, never the process home."""
        return os.path.expanduser(str(pattern).replace('~', str(self.home)))

    # ---- audit ----------------------------------------------------------
    def audit(self, action, target='', result='ok', detail=''):
        line = json.dumps(dict(time=int(time.time()), action=action, target=str(target),
                               result=result, detail=detail), ensure_ascii=False)
        with self.lock:
            try:
                with self.audit_path.open('a', encoding='utf-8') as f:
                    f.write(line + '\n')
                self._trim_audit()
            except OSError:
                pass

    def _trim_audit(self):
        try:
            if self.audit_path.stat().st_size < 120_000:
                return
            lines = self.audit_path.read_text(encoding='utf-8', errors='replace').splitlines()
            if len(lines) > AUDIT_LIMIT:
                self.audit_path.write_text('\n'.join(lines[-AUDIT_LIMIT:]) + '\n', encoding='utf-8')
        except OSError:
            pass

    def read_audit(self, limit=80):
        try:
            lines = self.audit_path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            return []
        out = []
        for line in reversed(lines[-max(1, min(limit, 500)):]):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    # ---- snapshots ------------------------------------------------------
    def snapshot(self, action, moves):
        """Record intended moves and copy every source that still exists."""
        stamp = time.strftime('%Y%m%d-%H%M%S')
        name = f'{stamp}-{action}'
        root = self.snapshot_dir / name
        suffix = 1
        while root.exists():
            suffix += 1
            root = self.snapshot_dir / f'{name}-{suffix}'
        (root / 'files').mkdir(parents=True, exist_ok=True)
        manifest = dict(id=root.name, action=action, created=int(time.time()), moves=[], files=[])
        for index, move in enumerate(moves):
            manifest['moves'].append(dict(src=str(move['src']), dst=str(move['dst'])))
            source = Path(move['src'])
            if not source.exists():
                continue
            target = root / 'files' / f'{index:02d}'
            try:
                if source.is_dir():
                    shutil.copytree(source, target, symlinks=True,
                                    ignore=shutil.ignore_patterns(*SKIP_DIRS))
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
                manifest['files'].append(dict(index=index, path=str(target)))
            except (OSError, shutil.Error):
                continue
        (root / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        self._trim_snapshots()
        return manifest

    def _trim_snapshots(self):
        try:
            dirs = sorted([p for p in self.snapshot_dir.iterdir() if p.is_dir()],
                          key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            return
        for old in dirs[SNAPSHOT_KEEP:]:
            shutil.rmtree(old, ignore_errors=True)

    def snapshots(self):
        out = []
        try:
            dirs = sorted([p for p in self.snapshot_dir.iterdir() if p.is_dir()],
                          key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            return out
        for d in dirs[:SNAPSHOT_KEEP]:
            manifest = {}
            try:
                manifest = json.loads((d / 'manifest.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                manifest = dict(id=d.name, action='?', created=int(d.stat().st_mtime), moves=[])
            manifest['id'] = d.name
            manifest['moves'] = manifest.get('moves', [])
            out.append(manifest)
        return out

    def restore(self, snapshot_id):
        root = self.snapshot_dir / os.path.basename(snapshot_id)
        if not root.is_dir():
            raise ValueError('快照不存在')
        try:
            manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raise ValueError('快照清单损坏')
        moves = manifest.get('moves', [])
        if not moves:
            raise ValueError('该快照没有记录任何移动')
        restored = []
        # Undo in reverse order so nested moves unwind cleanly.
        for move in reversed(moves):
            src, dst = Path(move['src']), Path(move['dst'])
            if not _within(src, self.store_dir.parent) and not any(_within(src, r) for r in self.allowed_roots()):
                continue
            if src.exists():
                continue
            if not dst.exists():
                continue
            if dst.is_dir() and not _within(dst, self.store_dir) and not any(_within(dst, r) for r in self.allowed_roots()):
                continue
            try:
                src.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(dst), str(src))
                restored.append(str(src))
            except (OSError, shutil.Error):
                continue
        self.audit('restore', snapshot_id, 'ok' if restored else 'noop', f'{len(restored)} 项')
        return restored


def protect_managed(skills):
    # Reclassify cached inventories too, without starting a full scan on login.
    clouds={}
    for record in skills.values():
        for key in ('qwen','qwenwork'):
            cell=record['cells'].get(key)
            if not cell or cell.get('state')!='enabled':continue
            folder=Path(cell['path'])
            if key=='qwenwork':
                if 'computer-use' in folder.parts:
                    cell.update(origin='builtin',note='千问工作自带',readonly=True)
                continue
            root=folder.parent
            if root not in clouds:
                index=root/'.cloud-skills.json'
                try:
                    data=json.loads(index.read_text('utf-8-sig'))['skills']
                    clouds[root]={Path(str(v.get(k,''))).name.casefold() for v in data.values() for k in ('slug','localPath')}
                except (OSError,ValueError,TypeError,KeyError,AttributeError):
                    clouds[root]=None if index.exists() else set()
            names=clouds[root]
            if names is None or folder.name.casefold() in names:
                cell.update(origin='plugin',note='千问云端同步管理' if names is not None else '千问同步清单无法核对，已保护',readonly=True)

def local_record(record):
    if record.get('store_key'):return True
    return any(v.get('origin') in ('user','copy','local','discovered') for v in record.get('cells',{}).values())

class Skills:
    """Discovery + matrix state + the only write channel for skill folders."""

    def __init__(self, data_dir, home=None):
        self.home = Path(home or Path.home())
        self.data_dir = Path(data_dir)
        self.store = Store(self.data_dir, home)
        self.lock = threading.RLock()
        self.extra = {}
        self.programs = []
        self.scan_lock = threading.Lock()
        self.skills = {}
        self.links = {}
        self.scanned_at = 0
        self.scan_ms = 0
        self.error = ''

        self.cache = self.data_dir / 'inventory-v1.json'
        self.cached_roots = {}
        try:
            data = json.loads(self.cache.read_text('utf8'))
            if data['home'] == str(self.home):
                roots = data['roots']
                extra = {k: [Path(x) for x in paths] for k, paths in data['extra'].items()}
                self.skills, self.links, self.programs = data['skills'], data['links'], data['programs']
                self.scanned_at, self.scan_ms = data['scanned_at'], data['scan_ms']
                self.extra, self.cached_roots = extra, roots
                protect_managed(self.skills)
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass

    def _save_inventory(self):
        self.cached_roots = {a['id']: [str(x) for x in self.roots_for(a['id'])] for a in AGENTS}
        data = dict(home=str(self.home), roots=self.cached_roots, extra=self.extra, skills=self.skills,
                    links=self.links, programs=self.programs, scanned_at=self.scanned_at, scan_ms=self.scan_ms)
        tmp = self.cache.with_suffix('.tmp')
        tmp.write_text(json.dumps(data, default=str, ensure_ascii=False), encoding='utf8')
        tmp.replace(self.cache)

    # ---- paths ----------------------------------------------------------
    def roots_for(self, agent_id):
        """Base directories to scan — the parents of the skill folders."""
        agent = AGENT_BY_ID.get(agent_id)
        if not agent:
            return []
        out = []
        for pattern in agent['roots']:
            base = pattern[:-2] if pattern.endswith('/*') else pattern
            raw = self.store.expand(base)
            if '*' in raw:
                for hit in sorted(glob.glob(raw)):
                    if Path(hit).is_dir():
                        out.append(Path(hit))
            else:
                out.append(Path(raw))
        if agent_id == 'custom':
            for extra in self.store.settings()['extra_roots']:
                if not str(extra).strip():
                    continue
                candidate = Path(self.store.expand(extra))
                if candidate.is_dir():
                    out.append(candidate)
        out.extend(self.extra.get(agent_id, []))
        seen, unique = set(), []
        for path in out:
            key = os.path.normcase(str(path))
            if key not in seen:
                seen.add(key)
                unique.append(path)
        return unique

    def scan(self):
        with self.scan_lock:
            return self._scan_once()

    def _scan_once(self,discovered=None):
        started = time.monotonic()
        self.programs, self.extra = inventory(self.home)
        self._paths_seen=set()
        skills, links = {}, []
        copies = self.store.copies()
        for agent in AGENTS:
            for root in self.roots_for(agent['id']):
                if not os.path.isdir(root):continue
                direct = (Path(root)/'SKILL.md').is_file()
                for found in ([Path(root)] if direct and root in self.extra.get(agent['id'], []) else self._walk(Path(root), 0)):
                    key = _norm(found)
                    if (key,agent['id']) in self._paths_seen:continue
                    self._paths_seen.add((key,agent['id']))
                    record = skills.get(key) or self._describe(found, agent['id'])
                    known = skills.get(key)
                    if known:
                        if agent['id'] in known['origins']:continue
                        known['origins'].append(agent['id'])
                    else:
                        record['origins'] = [agent['id']]
                        skills[key] = record
                    links.append(dict(skill_key=key, agent=agent['id'], path=str(found),
                                      kind='copy' if key in copies else _link_kind(found),
                                      hash=record['content_hash']))
        from .discovery import append_records,saved_paths
        append_records(self,skills,links,saved_paths(self) if discovered is None else discovered)
        # Disabled skills live in the store; they still belong to an agent.
        for item in self._stored():
            record = self._describe(item['path'], item['agent'])
            key = _norm(item['path'])
            record['origins'] = [item['agent']]
            record['store_key'] = key
            skills[key] = record
        self._attach_links(skills, links)
        protect_managed(skills)
        conflicts = self._conflicts(skills)
        with self.lock:
            self.skills, self.links = skills, links
            self.scanned_at = int(time.time())
            self.scan_ms = int((time.monotonic() - started) * 1000)
            self.error = ''
            try:
                self._save_inventory()
            except OSError as e:
                self.error = f'无法保存技能索引：{e}'
        self._persist(skills)
        return dict(skills=len(self._rows()), links=len(links), conflicts=len(conflicts),
                    ms=self.scan_ms)

    def _walk(self, root, depth):
        """Yield skill directories (containing SKILL.md) under a whitelisted root."""
        root = Path(root)
        if not root.is_dir():
            return
        try:
            entries = sorted(os.scandir(root), key=lambda e: e.name.lower())
        except OSError:
            return
        for entry in entries:
            try:
                if not entry.is_dir():
                    continue
            except OSError:
                continue
            if entry.name in SKIP_DIRS or entry.name.startswith('.') and entry.name != '.system':
                continue
            path = Path(entry.path)
            if os.path.isfile(path/'SKILL.md') or (os.name!='nt' and read_skill_text(path)[0] is not None):
                yield path
            elif depth + 1 <= MAX_DEPTH:
                yield from self._walk(path, depth + 1)

    def _describe(self, directory, agent):
        directory = Path(directory)
        skill_file, text = read_skill_text(directory)
        meta, has_fm = parse_frontmatter(text)
        size, mtime = _dir_stats(directory) if AGENT_BY_ID[agent]['roots'] and not any(x in directory.parts for x in ['plugins','.system']) else (0,0)
        try:
            file_size = skill_file.stat().st_size if skill_file else 0
            file_mtime = int(skill_file.stat().st_mtime) if skill_file else mtime
        except OSError:
            file_size, file_mtime = 0, mtime
        name = directory.name
        if re.match(r'^\d+\.\d+\.',name):
            name = meta['name'] or directory.parent.name.removeprefix('skill-')
        if agent=='openfilm':name=name.split('@')[0]
        meaning, category = explain(name,meta['description'],text)
        return dict(meaning=meaning,category=category,name=name, display_name=meta['name'], description=meta['description'],
                    source_dir=str(directory), agent=agent, has_frontmatter=int(has_fm),
                    file_size=file_size, dir_size=size or file_size, mtime=file_mtime,
                    content_hash=_hash_file(skill_file) if skill_file else '',
                    skill_md=str(skill_file) if skill_file else '', enabled=1)

    def _stored(self):
        out = []
        try:
            for agent_dir in sorted(self.store.store_dir.iterdir()):
                if not agent_dir.is_dir():
                    continue
                for item in sorted(agent_dir.iterdir()):
                    if item.is_dir() and read_skill_text(item)[0] is not None:
                        out.append(dict(agent=agent_dir.name, path=item))
        except OSError:
            pass
        from .library import parked
        out.extend(parked(self))
        return out

    def _store_path(self, agent, name):
        return self.store.store_dir / agent / name

    def _attach_links(self, skills, links):
        """Compute per-skill Agent cells: enabled | disabled | missing | symlink | conflict."""
        by_key = {}
        for link in links:
            by_key.setdefault(link['skill_key'], []).append(link)
        # A disabled skill has no live link; find it by name inside the store.
        stored = {(_norm(p), agent): p for agent, p in
                  ((i['agent'], i['path']) for i in self._stored())}
        stored_names = {}
        for (path, agent) in stored:
            stored_names.setdefault((agent, Path(path).name.casefold()), path)
        for key, record in skills.items():
            cells = {}
            name = record['name']
            live = {l['agent']: l for l in by_key.get(key, [])}
            for agent_id in set(live) | {agent for agent,n in stored_names if name.casefold()==n}:
                live_link = next((l for l in by_key.get(key, []) if l['agent'] == agent_id), None)
                if live_link:
                    state = 'enabled'
                    if live_link['kind'] == 'symlink':
                        state = 'symlink'
                    origin, note, protected = provenance(live_link['path'],agent_id,live_link['kind'])
                    if live_link['kind']=='discovered' and origin=='local':
                        origin,note,protected='discovered','手动扫描发现，原件只读',True
                    cells[agent_id] = dict(state=state, path=live_link['path'],origin=origin, note=note,readonly=protected,
                                           kind=live_link['kind'], hash=live_link['hash'])
                    continue
                store_key = stored_names.get((agent_id, name.casefold()))
                if store_key:
                    cells[agent_id] = dict(state='disabled', path=str(store_key), kind='stored', hash='')
                else:
                    cells[agent_id] = dict(state='missing', path='', kind='', hash='')
            record['cells'] = cells
            record['enabled_count'] = sum(1 for c in cells.values() if c['state'] in ('enabled', 'symlink'))
            record['available_count'] = sum(1 for c in cells.values() if c['state'] != 'missing')

    def _conflicts(self, skills):
        groups = {}
        for record in skills.values():
            groups.setdefault(record['name'].lower(), []).append(record)
        conflicts = {}
        for name, records in groups.items():
            if len(records) < 2:
                continue
            hashes = {r['content_hash'] for r in records if r['content_hash']}
            if len(hashes) > 1:
                info = dict(name=name, copies=len(records), variants=len(hashes))
                conflicts[name] = info
                for r in records:
                    skills[_norm(r['source_dir'])]['conflict'] = info
        return conflicts

    def _persist(self, skills):
        """Mirror the inventory into index.sqlite (IF NOT EXISTS, never drops)."""
        import sqlite3
        path = self.data_dir / 'index.sqlite'
        try:
            with contextlib.closing(sqlite3.connect(path)) as con, con:
                con.execute('CREATE TABLE IF NOT EXISTS skills (id TEXT PRIMARY KEY, name TEXT NOT NULL,'
                            'display_name TEXT, description TEXT, source_dir TEXT NOT NULL, origin TEXT,'
                            ' has_frontmatter INTEGER DEFAULT 0, file_size INTEGER, mtime INTEGER,'
                            ' content_hash TEXT, enabled INTEGER DEFAULT 1, scanned_at INTEGER)')
                con.execute('CREATE UNIQUE INDEX IF NOT EXISTS ux_skills_src ON skills(source_dir)')
                con.execute('CREATE TABLE IF NOT EXISTS skill_links (id TEXT PRIMARY KEY, skill_id TEXT NOT NULL,'
                            ' agent TEXT NOT NULL, link_path TEXT NOT NULL, link_kind TEXT NOT NULL,'
                            ' state TEXT NOT NULL, target_hash TEXT, updated_at INTEGER)')
                con.execute('CREATE INDEX IF NOT EXISTS ix_links_agent ON skill_links(agent)')
                now = int(time.time())
                for key, record in skills.items():
                    sid = _sha1(key)
                    con.execute('INSERT OR REPLACE INTO skills VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                                (sid, record['name'], record['display_name'], record['description'],
                                 record['source_dir'], record['agent'], record['has_frontmatter'],
                                 record['file_size'], record['mtime'], record['content_hash'],
                                 1, now))
                    con.execute('DELETE FROM skill_links WHERE skill_id=?', (sid,))
                    for agent_id, cell in record['cells'].items():
                        if cell['state'] == 'missing':
                            continue
                        con.execute('INSERT OR REPLACE INTO skill_links VALUES (?,?,?,?,?,?,?,?)',
                                    (_sha1(f'{sid}:{agent_id}'), sid, agent_id, cell['path'],
                                     cell['kind'], cell['state'], cell['hash'], now))
        except Exception as e:  # an index problem must never break discovery
            self.error = f'{type(e).__name__}: {e}'

    # ---- read views -----------------------------------------------------
    def _rows(self):
        """Group every on-disk copy by skill name into matrix rows.

        A parked copy in data/skills-store is never a row of its own while a live
        copy of that name exists — it only shows up as the `disabled` cell. When
        every copy is parked, the parked record becomes the row.
        """
        rows, parked = {}, {}
        for key, record in self.skills.items():
            target = parked if record.get('store_key') else rows
            target.setdefault(record['name'].lower(), []).append((key, record))
        for name, members in parked.items():
            if name not in rows:rows[name]=members
            elif not any(local_record(r) for _,r in rows[name]):rows[name].extend(members)
        for members in rows.values():
            members.sort(key=lambda kv: (not local_record(kv[1]), bool(kv[1].get('store_key')), kv[1]['agent']!='custom',kv[1]['agent']!='local', -kv[1]['enabled_count'], kv[1]['source_dir'].lower()))
        return rows

    def _group(self, name):
        """The copies behind one matrix row."""
        return self._rows().get((name or '').lower(), [])

    def _group_cells(self, members):
        """Merge per-copy cells into one row: one state per Agent, best copy wins."""
        rank = {'enabled': 4, 'symlink': 3, 'disabled': 2, 'missing': 1}
        cells = {}
        for agent_id in AGENT_IDS:
            best = None
            for key, record in members:
                cell = record['cells'].get(agent_id)
                if not cell:
                    continue
                score = rank.get(cell['state'], 0)
                if best is None or score > best[0]:
                    best = (score, key, cell)
            if best:
                cells[agent_id] = dict(best[2], skillId=best[1])
                continue
            cells[agent_id] = dict(state='missing', path='', kind='', hash='', skillId='')
        return cells

    @staticmethod
    def identities(r):
        names={r['name'].casefold(),(r.get('display_name') or '').strip().casefold()}-{''}
        if r.get('content_hash'):names.add(('identical',r['content_hash']))
        return names

    def location_groups(self):
        # Distinct physical folders only. Also recognize renamed copies by a declared name.
        groups={}
        for key,r in self.skills.items():
            if r.get('store_key'):continue
            for identity in self.identities(r):
                groups.setdefault(identity,{})[key]=r
        return groups

    def locations(self,members,groups):
        found={}
        for key,r in members:
            if r.get('store_key'):continue
            for identity in self.identities(r):
                found.update(groups.get(identity,{}))
        return found

    def manifest(self, scan_if_empty=True):
        if scan_if_empty and not self.scanned_at:
            with self.scan_lock:
                if not self.scanned_at:self._scan_once()
        with self.lock:
            items = []
            groups=self.location_groups()
            parked_names={x['name'].lower() for x in self.skills.values() if x.get('store_key')}
            for name, members in self._rows().items():
                rep_key, rep = members[0]
                cells = self._group_cells(members)
                origins = [a for a in AGENT_IDS if cells[a]['state'] != 'missing']
                hashes = {r['content_hash'] for _, r in members if r['content_hash']}
                conflict = None
                if len(hashes) > 1:
                    conflict = dict(name=rep['name'], copies=len(members), variants=len(hashes))
                enabled_count = sum(1 for c in cells.values() if c['state'] in ('enabled', 'symlink'))
                places=self.locations(members,groups)
                items.append(dict(location_count=len(places),version_count=len({z['content_hash'] for z in places.values()}),id=_row_id(rep['name']), name=rep['name'], parked=name in parked_names, local=any(local_record(r) for _,r in members),
                                  meaning=rep['meaning'],category=rep['category'],
                                  display_name=rep['display_name'],
                                  description=next((r['description'] for _, r in members if r['description']), ''),
                                  source_dir=rep['source_dir'], agent=rep['agent'],
                                  origins=origins, has_frontmatter=rep['has_frontmatter'],
                                  file_size=rep['file_size'], dir_size=rep['dir_size'],
                                  mtime=rep['mtime'], content_hash=rep['content_hash'],
                                  enabled=bool(enabled_count), enabled_count=enabled_count,
                                  available_count=sum(1 for c in cells.values() if c['state'] != 'missing'),
                                  conflict=conflict, cells={k:v for k,v in cells.items() if v['state']!='missing' or AGENT_BY_ID[k]['roots']},
                                  instances=[dict(id=k, agent=r['agent'], dir=r['source_dir'], meaning=r['meaning'],category=r['category'],origin=r['cells'][r['agent']].get('origin','parked'), note=r['cells'][r['agent']].get('note','已停用，保存在本机暂存区'),
                                                  hash=r['content_hash'], mtime=r['mtime'],
                                                  state=r['cells'].get(r['agent'], {}).get('state', 'missing'))
                                             for k, r in members]))
            items.sort(key=lambda x: (not x['enabled_count'], x['name'].lower()))
            visible={p['id'] for p in self.programs}|{i for row in items for i in row['origins']}
            return dict(skills=items,programs=self.programs, agents=[dict(id=a['id'], label=a['label'], color=a['color'],managed=bool(a['roots']),
                                                   roots=self.cached_roots.get(a['id'], []))
                                              for a in AGENTS if a['roots'] or a['id'] in visible],
                        stats=dict(total=len(items),
                                   conflicts=sum(1 for i in items if i['conflict']),
                                   orphan=sum(1 for i in items if not i['enabled_count']),
                                   enabled_cells=sum(i['enabled_count'] for i in items),
                                   scanned_at=self.scanned_at, scan_ms=self.scan_ms,
                                   error=self.error),
                        settings=self.public_settings())

    def public_settings(self):
        cfg = self.store.settings()
        return dict(write_enabled=cfg['write_enabled'], onboarding_done=cfg['onboarding_done'],
                    allowed_roots=[str(r) for r in self.store.allowed_roots()],
                    extra_roots=cfg['extra_roots'])

    def _resolve(self, skill_id):
        """Accept either a row id (name-based) or a legacy per-path id."""
        record = self.skills.get(skill_id)
        if record:
            return record
        members = self._rows().get((skill_id or '').lower())
        if members:
            return members[0][1]
        for key, item in self.skills.items():
            if _row_id(item['name']) == skill_id:
                return self._group(item['name'])[0][1]
        return None

    def detail(self, skill_id):
        record = self._resolve(skill_id)
        if not record:
            raise FileNotFoundError('skill 已不在当前索引中，请重新扫描')
        members = self._group(record['name'])
        cells = self._group_cells(members)
        skill_file, text = read_skill_text(record['source_dir'])
        truncated = len(text) > FULL_TEXT_LIMIT
        meta, has_fm = parse_frontmatter(text[:4000])
        hashes = {r['content_hash'] for _, r in members if r['content_hash']}
        conflict = None
        if len(hashes) > 1:
            conflict = dict(name=record['name'], copies=len(members), variants=len(hashes))
        places=self.locations(members,self.location_groups())
        return dict(locations=[dict(id=k,dir=z['source_dir'],agent=z['agent'],hash=z['content_hash']) for k,z in sorted(places.items())],
                    id=_row_id(record['name']), local=local_record(record),name=record['name'],meaning=record['meaning'],category=record['category'],
                    display_name=record['display_name'] or meta['name'],
                    description=next((r['description'] for _, r in members if r['description']), '')
                                or meta['description'],
                    source_dir=record['source_dir'],
                    origins=[a for a in AGENT_IDS if cells[a]['state'] != 'missing'],
                    agent=record['agent'], has_frontmatter=record['has_frontmatter'],
                    file_size=record['file_size'], dir_size=record['dir_size'],
                    mtime=record['mtime'], content_hash=record['content_hash'],
                    enabled_count=sum(1 for c in cells.values() if c['state'] in ('enabled', 'symlink')),
                    cells=cells, conflict=conflict, skill_md=str(skill_file or ''),
                    text=text[:FULL_TEXT_LIMIT], truncated=truncated,
                    frontmatter_claim=meta['name'] if has_fm else '',
                    exists=skill_file is not None,
                    copies=[dict(id=k, agent=r['agent'], dir=r['source_dir'], meaning=r['meaning'],category=r['category'],origin=r['cells'][r['agent']].get('origin','parked'), note=r['cells'][r['agent']].get('note','已停用，保存在本机暂存区'), hash=r['content_hash'],
                                 mtime=r['mtime'], origins=r['origins']) for k, r in members])

    def conflict_pair(self, skill_id):
        record = self._resolve(skill_id)
        if not record:
            raise FileNotFoundError('skill 已不在当前索引中')
        peers = [r for _, r in self._group(record['name']) if r['content_hash'] != record['content_hash']]
        if not peers:
            peers = [r for r in self.skills.values()
                     if r['name'].lower() == record['name'].lower()
                     and r['content_hash'] != record['content_hash']]
        if not peers:
            raise FileNotFoundError('没有找到内容不同的同名 skill')
        left_file, left_text = read_skill_text(record['source_dir'])
        peer = peers[0]
        right_file, right_text = read_skill_text(peer['source_dir'])
        left_lines = left_text.splitlines()
        right_lines = right_text.splitlines()
        rows = []
        matcher = difflib.SequenceMatcher(None, left_lines, right_lines, autojunk=False)
        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == 'equal':
                for offset in range(i2 - i1):
                    rows.append(dict(kind='same', left=left_lines[i1 + offset], right=right_lines[j1 + offset]))
            else:
                pairs = max(i2 - i1, j2 - j1)
                for offset in range(pairs):
                    lv = left_lines[i1 + offset] if i1 + offset < i2 else None
                    rv = right_lines[j1 + offset] if j1 + offset < j2 else None
                    rows.append(dict(kind=tag, left=lv, right=rv))
        return dict(left=dict(agent=record['agent'], dir=record['source_dir'], hash=record['content_hash'],
                              mtime=record['mtime'], label=AGENT_BY_ID.get(record['agent'], {}).get('label', '')),
                    right=dict(agent=peer['agent'], dir=peer['source_dir'], hash=peer['content_hash'],
                               mtime=peer['mtime'], label=AGENT_BY_ID.get(peer['agent'], {}).get('label', '')),
                    rows=rows, skill=record['name'])

    # ---- write channel --------------------------------------------------
    def _guard(self, target):
        """Resolve a path and require it to sit inside a whitelisted root."""
        real = Path(os.path.realpath(str(target)))
        if '.system' in real.parts:raise PermissionError('系统内置技能只供查看')
        allowed = self.store.allowed_roots() + [self.store.store_dir]
        for root in allowed:
            if _within(real, root):
                return real
        self.store.audit('refuse', str(target), 'refused', '目标不在白名单目录内')
        raise PermissionError(f'拒绝写入白名单之外的路径：{target}')

    def _require_write(self):
        if not self.store.settings()['write_enabled']:
            self.store.audit('refuse', '', 'refused', '写操作开关已关闭')
            raise PermissionError('写操作已关闭，请先开启技能写入权限')

    def _find_live(self, skill_id, agent):
        record = self._resolve(skill_id)
        if not record:
            raise FileNotFoundError('skill 已不在当前索引中，请重新扫描')
        cell = self._group_cells(self._group(record['name'])).get(agent)
        if not cell:
            raise ValueError('未知的 Agent')
        return record, cell

    def _live_copy(self, name):
        """The best on-disk copy of a skill name: a live install first, store last."""
        members = self._group(name)
        for _, record in members:
            if record['enabled_count']:
                return record
        return members[0][1] if members else None

    def create(self, name, agent, description, text):
        import re
        self._require_write()
        if not re.fullmatch(r'[a-z0-9]+(?:-[a-z0-9]+)*', name) or len(name) > 64 or Path(name).is_reserved():
            raise ValueError('名称限 64 位小写字母、数字和单连字符，不能使用系统保留名称')
        if not description.strip() or not text.strip():
            raise ValueError('请填写描述和使用说明')
        roots = self.roots_for(agent) if AGENT_BY_ID.get(agent,{}).get('roots') else []
        if not roots:
            raise ValueError('请选择有效的 Agent')
        target = roots[0] / name
        self._guard(target)
        description = ' '.join(description.splitlines()).strip()
        content = f'---\nname: {name}\ndescription: {json.dumps(description, ensure_ascii=False)}\n---\n\n{text.strip()}\n'
        with self.lock:
            try:
                target.mkdir(parents=True, exist_ok=False)
            except FileExistsError:
                raise ValueError('目标已存在同名目录，未覆盖')
            with (target / 'SKILL.md').open('x', encoding='utf-8') as f:
                f.write(content)
            self.store.audit('create', str(target))
        self.scan()
        return dict(ok=True, path=str(target))

    def toggle(self, skill_id, agent, enable):
        self._require_write()
        record, cell = self._find_live(skill_id, agent)
        if cell.get('readonly'):raise PermissionError('此技能由来源应用管理，只供查看')
        name = record['name']
        if enable:
            if cell['state'] in ('enabled', 'symlink'):
                return dict(noop=True, state=cell['state'])
            stored = self._store_path(agent, name)
            if not stored.is_dir():
                stored = self._resolve_store_variant(agent, name, record)
            if not stored.is_dir():
                raise FileNotFoundError(f'暂存区没有 {name}，无法启用')
            roots = self.roots_for(agent)
            dest_root = roots[0] if roots else self._default_root(agent)
            dest = Path(dest_root) / stored.name
            self._guard(dest)
            if dest.exists():
                raise ValueError(f'目标位置已有同名 skill：{dest}')
            self._guard(stored)
            manifest = self.store.snapshot('enable', [dict(src=stored, dst=dest)])
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(stored), str(dest))
            self.store.audit('enable', f'{agent}/{name}', 'ok', f'快照 {manifest["id"]}')
            self.scan()
            return dict(noop=False, state='enabled', path=str(dest), snapshot=manifest['id'])
        if cell['state'] not in ('enabled', 'symlink'):
            return dict(noop=True, state=cell['state'])
        live = Path(cell['path'])
        self._guard(live)
        stored = self._store_path(agent, live.name)
        self._guard(stored)
        if stored.exists():
            stored = self._store_path(agent, f'{live.name}__{int(time.time())}')
            self._guard(stored)
        manifest = self.store.snapshot('disable', [dict(src=live, dst=stored)])
        stored.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(live), str(stored))
        kind_note = '移动链接本身，源目录未动' if cell['kind'] == 'symlink' else '目录已移入暂存区'
        self.store.audit('disable', f'{agent}/{name}', 'ok', f'{kind_note}；快照 {manifest["id"]}')
        self.scan()
        return dict(noop=False, state='disabled', path=str(stored), snapshot=manifest['id'],
                    note=kind_note)

    def _resolve_store_variant(self, agent, name, record):
        """When a name has several stored variants, pick the copy whose hash matches."""
        best, want = None, record['content_hash']
        for item in self._stored():
            if item['agent'] != agent:
                continue
            candidate = Path(item['path'])
            if candidate.name.lower() != name.lower() and \
                    not candidate.name.lower().startswith(name.lower()):
                continue
            _, text = read_skill_text(candidate)
            if want and hashlib.sha256(text.encode('utf-8')).hexdigest() == want:
                return candidate
            best = best or candidate
        return best or self._store_path(agent, name)

    def _default_root(self, agent):
        agent_def = AGENT_BY_ID.get(agent) or AGENTS[-1]
        pattern = self.store.expand(agent_def['roots'][0]).split('*')[0].rstrip('\\/')
        return Path(pattern)

    def distribute(self, skill_id, targets, mode='copy'):
        self._require_write()
        record = self._resolve(skill_id)
        if not record:
            raise FileNotFoundError('skill 已不在当前索引中，请重新扫描')
        if mode not in ('copy', 'symlink'):
            raise ValueError('分发方式只能是 copy 或 symlink')
        if os.name == 'nt' and mode == 'symlink':
            raise ValueError('Windows 上创建目录符号链接通常需要管理员权限；请改用复制副本')
        # Prefer a live copy as the source; fall back to the disabled one in the store.
        source_record = self._live_copy(record['name']) or record
        source = Path(source_record['source_dir'])
        if not _within(source, self.store.store_dir) and not any(
                _within(source, r) for r in self.store.allowed_roots()):
            raise PermissionError(f'源目录不在白名单目录内：{source}')
        cells = self._group_cells(self._group(record['name']))
        moves, done, skipped = [], [], []
        for agent in targets or []:
            if agent not in AGENT_IDS or not AGENT_BY_ID[agent]['roots']:
                raise ValueError(f'未知的 Agent：{agent}')
            cell = cells.get(agent, {})
            if cell.get('state') in ('enabled', 'symlink'):
                skipped.append(dict(agent=agent, reason='该 Agent 已启用此 skill'))
                continue
            roots = self.roots_for(agent)
            dest = Path(roots[0] if roots else self._default_root(agent)) / record['name']
            self._guard(dest)
            if dest.exists():
                skipped.append(dict(agent=agent, reason='目标位置已有同名 skill'))
                continue
            moves.append(dict(agent=agent, src=source, dst=dest))
        if not moves:
            if skipped:
                return dict(copied=[], skipped=skipped, snapshot='')
            raise ValueError('没有可分发到的目标 Agent')
        manifest = self.store.snapshot('distribute', [dict(src=m['src'], dst=m['dst']) for m in moves])
        for move in moves:
            try:
                move['dst'].parent.mkdir(parents=True, exist_ok=True)
                if mode == 'symlink':
                    os.symlink(str(move['src']), str(move['dst']), target_is_directory=True)
                else:
                    shutil.copytree(move['src'], move['dst'], symlinks=True,
                                    ignore=shutil.ignore_patterns(*SKIP_DIRS))
                    self.store.add_copy(move['dst'], move['src'], move['agent'])
                done.append(move['agent'])
                self.store.audit('distribute', f'{move["agent"]}/{record["name"]}', 'ok',
                                 f'{mode}；快照 {manifest["id"]}')
            except (OSError, shutil.Error) as e:
                skipped.append(dict(agent=move['agent'], reason=str(e)))
                self.store.audit('distribute', f'{move["agent"]}/{record["name"]}', 'error', str(e))
        self.scan()
        return dict(copied=done, skipped=skipped, snapshot=manifest['id'])

    def resolve_conflict(self, skill_id, agent, action):
        """Overwrite one variant with the other; both sides are snapshotted first."""
        self._require_write()
        if action not in ('use_left', 'use_right'):
            raise ValueError('对比操作只能是 use_left 或 use_right')
        pair = self.conflict_pair(skill_id)
        keep, drop = (pair['left'], pair['right']) if action == 'use_left' else (pair['right'], pair['left'])
        if agent and agent not in (keep['agent'], drop['agent']):
            raise ValueError('目标 Agent 不在这对冲突中')
        source, target = Path(keep['dir']), Path(drop['dir'])
        self._guard(source)
        self._guard(target)
        if _norm(source) == _norm(target):
            raise ValueError('两侧是同一个目录')
        manifest = self.store.snapshot('resolve', [dict(src=target, dst=target), dict(src=source, dst=source)])
        trash = self.store.store_dir / '_replaced' / f'{int(time.time())}-{target.name}'
        trash.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(target), str(trash))
        shutil.copytree(source, target, symlinks=True, ignore=shutil.ignore_patterns(*SKIP_DIRS))
        self.store.audit('resolve', f'{drop["agent"]}/{target.name}', 'ok',
                         f'用 {keep["agent"]} 内容覆盖；快照 {manifest["id"]}')
        self.scan()
        return dict(ok=True, kept=keep['agent'], replaced=drop['agent'], snapshot=manifest['id'])

    def decide(self, snapshot_id, keep):
        """Undo a snapshot or discard it. `keep` True means keep the change."""
        if keep:
            self.store.audit('snapshot-keep', snapshot_id, 'ok', '保留此次改动')
            return dict(ok=True, kept=True)
        restored = self.store.restore(snapshot_id)
        self.scan()
        return dict(ok=True, kept=False, restored=len(restored))

    # ---- misc -----------------------------------------------------------
    def add_root(self, path):
        candidate = Path(self.store.expand(str(path).strip()))
        if not str(path).strip() or not candidate.is_absolute() or not candidate.is_dir():
            raise ValueError('请输入存在的绝对目录路径')
        if _norm(candidate) in (_norm(candidate.anchor), _norm(self.home)):
            raise ValueError('请选择具体的 skill 目录')
        cfg = self.store.settings()
        roots = list(cfg['extra_roots'])
        if str(candidate) not in roots:
            roots.append(str(candidate))
        self.store.save_settings(extra_roots=roots)
        self.store.audit('add-root', str(candidate), 'ok', '已加入白名单与发现范围')
        self.scan()
        return dict(ok=True, roots=roots)

    def set_write(self, enabled):
        cfg = self.store.save_settings(write_enabled=bool(enabled), onboarding_done=True)
        self.store.audit('write-switch', 'on' if enabled else 'off', 'ok', '')
        return dict(write_enabled=cfg['write_enabled'])

    def reveal(self, path):
        """Open Explorer at a discovered skill path — read-only, never writes."""
        candidate = Path(str(path))
        target = None
        for record in self.skills.values():
            if _norm(record['source_dir']) == _norm(candidate):
                target = Path(record['source_dir'])
                break
            for cell in record['cells'].values():
                if cell.get('path') and _norm(cell['path']) == _norm(candidate):
                    target = Path(cell['path'])
                    break
        if not target or not target.exists():
            raise FileNotFoundError('该路径已不在当前索引中')
        if os.name == 'nt':
            if target.is_dir():
                subprocess.Popen(['explorer.exe', str(target)])
            else:
                subprocess.Popen(['explorer.exe', '/select,', str(target)])
        return dict(ok=True, path=str(target))

    def open_default(self, skill_id):
        record = self._resolve(skill_id)
        if not record:
            raise FileNotFoundError('skill 已不在当前索引中')
        record = self._live_copy(record['name']) or record
        skill_file, _ = read_skill_text(record['source_dir'])
        if not skill_file:
            raise FileNotFoundError('找不到 SKILL.md')
        if os.name == 'nt':
            os.startfile(str(skill_file))  # noqa: S606 - deliberate user action
        return dict(ok=True, path=str(skill_file))
