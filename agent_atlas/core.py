from __future__ import annotations

import hashlib
import json
import mimetypes
import os
import sqlite3
import stat
import threading
import time
import zipfile
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote, urlparse
from xml.etree import ElementTree

from .adapters import SOURCES, discover, discover_imported, read_json, transcript
from .assets import Assets
from .history import History
from .skills import Skills

SKIP_DIRS = {'.git', 'node_modules', '.venv', 'venv', '__pycache__', '.runtime', 'vendor',
             '.next', '.cache', 'Cache', 'Code Cache', '.sessions', '.idea', '.pytest_cache',
             'site-packages', '.mypy_cache', 'blob_storage', '.tox', '.DS_Store'}
IMAGE = {'.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp', '.ico', '.avif'}
VIDEO = {'.mp4', '.webm', '.mov', '.m4v'}
AUDIO = {'.mp3', '.wav', '.ogg', '.m4a', '.flac'}
TEXT = {'.txt', '.md', '.py', '.js', '.ts', '.jsx', '.tsx', '.json', '.yaml', '.yml', '.toml',
        '.css', '.scss', '.html', '.htm', '.csv', '.tsv', '.xml', '.svg', '.log', '.sh', '.ps1',
        '.bat', '.cmd', '.sql', '.rs', '.go', '.java', '.c', '.cpp', '.h', '.srt', '.vtt', '.ini'}


def sensitive(path):
    p = Path(path)
    return (p.name.startswith('.env') or p.suffix.lower() in ('.pem', '.key', '.pfx', '.p12') or
            p.name.lower() in ('auth.json', 'credentials.json', 'credentials.yaml', 'keyblob',
                              '.credentials.yaml', 'cookies', 'login data', 'server.json') or
            any(x.lower() in ('.ssh', '.aws', '.sandbox-secrets') for x in p.parts))


def normalized(path):
    if not path: return ''
    absolute = os.path.abspath(str(path))
    if os.name == 'nt':
        if absolute.startswith('\\\\?\\UNC\\'): absolute = '\\\\' + absolute[8:]
        elif absolute.startswith('\\\\?\\'): absolute = absolute[4:]
    return os.path.normcase(os.path.normpath(absolute))


def file_kind(path):
    ext = Path(path).suffix.lower()
    if ext in IMAGE: return 'image'
    if ext in VIDEO: return 'video'
    if ext in AUDIO: return 'audio'
    if ext == '.pdf': return 'pdf'
    if ext in ('.docx', '.xlsx', '.pptx'): return 'office'
    if ext in TEXT or not ext: return 'text'
    return 'binary'


def describe_file(path, cwd='', evidence='工作区文件', missing=False):
    p = Path(path)
    try:
        info = p.stat()
        size, modified, exists = info.st_size, info.st_mtime, stat.S_ISREG(info.st_mode)
    except OSError:
        size, modified, exists = 0, 0, False
    try: relative = str(p.relative_to(Path(cwd))) if cwd else p.name
    except ValueError: relative = p.name
    return dict(id=hashlib.sha256(normalized(p).encode()).hexdigest()[:24], name=p.name,
                path=str(p), relative=relative, kind=file_kind(p), size=size, modified=modified,
                exists=exists, evidence=evidence, attributed=evidence != '工作区文件')


