"""Read-only adapters for locally persisted agent conversations."""
from __future__ import annotations

import io
import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone

SOURCES = {
    'codex': ('Codex', '#1b8b71', '会话索引、历史数据库与 rollout；云端未落盘内容不可见'),
    'deepseek': ('DeepSeek Harness', '#5368dc', '本地 session v4 / v3 与投影缓存，支持 Zstandard'),
    'workbuddy': ('WorkBuddy', '#dd8942', '本地 SQLite、项目记录与产物索引'),
    'workbuddy-ai': ('WorkBuddy AI', '#b58a30', '独立安装目录中的本地会话与产物'),
    'doubao': ('豆包', '#426fdf', '本地 Agent trajectory 与任务产物；不包含未落盘的普通云端聊天'),
    'claude': ('Claude Code', '#ba785c', '本地 projects JSONL；不包含 Claude 桌面端云端聊天'),
    'codebuddy': ('CodeBuddy', '#8b69c8', '本地 projects JSONL'),
    'gemini': ('Gemini CLI', '#447cca', '本地 tmp/chat JSON 会话'),
    'imported': ('补充记录', '#6b8291', '手动指定目录中的通用 JSON / JSONL 记录'),
}


from .extended import EXTRA, discover_extra, external_text
SOURCES.update(EXTRA)

def stamp(value):
    if isinstance(value, (int, float)):
        return value / 1000 if value > 100_000_000_000 else float(value)
    if isinstance(value, str):
        try:
            return datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
        except ValueError:
            pass
    return 0.0


def read_json(path, default=None):
    try:
        with Path(path).open(encoding='utf-8-sig') as f:
            return json.load(f)
    except (OSError, ValueError):
        return default if default is not None else {}


@contextmanager
def readonly_db(path):
    con = sqlite3.connect(Path(path).resolve().as_uri() + '?mode=ro', uri=True, timeout=2)
    con.row_factory = sqlite3.Row
    con.execute('PRAGMA query_only=ON')
    try:
        yield con
    finally:
        con.close()


def events(path, head=False):
    """Stream concatenated zstd frames too. Never change a source file."""
    path = Path(path)
    with path.open('rb') as raw:
        if path.suffix in ('.zstd', '.zst'):
            import zstandard
            stream = zstandard.ZstdDecompressor().stream_reader(raw)
        else:
            stream = raw
        with io.TextIOWrapper(stream, encoding='utf-8-sig', errors='replace') as text:
            total = 0
            for n, line in enumerate(text):
                total += len(line)
                if head and (n > 90 or total > 768_000):
                    break
                try:
                    obj = json.loads(line)
                    if isinstance(obj, dict):
                        yield obj
                except (ValueError, TypeError):
                    continue  # A live writer can leave an incomplete trailing line.


def content_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return '\n'.join(filter(None, (content_text(x) for x in value)))
    if isinstance(value, dict):
        if value.get('type') in ('image', 'input_image', 'image_url'):
            return '[图片附件]'
        return content_text(value.get('text') or value.get('content') or '')
    return ''


def clean_prompt(text):
    text = re.sub(r'<system-reminder\b[^>]*>.*?</system-reminder>', '', text, flags=re.S)
    text = re.sub(r'<environment_context>.*?</environment_context>', '', text, flags=re.S)
    return text.strip()


def session(source, sid, title='', cwd='', path='', **kw):
    return dict(id=source + ':' + str(sid), native_id=str(sid), source=source,
                title=title or '未命名会话', cwd=str(cwd or ''), path=str(path or ''),
                created=0, updated=0, archived=False, subagent=False, model='',
                kind='jsonl', **kw)


def discover_codex(home):
    root = Path(os.environ.get('CODEX_HOME', home / '.codex'))
    dbs = sorted(root.glob('state_*.sqlite'), key=lambda x: x.stat().st_mtime, reverse=True)
    found = set()
    if dbs:
        with readonly_db(dbs[0]) as con:
            for row in con.execute('SELECT * FROM threads'):
                r = dict(row)
                sid = r['id']
                s = session('codex', sid, r.get('title'), r.get('cwd'), r.get('rollout_path'))
                s.update(created=stamp(r.get('created_at_ms') or r.get('created_at')),
                         updated=stamp(r.get('recency_at_ms') or r.get('updated_at_ms') or r.get('updated_at')),
                         archived=bool(r.get('archived')), model=r.get('model') or r.get('model_provider', ''),
                         subagent=bool(r.get('agent_role') or r.get('attached_thread_parent_id') or 'subagent' in str(r.get('source'))),
                         history=str(root / 'thread_history_1.sqlite'), kind='codex')
                found.add(sid)
                yield s
    # Orphan rollouts and archived records may be absent from a database.
    for folder in ('sessions', 'archived_sessions'):
        for p in (root / folder).glob('**/*.jsonl'):
            match = re.search(r'([0-9a-f]{8}-[0-9a-f-]{27,})', p.stem)
            if match and match[1] in found:
                continue
            head = list(events(p, head=True))
            meta = next((r.get('payload', {}) for r in head if r.get('type') == 'session_meta'), {})
            sid = meta.get('id') or (match[1] if match else p.stem)
            if sid in found:
                continue
            title = next((clean_prompt(content_text(r.get('payload', {}).get('message')))[:120]
                          for r in head if r.get('type') == 'event_msg' and r.get('payload', {}).get('type') == 'user_message'), '')
            s = session('codex', sid, title, meta.get('cwd'), p)
            s.update(kind='codex', archived=folder == 'archived_sessions',
                     created=stamp(meta.get('timestamp')), updated=p.stat().st_mtime)
            found.add(sid)
            yield s


