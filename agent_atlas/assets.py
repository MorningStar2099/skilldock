"""Artifact explorer: every file the index has discovered, grouped the way folders are.

The listing side is read-only. Deletion reuses the conversation trash format
(``data/trash/<stamp>/payload`` plus ``manifest.json``), so 撤销 is one code path:
nothing is ever unlinked, and a manifest knows exactly where every file came from.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path

from .history import TRASH_KEEP, _move, _stamp
from .paths import normalized, sensitive, real

KIND_NAMES = [('image', '图片'), ('video', '视频'), ('audio', '音频'), ('pdf', 'PDF'),
              ('office', 'Office 文档'), ('text', '文本'), ('binary', '其它文件')]
KIND_ORDER = [key for key, _ in KIND_NAMES]
PREVIEW_LIMIT = 120


def _ext(name):
    return name.rsplit('.', 1)[-1].lower() if '.' in name else ''


def _folder_of(path):
    parent = os.path.dirname(str(path))
    return parent


class Assets:
    """List, inspect and reversibly delete indexed product files."""

    def __init__(self, atlas):
        self.atlas = atlas
        self.data_dir = Path(atlas.data_dir)
        self.history = atlas.history
        self.lock = threading.RLock()
        self._items = {}
        self._folders = []
        self._key = None
        self._bump = 0
        self._forgot = {}

    # ---- index ----------------------------------------------------------
    def _key_now(self):
        return (self.atlas.last_scan, len(self.atlas.workspaces), len(self.atlas.sessions), self.atlas.version, self._bump)

    def index(self):
        key = self._key_now()
        if self._key == key:
            return self._items
        with self.lock:
            if self._key == key:
                return self._items
            items = self._build()
            self._items = items
            self._folders = self._group(items)
            self._orders, self._queries = {}, {}
            self._kinds = dict.fromkeys(KIND_ORDER, 0)
            products = size = 0
            self._live = []
            for x in items.values():
                if x.get('exists') is False: continue
                self._live.append(x)
                self._kinds[x['kind']] = self._kinds.get(x['kind'], 0) + 1
                size += x.get('size') or 0
                products += bool(x.get('product'))
            self._totals = dict(files=len(self._live), bytes=size, products=products, folders=len(self._folders))
            self._key = key
            return items

    def _build(self):
        sessions = list(self.atlas.sessions.values())
        owners = {}
        for s in sessions:
            cwd = s.get('cwd')
            if cwd:
                owners.setdefault(normalized(cwd), []).append(s)
        items = {}
        folders = {}
        def ensure(record, folder_path, source_session=None):
            item = items.get(record['id'])
            if item is None:
                item = dict(record)
                if folder_path not in folders:
                    folders[folder_path] = normalized(folder_path), Path(folder_path).name or folder_path or ''
                folder_key, name = folders[folder_path]
                item.update(folder=folder_key,
                            folder_path=folder_path or '', folder_name=name,
                            owners=[], shared=0, product=bool(record.get('attributed')), ext=_ext(record['name']))
                items[record['id']] = item
            if source_session is not None and len(item['owners']) < 3 and \
                    all(o['id'] != source_session['id'] for o in item['owners']):
                item['owners'].append(dict(id=source_session['id'], title=source_session.get('title', ''),
                                           source=source_session.get('source', '')))
            return item

        # A workspace inventory is one folder; files shared by several conversations keep both owners.
        for key, workspace in list(self.atlas.workspaces.items()):
            sharing = owners.get(key) or []
            root = sharing[0]['cwd'] if sharing else ''
            group = [dict(id=s['id'], title=s.get('title', ''), source=s.get('source', '')) for s in sharing[:3]]
            for f in workspace.get('files') or []:
                item = ensure(f, root or _folder_of(f['path']))
                if not item['owners']:
                    item['owners'] = group.copy()
                else:
                    for owner in group:
                        if len(item['owners']) < 3 and owner not in item['owners']:
                            item['owners'].append(owner)
                item['shared'] = max(item['shared'], len(sharing))

        # Products with evidence are marked, and keep the evidence sentence that proves it.
        for s in sessions:
            for f in (s.get('linked_files') or []) + self.atlas.read_cache.get(s['id'],{}).get('linked',[]):
                item = ensure(f, _folder_of(f['path']), s)
                if f.get('attributed') or f.get('evidence') != '工作区文件':
                    item['product'] = True
                    item['attributed'] = True
                    if f.get('evidence'):
                        item['evidence'] = f['evidence']

        # 撤销 puts files back on disk after forget() dropped them from the inventory. A tombstone
        # revives the original metadata as soon as the path exists again, so the grid is honest
        # without waiting for a rescan.
        for fid, item in self._forgot.items():
            path = item.get('path') or ''
            if path and os.path.isfile(path):
                items.setdefault(fid, dict(item, exists=True))
        return items

    def _group(self, items):
        folders = {}
        for item in items.values():
            if not item.get('exists'):
                continue
            slot = folders.get(item['folder'])
            if slot is None:
                slot = folders[item['folder']] = dict(path=item['folder'], name=item['folder_name'] or item['folder'],
                                                      folder_path=item['folder_path'], count=0, size=0,
                                                      products=0, shared=0)
            slot['count'] += 1
            slot['size'] += item.get('size') or 0
            slot['products'] += 1 if item.get('product') else 0
            slot['shared'] = max(slot['shared'], item.get('shared') or 0)
        return sorted(folders.values(), key=lambda x: (-x['count'], x['name'].casefold()))

    # ---- listing --------------------------------------------------------
    @staticmethod
    def _public(item):
        return dict(id=item['id'], name=item['name'], path=item['path'], kind=item['kind'],
                    size=item.get('size') or 0, modified=item.get('modified') or 0,
                    exists=item.get('exists', True), evidence=item.get('evidence', ''),
                    attributed=bool(item.get('attributed')), product=bool(item.get('product')),
                    folder=item.get('folder', ''), folder_name=item.get('folder_name', ''),
                    shared=item.get('shared', 0), owners=item.get('owners', []),
                    owner=item['owners'][0]['id'] if item.get('owners') else '',
                    source=item['owners'][0]['source'] if item.get('owners') else '',
                    ext=item.get('ext', _ext(item['name'])))

    def list(self, q='', kind='all', source='all', folder='', since=0, until=0,
             min_size=0, max_size=0, scope='all', sort='modified', direction='desc',
             offset=0, limit=240):
        # A refresh publishes a consistent snapshot. Only preview and file operations
        # need a live disk check. Keep sorted views shared across all their pages.
        with self.lock:
            self.index()
            query = str(q or '').strip().casefold()
            key = (query, kind, source, folder, since, until, min_size, max_size, scope, sort, direction)
            if key not in self._queries:
                kinds = {x.strip() for x in str(kind or 'all').split(',') if x.strip()}
                sources = {x.strip() for x in str(source or 'all').split(',') if x.strip()}
                rows = self._ordered(sort, direction)
                if folder: rows = [x for x in rows if x['folder'] == folder]
                if kinds and 'all' not in kinds:
                    rows = [x for x in rows if x['kind'] in kinds]
                if sources and 'all' not in sources:
                    rows = [x for x in rows if any(o['source'] in sources for o in x['owners'])]
                if scope in ('workspace', 'product'):
                    rows = [x for x in rows if x['product'] == (scope == 'product')]
                if since: rows = [x for x in rows if (x.get('modified') or 0) >= since]
                if until: rows = [x for x in rows if (x.get('modified') or 0) <= until]
                if min_size: rows = [x for x in rows if (x.get('size') or 0) >= min_size]
                if max_size: rows = [x for x in rows if (x.get('size') or 0) <= max_size]
                if query:
                    if not hasattr(self, '_search') or self._search_key != self._key:
                        self._search = {x['id']: (x['name']+' '+x['path']).casefold() for x in self._live}
                        self._search_key = self._key
                    rows = [x for x in rows if query in self._search[x['id']]]
                total = self._totals['bytes'] if len(rows) == len(self._live) else sum(x.get('size') or 0 for x in rows)
                if len(self._queries) >= 12: self._queries.pop(next(iter(self._queries)))
                self._queries[key] = rows, total
            rows, total = self._queries[key]
            limit = max(1, min(int(limit or 240), 300))
            offset = max(0, offset)
            page = rows[offset:offset + limit]
            return dict(files=[self._public(x) for x in page], total=len(rows),
                        next_offset=offset + limit if offset + limit < len(rows) else None,
                        folders=self._folders, kind_counts=self._kinds, kind_names=dict(KIND_NAMES),
                        totals=self._totals, filtered=dict(files=len(rows), bytes=total),
                        scanning=self.atlas.scanning, version=self.atlas.version,
                        sort=sort, direction=direction, limit=limit)

    def _ordered(self, sort, direction):
        keys = {'modified': lambda x: (x.get('modified') or 0, x['name'].casefold()),
                'size': lambda x: (x.get('size') or 0, x['name'].casefold()),
                'name': lambda x: x['name'].casefold(),
                'kind': lambda x: (KIND_ORDER.index(x['kind']) if x['kind'] in KIND_ORDER else 9,
                                   x['name'].casefold()),
                'folder': lambda x: (x.get('folder_name', '').casefold(), x['name'].casefold())}
        order = sort if sort in keys else 'modified'
        descending = str(direction).lower() != 'asc'
        if (order, descending) not in self._orders:
            self._orders[order, descending] = sorted(self._live, key=keys[order], reverse=descending)
        return self._orders[order, descending]

    def folders(self):
        self.index()
        return self._folders

    def get(self, fid):
        return self.index().get(str(fid))

    # ---- deletion -------------------------------------------------------
    def plan(self, ids):
        items = self.index()
        chosen, skipped = [], []
        seen = set()
        for fid in ids:
            fid = str(fid or '')
            if not fid or fid in seen:
                continue
            seen.add(fid)
            item = items.get(fid)
            if item is None:
                skipped.append(dict(id=fid, path='', name='', reason='文件已不在当前索引中'))
                continue
            path = Path(item['path'])
            if sensitive(path) or normalized(path)!=real(path):
                skipped.append(dict(id=fid, path=item['path'], name=item['name'],
                                    reason='敏感文件不参与删除'))
                continue
            if not path.is_file():
                skipped.append(dict(id=fid, path=item['path'], name=item['name'],
                                    reason='文件已移动或删除'))
                continue
            chosen.append(self._public(item))
        return dict(files=chosen, skipped=skipped,
                    totals=dict(files=len(chosen), bytes=sum(x['size'] for x in chosen),
                                skipped=len(skipped)))

    def delete(self, ids):
        plan = self.plan(ids)
        if not plan['totals']['files']:
            raise ValueError('没有可删除的产物，列表可能已经刷新')
        with self.lock:
            root = self.history.trash_dir / f'{_stamp()}-产物'
            suffix = 1
            while root.exists():
                suffix += 1
                root = self.history.trash_dir / f'{_stamp()}-产物-{suffix}'
            payload = root / 'payload'
            payload.mkdir(parents=True, exist_ok=True)
            manifest = dict(id=root.name, created=int(time.time()), kind='assets', sessions=[],
                            moves=[], rows=[], files=[], failures=[])
            index = 0
            for item in plan['files']:
                source = Path(item['path'])
                dest = payload / f'{index:03d}'
                index += 1
                if _move(source, dest):
                    manifest['moves'].append(dict(src=str(source), dst=str(dest), tip='产物文件'))
                    manifest['files'].append(dict(id=item['id'], name=item['name'], path=item['path'],
                                                  size=item['size'], folder=item['folder_name']))
                else:
                    manifest['failures'].append(dict(path=str(source), reason='文件被占用或权限不足'))
            (root / 'manifest.json').write_text(
                json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
            self.history._trim()
        self.forget([f['id'] for f in manifest['files']])
        self.history.audit('asset-delete', f'{len(manifest["moves"])} 个文件',
                           'ok' if not manifest['failures'] else 'partial',
                           f'{len(manifest["moves"])} 项移入回收站，共 {plan["totals"]["bytes"]} 字节')
        return dict(ok=True, trash=root.name, moved=len(manifest['moves']),
                    bytes=plan['totals']['bytes'], failures=manifest['failures'],
                    skipped=plan['skipped'], totals=plan['totals'], files=manifest['files'])

    def forget(self, ids):
        """Drop deleted files from the cached inventory so every count stays honest."""
        gone = set(ids)
        with self.lock:
            for fid in gone:
                item = self._items.pop(fid, None)
                if item is not None:
                    self._forgot[fid] = item
            while len(self._forgot) > 600:
                self._forgot.pop(next(iter(self._forgot)))
            for workspace in self.atlas.workspaces.values():
                files = workspace.get('files')
                if files:
                    workspace['files'] = [f for f in files if f['id'] not in gone]
            for s in self.atlas.sessions.values():
                linked = s.get('linked_files')
                if linked:
                    s['linked_files'] = [f for f in linked if f['id'] not in gone]
            self.atlas.read_cache.clear()
            self._bump += 1
            self.atlas.version += 1
            self.atlas.save_index()

    def refresh(self):
        """Invalidate the cache; a restored file is picked up by the next index() build."""
        with self.lock:
            self._bump += 1
            self._key = None

    def reveal(self, fid):
        item = self.get(fid)
        if not item:
            raise FileNotFoundError('文件已不在当前索引中')
        path = Path(item['path'])
        if not path.is_file():
            raise FileNotFoundError('文件已移动或删除')
        return str(path)
