"""Deleting conversations the way the user asked for it: planned, reversible, never silent.

Nothing here ever calls unlink on a conversation record. Every removal is a move into
``data/trash/<id>/`` plus a manifest that records enough to put everything back, including
the exact SQLite rows and column values that were touched.
"""
from __future__ import annotations

import base64
import json
import os
import shutil
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

from .paths import normalized, real, sensitive, within

TRASH_KEEP = 40           # keep the newest N trash entries
PREVIEW_FILE_LIMIT = 120  # how many paths a plan shows before it starts summarising


def encode_blob(value):
    if isinstance(value, bytes):
        return {"__sqlite_blob__":base64.b64encode(value).decode('ascii')}
    raise TypeError('不支持的记录类型')

def decode_blob(value):
    if set(value)=={"__sqlite_blob__"}:
        return base64.b64decode(value["__sqlite_blob__"])
    return value

def _stamp():
    return time.strftime('%Y%m%d-%H%M%S')


def _size_of(path):
    """Best-effort byte size of a file or a directory tree."""
    p = Path(path)
    try:
        if p.is_file():
            return p.stat().st_size
        total = 0
        for base, dirs, names in os.walk(p):
            for name in names:
                try:
                    total += os.stat(os.path.join(base, name)).st_size
                except OSError:
                    continue
        return total
    except OSError:
        return 0


def _rm(path):
    p = Path(path)
    try:
        if p.is_dir() and not p.is_symlink():
            shutil.rmtree(p, ignore_errors=True)
        elif p.exists() or p.is_symlink():
            p.unlink(missing_ok=True)
    except OSError:
        pass


def _move(src, dst):
    """Move across volumes, and move junction/symlink leaves without following them."""
    src, dst = Path(src), Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists():
        _rm(dst)
    try:
        shutil.move(str(src), str(dst))
        return True
    except (OSError, shutil.Error):
        pass
    # A junction or symlink is a leaf: recreate the link, never copy its target.
    try:
        if src.is_symlink() or os.path.islink(src):
            os.symlink(os.readlink(src), dst, target_is_directory=src.is_dir())
            _rm(src)
            return True
        if os.name == 'nt' and hasattr(src, 'is_junction') and src.is_junction():
            result = subprocess.run(['cmd', '/c', 'mklink', '/J', str(dst), os.path.realpath(src)],
                                    capture_output=True, text=True)
            if result.returncode == 0:
                _rm(src)
                return dst.exists()
    except OSError:
        pass
    try:
        if src.is_dir():
            shutil.copytree(src, dst, symlinks=True)
            shutil.rmtree(src, ignore_errors=True)
        else:
            shutil.copy2(src, dst)
            src.unlink(missing_ok=True)
        return True
    except (OSError, shutil.Error):
        return False