def discover_deepseek(home):
    root = home / '.dsh'
    cache = root / 'storages/session_projcache/sessions'
    for directory in (root / 'sessions').glob('*/*'):
        if not directory.is_dir():
            continue
        paths = [p for p in directory.glob('session*') if p.is_file() and '.jsonl' in p.name]
        if not paths:
            continue
        p = max(paths, key=lambda x: (int(re.search(r'v(\d+)', x.name)[1]) if re.search(r'v(\d+)', x.name) else 0, x.stat().st_mtime))
        record = read_json(cache / (directory.name + '.json')).get('record', {})
        identity = record.get('identity', {})
        rows = record.get('rows', {})
        val = lambda key, default=None: rows.get(key, {}).get('val', default)
        if not identity:
            try:
                head = list(events(p, head=True))
            except ImportError as e:
                raise RuntimeError('需要安装 zstandard 才能读取 Harness 压缩会话') from e
            identity = next((x for x in head if x.get('type') == 'session'), {})
            title = next((x.get('data', {}).get('title') for x in head if x.get('type') == 'session/title'), '')
        else:
            title = val('title', '')
        sub = val('subagent', {}) or {}
        model = (val('modelSelection', {}) or {}).get('lastUsed', {}) or {}
        s = session('deepseek', directory.name, title, val('workingDirectory') or identity.get('cwd'), p)
        s.update(kind='deepseek', created=stamp(identity.get('createdAt')), updated=p.stat().st_mtime,
                 subagent=bool(sub.get('identity') or identity.get('origin') == 'subagent'), model=model.get('model', ''))
        yield s


def project_records(home, source, dirname):
    root = home / dirname
    metadata = {}
    db = root / 'workbuddy.db'
    if db.exists():
        with readonly_db(db) as con:
            metadata = {r['id']: dict(r) for r in con.execute('SELECT * FROM sessions')}
    paths = list((root / 'projects').glob('*/*.jsonl'))
    if source == 'claude':
        paths += list((root / 'projects').glob('*/*/subagents/*.jsonl'))
    seen = set()
    for p in paths:
        sid = p.stem
        r = metadata.get(sid, {})
        cwd = r.get('cwd', '')
        title = r.get('custom_title') or r.get('title') or ''
        head = list(events(p, head=True))
        for item in head:
            cwd = cwd or item.get('cwd', '')
            if item.get('type') == 'ai-title':
                title = title or item.get('aiTitle', '')
            msg = item.get('message', item)
            if not title and msg.get('role') == 'user':
                title = clean_prompt(content_text(msg.get('content')))[:120]
        if not title:
            title = '子 Agent ' + sid[:10] if 'subagents' in p.parts else '未命名会话'
        s = session(source, sid, title, cwd, p)
        s.update(created=stamp(r.get('created_at') or (head[0].get('timestamp') if head else 0)),
                 updated=stamp(r.get('last_activity_at')) or p.stat().st_mtime,
                 archived=bool(r.get('deleted_at')), subagent='subagents' in p.parts,
                 model=r.get('model') or next((x.get('message', {}).get('model', '') for x in head if x.get('message', {}).get('model')), ''),
                 artifact_index=str(root / 'artifact-index' / (sid + '.json')))
        seen.add(sid)
        yield s
    for sid, r in metadata.items():
        if sid in seen:
            continue
        s = session(source, sid, r.get('custom_title') or r.get('title'), r.get('cwd'))
        s.update(created=stamp(r.get('created_at')), updated=stamp(r.get('last_activity_at') or r.get('updated_at')),
                 archived=bool(r.get('deleted_at')), model=r.get('model', ''),
                 note='索引存在，本机未找到会话正文', artifact_index=str(root / 'artifact-index' / (sid + '.json')))
        yield s