def walk_workspace(cwd, limit=1800, seconds=2.0):
    if not cwd:
        return dict(files=[], limited=False, reason='此记录没有工作区路径')
    root = Path(cwd)
    if not root.is_absolute() or not root.is_dir():
        return dict(files=[], limited=False, reason='工作区路径不存在或当前不可访问')
    if normalized(root) in (normalized(root.anchor), normalized(Path.home())):
        return dict(files=[], limited=True, reason='工作区为用户目录或磁盘根目录，只显示有明确关联的文件')
    files, limited = [], False
    visited = 0
    start = time.monotonic()
    for base, dirs, names in os.walk(root, followlinks=False):
        visited += 1
        if visited > 500 or time.monotonic() - start > seconds:
            limited = True
            break
        depth = len(Path(base).relative_to(root).parts)
        if depth >= 7 and dirs: limited = True
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not d.startswith('.') and
                         not Path(base, d).is_symlink() and not os.path.isjunction(Path(base, d))) if depth < 7 else []
        for name in sorted(names):
            p = Path(base, name)
            if p.is_symlink() or sensitive(p) or name.endswith(('.pyc', '.lock')):
                continue
            files.append(describe_file(p, cwd))
            if len(files) >= limit or time.monotonic() - start > seconds:
                limited = True
                break
        if len(files) >= limit or time.monotonic() - start > seconds: break
    files.sort(key=lambda x: x['modified'], reverse=True)
    return dict(files=files, limited=limited, reason='已略过依赖、缓存与隐藏目录；大目录采用限量扫描' if limited else '')