class History:
    """Plan, execute and undo batch deletion of conversations."""

    def __init__(self, atlas):
        self.atlas = atlas
        self.data_dir = Path(atlas.data_dir)
        self.trash_dir = self.data_dir / 'trash'
        self.audit_path = self.data_dir / 'history-audit.jsonl'
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()

    # ---- audit ----------------------------------------------------------
    def audit(self, action, target='', result='ok', detail=''):
        line = json.dumps(dict(time=int(time.time()), action=action, target=str(target),
                               result=result, detail=detail), ensure_ascii=False)
        with self.lock:
            try:
                with self.audit_path.open('a', encoding='utf-8') as f:
                    f.write(line + '\n')
            except OSError:
                pass

    def read_audit(self, limit=60):
        try:
            lines = self.audit_path.read_text(encoding='utf-8', errors='replace').splitlines()
        except OSError:
            return []
        out = []
        for line in reversed(lines[-max(1, min(limit, 300)):]):
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
        return out

    # ---- what a source keeps on disk ------------------------------------
    def _db(self, path):
        """A writable handle to a source database, or None when it is not there."""
        p = Path(path)
        if not p.is_file() or sensitive(p):
            return None
        try:
            con = sqlite3.connect(str(p), timeout=4.0)
            con.row_factory = sqlite3.Row
            return con
        except sqlite3.Error:
            return None

    def _record_specs(self, s):
        """Every stored artefact that *is* this conversation (never the workspace)."""
        specs, kind = [], s.get('source')
        home = Path(self.atlas.home)
        if kind == 'codex':
            sid = s['native_id']
            state = sorted((home / '.codex').glob('state_*.sqlite'),
                           key=lambda x: x.stat().st_mtime, reverse=True)
            for db in state[:1]:
                specs.append(dict(op='sql', db=str(db), table='threads', column='id', value=sid,
                                  why='Codex 会话索引行'))
            if s.get('history'):
                specs.append(dict(op='sql', db=s['history'], table='thread_items',
                                  column='thread_id', value=sid, why='Codex 会话正文分页'))
                specs.append(dict(op='sql', db=s['history'], table='thread_turns',
                                  column='thread_id', value=sid, why='Codex 轮次索引'))
                specs.append(dict(op='sql', db=s['history'], table='thread_history_projection_state',
                                  column='thread_id', value=sid, why='Codex 投影游标'))
                specs.append(dict(op='sql', db=s['history'], table='thread_realtime_items',
                                  column='thread_id', value=sid, why='Codex 实时条目'))
            if s.get('path'): specs.append(dict(op='file', path=s['path'], why='Codex rollout 记录'))
        elif kind == 'deepseek':
            if s.get('path'): specs.append(dict(op='file', path=str(Path(s['path']).parent), why='Harness 会话目录'))
            cache = home / '.dsh/storages/session_projcache/sessions' / (s['native_id'] + '.json')
            if cache.is_file(): specs.append(dict(op='file', path=str(cache), why='Harness 投影缓存'))
        elif kind in ('workbuddy', 'workbuddy-ai', 'claude', 'codebuddy'):
            if s.get('path'): specs.append(dict(op='file', path=s['path'], why='会话 JSONL 正文'))
            idx = s.get('artifact_index')
            if idx and Path(idx).is_file(): specs.append(dict(op='file', path=idx, why='产物归属索引'))
            if kind in ('workbuddy', 'workbuddy-ai'):
                root = home / ('.workbuddy' if kind == 'workbuddy' else '.workbuddy-ai')
                db = root / 'workbuddy.db'
                if db.is_file():
                    specs.append(dict(op='soft', db=str(db), table='sessions', column='id',
                                      value=s['native_id'], mark='deleted_at', why='WorkBuddy 会话行'))
        elif kind == 'doubao':
            if s.get('session_dir'): specs.append(dict(op='file', path=s['session_dir'], why='豆包会话目录'))
        elif kind == 'gemini':
            if s.get('path'): specs.append(dict(op='file', path=s['path'], why='Gemini 会话 JSON'))
        else:
            if s.get('path'): specs.append(dict(op='file', path=s['path'], why='导入的记录文件'))
        return specs

    def _products(self, s):
        """Files carrying evidence that this conversation produced them."""
        out = []
        for f in self.atlas.files_for(s):
            if not f.get('attributed'):
                continue
            p = Path(f['path'])
            if sensitive(p) or not p.exists():
                continue
            out.append(dict(path=str(p), size=f.get('size', 0), kind=f.get('kind', ''),
                            name=f.get('name', p.name), evidence=f.get('evidence', '')))
        return out

    def _exclusive(self, s):
        """True when no other indexed conversation shares this working directory."""
        cwd = s.get('cwd')
        if not cwd: return False
        key = normalized(cwd)
        shared = sum(1 for x in self.atlas.sessions.values() if x.get('cwd') and normalized(x['cwd']) == key)
        return shared <= 1

    def _workspace(self, s):
        cwd = s.get('cwd')
        if not cwd: return None
        p = Path(cwd)
        if not p.is_dir() or not p.is_absolute():
            return None
        if (sensitive(p) or real(p)!=normalized(p) or within(self.data_dir,p) or within(self.atlas.home,p)
                or normalized(p) in (normalized(p.anchor), normalized(self.atlas.home))):
            return None
        return dict(path=str(p), size=_size_of(p), exclusive=self._exclusive(s))

    # ---- planning -------------------------------------------------------
    def plan(self, ids, drop_workspace=False, drop_products=True):
        """Describe exactly what a deletion would touch, without touching anything."""
        sessions = []
        for sid in ids:
            try:
                current=self.atlas.get_session(sid)
                if current.get('readonly'):
                    raise PermissionError('此来源为只读，请在原应用内管理记录。')
                sessions.append(current)
            except FileNotFoundError:
                continue
        records, products, workspaces, skipped = [], [], [], []
        seen = set()
        for s in sessions:
            for spec in self._record_specs(s):
                key = (spec['op'], spec.get('path') or '', spec.get('table') or '', spec.get('value') or '')
                if key in seen:
                    continue
                seen.add(key)
                path = spec.get('path')
                if path and sensitive(path):
                    skipped.append(dict(path=path, reason='敏感文件不参与删除'))
                    continue
                records.append(dict(kind=spec['op'], path=path or '', why=spec['why'],
                                    table=spec.get('table', ''), column=spec.get('column', ''),
                                    size=_size_of(path) if path else 0))
            if drop_products:
                for f in self._products(s):
                    if normalized(f['path']) in {normalized(x['path']) for x in products}:
                        continue
                    products.append(dict(f, session=s['id'], session_title=s['title']))
            ws = self._workspace(s) if drop_workspace else None
            if ws and drop_workspace:
                if any(normalized(ws['path']) == normalized(x['path']) for x in workspaces):
                    continue
                if not ws['exclusive']:
                    skipped.append(dict(path=ws['path'], reason='该工作区被多段对话共用，已跳过'))
                    continue
                workspaces.append(dict(ws, session=s['id'], session_title=s['title']))
        return dict(sessions=[dict(id=s['id'], source=s['source'], title=s['title'], cwd=s.get('cwd', ''),
                                   updated=s.get('updated', 0)) for s in sessions],
                    records=records, products=products, workspaces=workspaces, skipped=skipped,
                    drop_workspace=drop_workspace, drop_products=drop_products,
                    totals=dict(sessions=len(sessions), records=len(records),
                                record_bytes=sum(r['size'] for r in records),
                                products=len(products), product_bytes=sum(f['size'] for f in products),
                                workspaces=len(workspaces), workspace_bytes=sum(w['size'] for w in workspaces),
                                skipped=len(skipped)))

    # ---- execution ------------------------------------------------------
    def execute(self, ids, drop_workspace=False, drop_products=True):
        """Move everything the plan lists into the trash, then apply database changes."""
        plan = self.plan(ids, drop_workspace, drop_products)
        if not plan['sessions']:
            raise ValueError('没有找到可删除的对话，索引可能已经刷新')
        with self.lock:
            root = self.trash_dir / _stamp()
            suffix = 1
            while root.exists():
                suffix += 1
                root = self.trash_dir / f'{_stamp()}-{suffix}'
            payload = root / 'payload'
            payload.mkdir(parents=True, exist_ok=True)
            manifest = dict(id=root.name, created=int(time.time()), sessions=plan['sessions'],
                            moves=[], rows=[], dropped_workspace=bool(drop_workspace),
                            dropped_products=bool(drop_products), failures=[])
            index = 0
            targets = [('记录', r['path']) for r in plan['records'] if r['kind'] == 'file']
            if drop_products:
                targets += [('产物', f['path']) for f in plan['products']]
            if drop_workspace:
                targets += [('工作区', w['path']) for w in plan['workspaces']]
            # A product inside a workspace that is itself being dropped needs no second pass.
            for _, path in targets:
                if any(within(path, m['src']) and normalized(path) != normalized(m['src'])
                       for m in manifest['moves'] if Path(m['src']).is_dir()):
                    continue
                source = Path(path)
                if not source.exists() and not source.is_symlink():
                    continue
                # Losing a conversation record is the point; losing an unrelated file is not.
                dest = payload / f'{index:03d}'
                index += 1
                if _move(source, dest):
                    manifest['moves'].append(dict(src=str(source), dst=str(dest), tip=''))
                else:
                    manifest['failures'].append(dict(path=str(source), reason='文件被占用或权限不足'))
            # Database rows are backed up before they change, so undo is exact.
            for sid in [s['id'] for s in plan['sessions']]:
                try:
                    session = self.atlas.get_session(sid)
                except FileNotFoundError:
                    continue
                for spec in self._record_specs(session):
                    if spec['op'] == 'file':
                        continue
                    self._apply_sql(spec, manifest)
            (root / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2, default=encode_blob), encoding='utf-8')
            self._trim()
        self.audit('delete', ', '.join(s['id'] for s in plan['sessions']),
                   'ok' if not manifest['failures'] else 'partial',
                   f'{len(manifest["moves"])} 项移入回收站，{len(manifest["rows"])} 条记录变更')
        if not manifest['moves'] and not manifest['rows']:
            raise ValueError('未能移除任何记录，请刷新以核对文件状态')
        moved = {normalized(m['src']) for m in manifest['moves']}
        if drop_products or drop_workspace:
            gone = [key for key,x in self.atlas.assets.index().items() if normalized(x['path']) in moved or
                    any(normalized(w['path']) in moved and within(x['path'],w['path']) for w in plan['workspaces'])]
            if gone:self.atlas.assets.forget(gone)
        for sid in [s['id'] for s in plan['sessions']]:
            if manifest['failures'] and any(Path(x['path']).exists() for x in self._record_specs(self.atlas.get_session(sid)) if x.get('path')):
                continue
            self.atlas.sessions.pop(sid, None)
            self.atlas.read_cache.pop(sid, None)
        self.atlas.version += 1
        self.atlas.save_index()
        return dict(ok=True, trash=root.name, moved=len(manifest['moves']), rows=len(manifest['rows']),
                    failures=manifest['failures'], totals=plan['totals'],
                    skipped=plan['skipped'], sessions=plan['sessions'])

    def _apply_sql(self, spec, manifest):
        db, table, column, value = spec['db'], spec['table'], spec['column'], spec['value']
        if not within(db, self.atlas.home) and not within(db, self.data_dir):
            manifest['failures'].append(dict(path=db, reason='数据库不在用户目录内，已跳过'))
            return
        con = self._db(db)
        if con is None:
            return
        try:
            rows = [dict(r) for r in con.execute(
                f'SELECT * FROM {table} WHERE {column} = ?', (value,))]
            if not rows:
                return
            if spec['op'] == 'soft':
                manifest['rows'].append(dict(kind='update', db=db, table=table, column=column,
                                             value=value, before=rows, after=None,
                                             why=spec['why']))
                for row in rows:
                    if row.get(spec['mark']):
                        continue
                    con.execute(f'UPDATE {table} SET {spec["mark"]} = ? WHERE {column} = ?',
                                (int(time.time() * 1000), value))
                con.commit()
            else:
                manifest['rows'].append(dict(kind='delete', db=db, table=table, column=column,
                                             value=value, before=rows, after=None, why=spec['why']))
                con.execute(f'DELETE FROM {table} WHERE {column} = ?', (value,))
                con.commit()
        except sqlite3.Error as e:
            manifest['failures'].append(dict(path=db, reason=f'{table}: {e}'))
        finally:
            con.close()

    def _trim(self):
        try:
            dirs = sorted([p for p in self.trash_dir.iterdir() if p.is_dir()],
                          key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            return
        # Keep recoverable skill and app data until explicitly purged.
        for old in dirs[TRASH_KEEP:]:
            try:
                kind=json.loads((old/'manifest.json').read_text('utf8')).get('kind')
            except (OSError,ValueError):
                continue
            if kind not in ('skill','uninstall','clean'):
                shutil.rmtree(old, ignore_errors=True)

    # ---- trash / undo ---------------------------------------------------
    def clean_payload(self,root,manifest=None):
        """Keep moves atomic and validate old payload layouts before restore or purge."""
        import re
        if (root.parent!=self.trash_dir or not re.fullmatch(r'\d{8}-\d{6}-[0-9a-f]{8}',root.name)
                or normalized(root)!=real(root)):
            raise ValueError('清理记录路径无效，请检查 SkillDock 数据目录')
        local=self.atlas.home/'.skilldock/Recycle'/root.name
        legacy=self.atlas.home/'AppData/Local/SkillDock/Recycle'/root.name
        internal=root/'payload'
        # Packaged launchers can virtualize AppData/Local inside their private cache.
        # Our existing per-user .skilldock directory stays outside that namespace.
        path=internal if root.drive.casefold()==self.atlas.home.drive.casefold() else local
        if manifest is not None:
            moves=manifest.get('moves',[])
            if not moves:raise ValueError('清理记录没有存放位置，已保留')
            parents={Path(m['dst']).parent for m in moves}
            if len(parents)!=1 or any(not Path(m['dst']).name.isdecimal() for m in moves):
                raise ValueError('清理记录的存放位置异常，已保留')
            path=next(iter(parents))
            if path not in (local,internal,legacy):
                raise ValueError('清理记录的存放位置不受信任，已保留')
        if normalized(path)!=real(path):
            raise ValueError('回收站目录指向其他位置，已停止操作。请检查 '+str(path.parent))
        return path

    def local_payload(self,root):
        return self.clean_payload(root)

    def trashed(self):
        out = []
        try:
            dirs = sorted([p for p in self.trash_dir.iterdir() if p.is_dir()],
                          key=lambda p: p.stat().st_mtime, reverse=True)
        except OSError:
            return out
        for d in dirs:
            try:
                manifest = json.loads((d / 'manifest.json').read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            out.append(dict(id=manifest.get('id', d.name), created=manifest.get('created', 0),
                            kind=manifest.get('kind', 'sessions'),title=manifest.get('title',''),
                            paths=[m['src'] for m in manifest.get('moves',[])],
                            files=len(manifest.get('files', [])),
                            sessions=manifest.get('sessions', []),
                            moved=len(manifest.get('moves', [])),
                            rows=len(manifest.get('rows', [])),
                            failures=manifest.get('failures', [])))
        return out

    def undo(self, trash_id):
        if not trash_id or trash_id in ('.','..') or Path(trash_id).name!=trash_id:
            raise ValueError('无效的回收站条目')
        root = self.trash_dir / trash_id
        if not within(root,self.trash_dir) or real(root)==real(self.trash_dir):raise ValueError('回收站路径错误')
        if not root.is_dir():
            raise FileNotFoundError('回收站条目不存在')
        try:
            manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'), object_hook=decode_blob)
        except (OSError, ValueError):
            raise ValueError('回收站清单损坏')
        if manifest.get('kind')=='skill':
            self.atlas.skills._require_write()
        payload=self.clean_payload(root,manifest) if manifest.get('kind')=='clean' else None
        restored, failed = [], []
        for move in reversed(manifest.get('moves', [])):
            src, dst = Path(move['src']), Path(move['dst'])
            if not dst.exists() and not dst.is_symlink():
                if payload and not os.path.lexists(src):
                    failed.append(dict(path=str(src),reason='未找到回收站文件，已保留清单'))
                continue
            if src.exists() or src.is_symlink():
                failed.append(dict(path=str(src), reason='原位置已被占用，未覆盖'))
                continue
            if _move(dst, src):
                restored.append(str(src))
            else:
                failed.append(dict(path=str(src), reason='无法移回原位置'))
        for row in manifest.get('rows', []):
            if not within(row['db'], self.atlas.home) and not within(row['db'], self.data_dir):
                failed.append(dict(path=row['db'], reason='数据库不在用户目录内，已跳过'))
                continue
            con = self._db(row['db'])
            if con is None:
                continue
            try:
                cols = list(row['before'][0].keys()) if row['before'] else []
                for old in row['before']:
                    if row['kind'] == 'delete':
                        placeholders = ','.join('?' * len(cols))
                        con.execute(f'INSERT OR REPLACE INTO {row["table"]} ({",".join(cols)}) '
                                    f'VALUES ({placeholders})', [old[c] for c in cols])
                    else:
                        sets = ','.join(f'{c} = ?' for c in cols if c != row['column'])
                        values = [old[c] for c in cols if c != row['column']]
                        con.execute(f'UPDATE {row["table"]} SET {sets} WHERE {row["column"]} = ?',
                                    values + [old[row['column']]])
                con.commit()
            except sqlite3.Error as e:
                failed.append(dict(path=row['db'], reason=f'{row["table"]}: {e}'))
            finally:
                con.close()
        self.audit('undo', trash_id, 'ok' if not failed else 'partial', f'{len(restored)} 项已还原')
        if not failed:
            if payload and payload.parent!=root:
                try:payload.rmdir()
                except (OSError,ValueError):pass
            shutil.rmtree(root, ignore_errors=True)
        archive = getattr(self.atlas, 'assets', None)
        if archive is not None:
            archive.refresh()
        if manifest.get('kind') in ('skill','uninstall'):
            self.atlas.skills.scan()
        else:
            self.atlas.start_scan()
        return dict(ok=not failed, restored=len(restored), restored_paths=restored, failures=failed)

    def purge(self, trash_id):
        if not trash_id or trash_id in ('.','..') or Path(trash_id).name!=trash_id:
            raise ValueError('无效的回收站条目')
        root = self.trash_dir / trash_id
        if not within(root,self.trash_dir) or real(root)==real(self.trash_dir):raise ValueError('回收站路径错误')
        if not root.is_dir():
            raise FileNotFoundError('回收站条目不存在')
        try:manifest=json.loads((root/'manifest.json').read_text('utf8'))
        except (OSError,ValueError):manifest={}
        if manifest.get('kind')=='clean':
            payload=self.clean_payload(root,manifest)
            if payload.parent!=root and payload.exists():shutil.rmtree(payload)
        shutil.rmtree(root, ignore_errors=True)
        self.audit('purge', trash_id, 'ok', '回收站条目已永久移除')
        return dict(ok=True, id=root.name)