def doubao_roots(home):
    local = Path(os.environ.get('LOCALAPPDATA', home / 'AppData/Local'))
    roots = [p / '.doubao/agent_mode/workspace' for p in (local / 'Doubao/User Data').glob('*') if p.is_dir()]
    roots += [home / '.doubao/agent_mode/workspace', home / 'Doubao']
    return [p for p in roots if (p / '.sessions').is_dir()]


def discover_doubao(home):
    for root in doubao_roots(home):
        for p in (root / '.sessions').iterdir():
            if not p.is_dir():
                continue
            board = p / 'board.md'
            title = ''
            if board.exists():
                for line in board.read_text(encoding='utf-8', errors='replace').splitlines():
                    cells = [x.strip() for x in line.strip('|').split('|')]
                    if len(cells) >= 3 and re.fullmatch('[0-9a-f]{20,}', cells[0]):
                        title = cells[1]
                        break
            trajectories = sorted(p.glob('agents/*/system/trajectory.jsonl'))
            s = session('doubao', p.name, title or ('豆包任务 ' + p.name), root, board)
            s.update(kind='doubao', trajectories=[str(t) for t in trajectories], session_dir=str(p),
                     created=p.stat().st_ctime, updated=max([t.stat().st_mtime for t in trajectories] + [p.stat().st_mtime]),
                     note='本地 Agent 轨迹；普通云端聊天未落盘部分不包含在内')
            yield s


def discover_gemini(home):
    for p in (home / '.gemini/tmp').glob('*/chats/*.json'):
        r = read_json(p)
        messages = r.get('messages', [])
        first = next((content_text(x.get('content')) for x in messages if x.get('type') == 'user'), '')
        s = session('gemini', r.get('sessionId', p.stem), r.get('summary') or first[:120], r.get('cwd', ''), p)
        s.update(kind='gemini', created=stamp(r.get('startTime')), updated=stamp(r.get('lastUpdated')) or p.stat().st_mtime)
        yield s


def discover_imported(root):
    for pattern in ('*.jsonl', '*/*.jsonl', '*.json'):
        for p in root.glob(pattern):
            if p.name.lower() in ('auth.json', 'settings.json', 'package.json', 'config.json'):
                continue
            head = list(events(p, head=True)) if p.suffix == '.jsonl' else []
            doc = read_json(p) if p.suffix == '.json' else {}
            if not head and not (isinstance(doc, dict) and doc.get('messages')):
                continue
            first = next((x for x in head if x.get('role') == 'user' or x.get('message', {}).get('role') == 'user'), {})
            s = session('imported', str(p), doc.get('title') or clean_prompt(content_text(first.get('content', first.get('message', {}).get('content'))))[:120],
                        doc.get('cwd') or first.get('cwd', ''), p)
            s.update(updated=p.stat().st_mtime, kind='generic_json' if p.suffix == '.json' else 'jsonl')
            yield s


def discover(home, source):
    if source in EXTRA:return discover_extra(home,source)
    if source == 'codex': return discover_codex(home)
    if source == 'deepseek': return discover_deepseek(home)
    if source == 'doubao': return discover_doubao(home)
    if source == 'gemini': return discover_gemini(home)
    return project_records(home, source, {'workbuddy': '.workbuddy', 'workbuddy-ai': '.workbuddy-ai',
                                         'claude': '.claude', 'codebuddy': '.codebuddy'}[source])