class Atlas:
    def __init__(self, data_dir, home=None, defer_inventory=False):
        self.home = Path(home or Path.home())
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.sessions = {}
        self.workspaces = {}
        self.sources = []
        self.scanning = False
        self.progress = ''
        self.last_scan = 0
        self.version = 0
        self.read_cache = {}
        self.config_path = self.data_dir / 'config.json'
        self.extra_roots = read_json(self.config_path).get('extra_roots', [])
        self.index_path = self.data_dir / 'index.sqlite'
        with closing(sqlite3.connect(self.index_path)) as con, con:
            con.execute('CREATE TABLE IF NOT EXISTS snapshot (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
            rows = dict(con.execute("SELECT key,value FROM snapshot WHERE key IN ('last_scan','sources')"))
        try:
            self.last_scan = float(rows.get('last_scan', 0))
            self.sources = json.loads(rows.get('sources', '[]'))
        except ValueError:
            pass
        # Skill matrix shares the data directory but keeps its own inventory.
        self.skills = Skills(self.data_dir, self.home)
        # Batch deletion plans against the same index, and keeps its own trash area.
        self.history = History(self)
        # The artifact explorer reads the same index and deletes through the same trash.
        self.assets = Assets(self)
        from .management import Management
        self.management = Management(self)
        # Overlap decoding the saved snapshot with native WebView startup.
        # This reads the local index only, never the Agent installations or workspaces.
        self.inventory_ready = threading.Event()
        self.inventory_error = None
        if defer_inventory:
            threading.Thread(target=self._read_snapshot, name='dock-cache', daemon=True).start()
        else:
            self._read_snapshot()
            self.await_inventory()

    def _read_snapshot(self):
        try:
            with closing(sqlite3.connect(self.index_path)) as con:
                for key, raw in con.execute("SELECT key,value FROM snapshot WHERE key IN ('sessions','workspaces')"):
                    setattr(self, key, json.loads(raw))
        except ValueError:
            pass
        except Exception as error:
            self.inventory_error = error
        finally:
            self.inventory_ready.set()

    def await_inventory(self):
        self.inventory_ready.wait()
        if self.inventory_error:
            raise self.inventory_error

    def start_scan(self):
        with self.lock:
            if self.scanning: return False
            self.scanning = True
        threading.Thread(target=self._scan, daemon=True, name='atlas-indexer').start()
        return True

    def _scan(self):
        records, statuses = {}, []
        try:
            for source, (name, color, coverage) in SOURCES.items():
                if source == 'imported' and not self.extra_roots: continue
                self.progress = '读取 ' + name
                count, error = 0, ''
                try:
                    streams = [discover_imported(Path(p)) for p in self.extra_roots] if source == 'imported' else [discover(self.home, source)]
                    for stream in streams:
                        for record in stream:
                            records[record['id']] = record
                            count += 1
                except Exception as e:
                    error = f'{type(e).__name__}: {e}'
                statuses.append(dict(id=source, name=name, color=color, count=count,
                                     status='error' if error else ('connected' if count else 'empty'),
                                     coverage=coverage, error=error))
            unique = {normalized(s['cwd']): s['cwd'] for s in records.values() if s['cwd']}
            workspaces = {}
            for n, (key, cwd) in enumerate(unique.items()):
                self.progress = f'扫描工作区 {n + 1} / {len(unique)}'
                # Refresh each unique workspace once; sessions sharing it reuse one inventory.
                workspaces[key] = walk_workspace(cwd)
            # WorkBuddy publishes per-conversation artifact ownership separately.
            for s in records.values():
                linked = {}
                idx = read_json(s.get('artifact_index', '_missing'))
                for a in idx.get('artifacts', []):
                    uri = a.get('uri', '')
                    if not uri.startswith('file:'): continue
                    path = unquote(urlparse(uri).path)
                    if os.name == 'nt' and path.startswith('/') and len(path) > 2 and path[2] == ':': path = path[1:]
                    if not sensitive(path):
                        f = describe_file(path, s['cwd'], '应用产物索引关联')
                        linked[f['id']] = f
                if s.get('kind') == 'doubao':
                    for base, dirs, names in os.walk(s['session_dir']):
                        dirs[:] = [d for d in dirs if d not in ('socket', 'system', 'memory') and not Path(base, d).is_symlink()]
                        for name in names:
                            p = Path(base, name)
                            if name == 'board.md' or sensitive(p): continue
                            f = describe_file(p, s['cwd'], '会话专属目录文件')
                            linked[f['id']] = f
                s['linked_files'] = list(linked.values())
            with self.lock:
                self.sessions, self.workspaces, self.sources = records, workspaces, statuses
                self.last_scan = time.time()
                self.version += 1
                # Bound memory for previously opened conversations.
                self.read_cache.clear()
                self.save_index()
            self.progress = '更新技能与应用'
            try:
                self.skills.scan()
                self.progress = self.skills.error
            except Exception as e:
                self.skills.error = f'{type(e).__name__}: {e}'
        except Exception as e:
            self.progress = '扫描失败：' + str(e)
        finally:
            with self.lock:
                self.scanning = False

    def save_index(self):
        with self.lock, closing(sqlite3.connect(self.index_path)) as con, con:
            for key in ('sessions', 'workspaces', 'sources', 'last_scan'):
                con.execute('INSERT OR REPLACE INTO snapshot VALUES (?,?)',
                            (key, json.dumps(getattr(self, key), ensure_ascii=False)))

    def files_for(self, s):
        workspace = self.workspaces.get(normalized(s['cwd']), {})
        files = {f['id']: f for f in workspace.get('files', [])}
        for f in s.get('linked_files', []): files[f['id']] = f
        cached = self.read_cache.get(s['id'])
        if cached:
            for f in cached.get('linked', []): files[f['id']] = f
        return sorted(files.values(), key=lambda f: (not f['attributed'], -f['modified']))

    def workspace_summary(self):
        groups = {}
        with self.lock:
            for session in self.sessions.values():
                if not session.get('cwd'):
                    continue
                key = normalized(session['cwd'])
                ws = self.workspaces.get(key, {})
                item = groups.setdefault(key, dict(key=key, path=session['cwd'], id=session['id'],
                                                   name=Path(session['cwd']).name or session['cwd'],
                                                   sources=[], sessions=0, files=len(ws.get('files', [])),
                                                   updated=0, limited=ws.get('limited', False),
                                                   reason=ws.get('reason', '')))
                item['sessions'] += 1
                if session['source'] not in item['sources']:
                    item['sources'].append(session['source'])
                if session['updated'] > item['updated']:
                    item.update(updated=session['updated'], id=session['id'])
        return dict(items=sorted(groups.values(), key=lambda x: -x['updated']))

    def export_markdown(self, sid):
        data = self.detail(sid, limit=10**9)
        root = self.data_dir / 'exports'
        root.mkdir(exist_ok=True)
        dest = root / f'Agent-Atlas-{time.time_ns()}.md'
        with dest.open('x', encoding='utf-8') as file:
            file.write('# ' + data['session']['title'] + '\n\n')
            for msg in data['messages']:
                file.write('## ' + (msg.get('label') or msg['role']) + '\n\n' + msg['text'] + '\n\n')
            if data['note']:
                file.write(data['note'])
        return dest

    def _session_index(self):
        """Compute file counts and searchable metadata once per index revision."""
        key = (self.last_scan, self.version, len(self.sessions), len(self.workspaces))
        if getattr(self, '_summary_key', None) == key:
            return self._summaries
        from collections import Counter
        hidden = self.management.hidden_ids('session')
        sessions = sorted((s for k,s in self.sessions.items() if k not in hidden),
                          key=lambda x: x.get('updated') or 0, reverse=True)
        paths = {cwd: normalized(cwd) for cwd in {s['cwd'] for s in sessions}}
        shared = Counter(normalized(s['cwd']) for s in self.sessions.values() if s['cwd'])
        inventory = {}
        unique = {f['id'] for w in self.workspaces.values() for f in w.get('files', [])}
        rows = []
        for s in sessions:
            path = paths[s['cwd']]
            cached = self.read_cache.get(s['id'], {})
            refs = s.get('linked_files') or []
            unique.update(f['id'] for f in refs)
            if path not in inventory:
                w = self.workspaces.get(path, {})
                ordered = sorted(w.get('files', []), key=lambda f: (not f['attributed'], -f['modified']))
                inventory[path] = (ordered, sum(f['attributed'] for f in ordered),
                                   ' '.join(f['name'] for f in ordered).casefold(),
                                   Path(s['cwd']).name or s['cwd'] or '未指定项目')
            files, linked, names, project = inventory[path]
            if refs or cached.get('linked'):
                files = self.files_for(s)
                linked = sum(f['attributed'] for f in files)
                names = ' '.join(f['name'] for f in files).casefold()
            item = {k: v for k, v in s.items() if k not in ('linked_files', 'trajectories')}
            ws = self.workspaces.get(path, {})
            item.update(files=files[:8], file_count=len(files), linked_count=linked,
                        workspace_shared=shared.get(path, 0), inventory=ws.get('reason', ''),
                        limited=ws.get('limited', False))
            text = ' '.join(str(s.get(k) or '') for k in ('title', 'cwd', 'model', 'native_id')).casefold()
            rows.append((item, path or ':none:', project, text, names, cached.get('search_text', '')))
        self._summaries = rows, len(shared), len(unique)
        self._queries = {}
        self._summary_key = key
        return self._summaries

    def overview(self, q='', source='all', scope='all', offset=0, limit=80,
                 sort='updated', direction='desc', after=0, before=0, min_files=0, has='', project=''):
        with self.lock:
            all_rows, workspaces, file_count = self._session_index()
            q = q.casefold().strip()
            flags = {x.strip().lower() for x in str(has or '').split(',') if x.strip()}
            query = (q, source, scope, sort, direction, after, before, min_files, has, project)
            if query not in self._queries:
                projects, result = {}, []
                wanted = set(str(source).split(',')) if source not in ('all', '') else None
                for s, key, name, meta, names, content in all_rows:
                    if wanted and s['source'] not in wanted: continue
                    if scope == 'main' and s.get('subagent'): continue
                    if scope == 'writable' and s.get('readonly'): continue
                    if scope == 'active' and s.get('archived'): continue
                    if after and (s.get('updated') or 0) < after: continue
                    if before and (s.get('updated') or 0) > before: continue
                    if 'subagent' in flags and not s.get('subagent'): continue
                    if 'archived' in flags and not s.get('archived'): continue
                    if 'workspace' in flags and not s.get('cwd'): continue
                    if scope == 'files' and not s['file_count']: continue
                    if s['file_count'] < min_files: continue
                    if 'products' in flags and not s['linked_count']: continue
                    if q and q not in meta and q not in names and q not in content: continue
                    if key not in projects: projects[key] = dict(path=key, name=name, count=0)
                    projects[key]['count'] += 1
                    if not project or project == key: result.append(s)
                keys = {'updated': lambda x: x.get('updated') or 0,
                        'created': lambda x: x.get('created') or 0,
                        'title': lambda x: x['title'].casefold(),
                        'files': lambda x: (x['file_count'], x.get('updated') or 0),
                        'source': lambda x: (x['source'], -(x.get('updated') or 0)),
                        'workspace': lambda x: x.get('cwd', '').casefold()}
                result.sort(key=keys.get(sort, keys['updated']), reverse=str(direction).lower() != 'asc')
                if len(self._queries) >= 12: self._queries.pop(next(iter(self._queries)))
                self._queries[query] = result, list(projects.values())
            result, projects = self._queries[query]
            return dict(projects=projects, sessions=result[offset:offset+limit], total=len(result), all_count=len(all_rows),
                        workspace_count=workspaces, file_count=file_count, sources=list(self.sources),
                        scanning=self.scanning, progress=self.progress, last_scan=self.last_scan, version=self.version,
                        next_offset=offset+limit if offset+limit < len(result) else None,
                        sort=sort, direction=direction, has=sorted(flags))

    def get_session(self, sid):
        with self.lock:
            if sid not in self.sessions: raise FileNotFoundError('会话已不在当前索引中')
            return dict(self.sessions[sid])

    def detail(self, sid, offset=0, limit=100, compact=False):
        s = self.get_session(sid)
        paths = [s['path']] if s.get('path') else []
        paths += s.get('trajectories', [])
        if s.get('history'): paths.append(s['history'])
        if s.get('db'): paths.append(s['db'])
        signature = [(p, Path(p).stat().st_mtime_ns if Path(p).exists() else 0) for p in paths]
        with self.lock: cached = self.read_cache.get(sid)
        if not cached or cached['signature'] != signature:
            messages, evidence = transcript(s)
            linked = []
            for path, why in dict.fromkeys(tuple(pair) for pair in evidence):
                p = Path(path)
                if not p.is_absolute():
                    if not s['cwd']: continue
                    p = Path(s['cwd']) / p
                if not sensitive(p): linked.append(describe_file(p, s['cwd'], why))
            questions = []
            for index, m in enumerate(messages):
                if m['role'] != 'user': continue
                text = m['text'].strip()
                if not text or (text.startswith(('<environment_context>', '<turn_aborted>', '<permissions instructions>',
                        '<app-context>', '# AGENTS.md instructions for ', '<subagent_notification>', '<system-reminder>'))
                        and '# My request:' not in text):
                    m['role'] = 'context'
                    continue
                short = text.split('# My request:', 1)[-1].strip() or text
                questions.append(dict(index=index, title=' '.join(short[:240].split())))
            cached = dict(signature=signature, revision=str(time.monotonic_ns()), questions=questions, messages=messages, linked=linked,
                          search_text='\n'.join(x['text'] for x in messages if x['role'] in ('user', 'assistant')).casefold())
            with self.lock:
                # Bound long transcripts as well as the number of sessions.
                cached['weight'] = sum(len(x['text']) for x in messages)
                self.read_cache.pop(sid, None)
                weight = cached['weight'] + sum(x['weight'] for x in self.read_cache.values())
                while self.read_cache and (len(self.read_cache) >= 24 or weight > 32000000):
                    weight -= self.read_cache.pop(next(iter(self.read_cache)))['weight']
                self.read_cache[sid] = cached
                self.version += 1
        # Message pagination stays inside the fixed inspector, never navigates away.
        messages = cached['messages']
        with self.lock: files = self.files_for(s)
        page = messages[offset:offset+limit]
        if compact:
            def preview(m):
                length = 1200 if m['role'] in ('user', 'assistant') else 0
                if len(m['text']) <= length: return m
                return dict(m, text=m['text'][:length], deferred=True)
            page = [preview(m) for m in page]
        return dict(session={k:v for k,v in s.items() if k not in ('linked_files', 'trajectories')},
                    questions=cached['questions'], messages=page, message_count=len(messages),
                    file_count=len(files), files=[] if compact else files, revision=cached['revision'],
                    next_offset=offset+limit if offset+limit < len(messages) else None,
                    note=s.get('note', '') or ('' if messages else '本机未找到可读取的会话正文'))

    def message(self, sid, index, revision):
        with self.lock:
            entry = self.read_cache.get(sid)
            if not entry or entry['revision'] != revision or not 0 <= index < len(entry['messages']):
                raise ValueError('会话已更新，请重新打开')
            return entry['messages'][index]

    def file_by_id(self, sid, fid):
        s = self.get_session(sid)
        with self.lock: files = self.files_for(s)
        f = next((f for f in files if f['id'] == fid), None)
        if not f: raise FileNotFoundError('文件不属于当前会话已发现的工作区或关联产物')
        p = Path(f['path'])
        if sensitive(p) or not p.is_file(): raise FileNotFoundError('文件已移动、删除或无法预览')
        # Reject symlink/junction escapes from inventory paths after scanning.
        if normalized(p.resolve()) != normalized(p): raise PermissionError('链接文件不能在此读取')
        return f

    def preview(self, sid, fid):
        f = self.file_by_id(sid, fid)
        p = Path(f['path'])
        result = dict(file=f)
        kind = f['kind']
        if kind in ('text',):
            with p.open('rb') as stream: raw = stream.read(350_001)
            try: text = raw[:350_000].decode('utf-8-sig')
            except UnicodeDecodeError:
                try: text = raw[:350_000].decode('gb18030')
                except UnicodeDecodeError: text = raw[:350_000].decode('utf-8', errors='replace')
            result.update(text=text.replace('\r\n', '\n'), truncated=len(raw) > 350_000)
        elif kind == 'office':
            names = {'.docx': ['word/document.xml'], '.xlsx': ['xl/sharedStrings.xml'], '.pptx': []}[p.suffix.lower()]
            with zipfile.ZipFile(p) as archive:
                if p.suffix.lower() == '.pptx': names = sorted(n for n in archive.namelist() if n.startswith('ppt/slides/slide') and n.endswith('.xml'))
                paragraphs = []
                for name in names:
                    try: info = archive.getinfo(name)
                    except KeyError: continue
                    if info.file_size > 12_000_000: raise ValueError('文档文字部分过大，请用原应用查看')
                    tree = ElementTree.fromstring(archive.read(name))
                    paragraphs.extend(e.text for e in tree.iter() if e.tag.rsplit('}', 1)[-1] in ('t', 'v') and e.text)
                result.update(text='\n'.join(paragraphs)[:350_000] or '此文档没有可提取的文字。',
                              note='Office 文字预览；版式、公式与图表请使用原应用查看')
        return result

    def add_root(self, root):
        p = Path(root).expanduser()
        if not p.is_absolute() or not p.is_dir(): raise ValueError('请输入存在的绝对目录路径')
        if normalized(p) in (normalized(p.anchor), normalized(self.home)):
            raise ValueError('请选择具体的会话记录目录')
        if str(p) not in self.extra_roots:
            self.extra_roots.append(str(p))
            self.config_path.write_text(json.dumps({'extra_roots': self.extra_roots}, ensure_ascii=False, indent=2), encoding='utf-8')
        self.start_scan()