def transcript(s):
    result, evidence = [], []
    kind = s.get('kind')
    def add(role, text, time=0, label=''):
        if text:
            result.append(dict(role=role, text=text, time=stamp(time), label=label))

    def tool(name, args):
        if isinstance(args, str):
            try: args = json.loads(args)
            except ValueError: args = {'input': args}
        if not isinstance(args, dict): return
        # Only explicit write/edit tool arguments establish a change record.
        if re.search(r'(^|[._/])(write|edit|create|save|apply_patch|multiedit)', name, re.I) or name.lower() in ('write', 'edit', 'writefile', 'editfile', 'multiedit'):
            for key in ('file_path', 'path', 'filePath', 'target_file', 'filename'):
                if isinstance(args.get(key), str): evidence.append((args[key], '记录到写入/编辑调用'))
        patch = args.get('input') or args.get('patch') or ''
        if 'apply_patch' in name and isinstance(patch, str):
            for path in re.findall(r'^\*\*\* (?:Add|Update) File: (.+)$', patch, re.M):
                evidence.append((path.strip(), '记录到补丁调用'))

    def consume(r, label=''):
        typ = r.get('type', '')
        time = r.get('timestamp') or r.get('time') or 0
        if kind == 'deepseek':
            data = r.get('data', {})
            if typ in ('user/message', 'assistant/message'):
                msg = data.get('message', data)
                text = content_text(msg.get('content'))
                role = 'user' if typ == 'user/message' else 'assistant'
                if role == 'user' and text.lstrip().startswith(('Current runtime context.', '<system-reminder>',
                                                               'Time sampled while preparing turn ',
                                                               'The approval policy changed ')):
                    role = 'context'
                add(role, text, time)
            elif typ == 'tool/call':
                tool(data.get('name', ''), data.get('arguments', {}))
                add('tool', str(data.get('arguments', '')), time, data.get('name', '工具'))
            elif typ == 'tool/result':
                add('tool', content_text(data.get('message', {}).get('content')), time, '工具结果')
            return
        if kind == 'codex':
            if typ == 'response_item':
                obj = r.get('payload', {})
                if obj.get('type') == 'message':
                    add(obj.get('role', 'assistant'), content_text(obj.get('content')), time)
                elif obj.get('type') in ('function_call', 'custom_tool_call'):
                    args = obj.get('arguments') or {'input': obj.get('input', '')}
                    tool(obj.get('name', ''), args)
                    add('tool', str(args), time, obj.get('name', '工具'))
                elif obj.get('type') in ('function_call_output', 'custom_tool_call_output'):
                    add('tool', content_text(obj.get('output')), time, '工具结果')
            return
        msg = r.get('message', r)
        role = msg.get('role', '')
        if role in ('user', 'assistant', 'tool'):
            parts = msg.get('content')
            if role == 'user' and isinstance(parts, list):
                # Claude wraps tool results in user envelopes. Keep them out of question navigation.
                outputs = [p for p in parts if isinstance(p, dict) and p.get('type') in ('tool_result','tool-result')]
                for output in outputs:
                    add('tool', content_text(output), time, '工具结果')
                parts = [p for p in parts if p not in outputs]
            text = content_text(parts)
            if role == 'user': text = clean_prompt(text)
            add(role, text, time, label)
            if isinstance(msg.get('content'), list):
                for part in msg['content']:
                    if isinstance(part, dict) and part.get('type') in ('tool_use', 'tool-call'):
                        tool(part.get('name', ''), part.get('input', part.get('arguments', {})))
            for call in msg.get('tool_calls', []):
                fn = call.get('function', {})
                tool(fn.get('name', ''), fn.get('arguments', {}))
                add('tool', json.dumps(fn.get('arguments', {}), ensure_ascii=False), time, fn.get('name', '工具'))
        if typ == 'function_call':
            tool(r.get('name', ''), r.get('arguments', {}))
            add('tool', str(r.get('arguments', '')), time, r.get('name', '工具'))
        if typ == 'function_call_output':
            add('tool', content_text(r.get('output')), time, '工具结果')

    if kind == 'external':
        external_text(s,add)
    elif kind == 'doubao':
        for path in s.get('trajectories', []):
            label = Path(path).parents[1].name
            for r in events(path): consume(r, label)
        if s.get('path') and Path(s['path']).exists():
            add('context', Path(s['path']).read_text(encoding='utf-8', errors='replace'), label='本地任务公告板')
    elif kind in ('gemini', 'generic_json'):
        for r in read_json(s['path']).get('messages', []):
            r = dict(r)
            r['role'] = r.get('role') or ('assistant' if r.get('type') == 'gemini' else r.get('type'))
            consume(r)
    elif s.get('path') and Path(s['path']).is_file():
        for r in events(s['path']): consume(r)

    # Newer Codex chats can use the projection database without a rollout.
    if kind == 'codex' and not any(x['role'] in ('user', 'assistant') for x in result) and Path(s.get('history', '_missing')).exists():
        with readonly_db(s['history']) as con:
            for row in con.execute('SELECT item_json,created_at_ms FROM thread_items WHERE thread_id=? ORDER BY rollout_ordinal', (s['native_id'],)):
                obj = json.loads(row['item_json'])
                typ = obj.get('type')
                if typ in ('userMessage', 'agentMessage'):
                    add('user' if typ == 'userMessage' else 'assistant', content_text(obj.get('content') or obj.get('text')), row['created_at_ms'])
                elif typ == 'fileChange':
                    for change in obj.get('changes', []):
                        if change.get('path'): evidence.append((change['path'], '会话文件变更记录'))
                elif typ == 'commandExecution':
                    add('tool', obj.get('command', '') + '\n' + obj.get('aggregatedOutput', ''), row['created_at_ms'], '终端命令')
    return result, evidence
