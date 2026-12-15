"""Read-only adapters for session databases and local transcripts."""
import json
from pathlib import Path
from urllib.parse import unquote, urlparse
from .catalog import NAMES

STORES={
    'kimi':'.kimi-code/database/session-index-v*.sqlite',
    'opencode':'.local/share/opencode/opencode.db',
    'hermes':'AppData/Local/hermes/state.db',
    'minimax':'.minimax/v2/sqlite/runtime-state.sqlite',
    'antigravity':'.gemini/antigravity/conversation_summaries.db',
    'agy':'.gemini/antigravity-cli/conversation_summaries.db',
    'orca':'AppData/Roaming/orca/agent-session-domain.db',
}
PROJECTS={'qoder':'.qoder','qwenwork':'.qwenworkcn','command':'.commandcode'}
EXTRA={key:(NAMES[key],'#348d94','读取本机保存的会话索引，原始记录只读') for key in [*STORES,*PROJECTS,'factory']}
def discover_extra(home,key):
    from .adapters import project_records,session,readonly_db,stamp,events
    if key in PROJECTS:
        for s in project_records(home,key,PROJECTS[key]):
            if key=='command' and s['path'].endswith('.snapshots.jsonl'):continue
            s['readonly']=True
            yield s
        return
    if key=='factory':
        for p in home.glob('.factory/sessions/*/*.jsonl'):
            x=next(events(p,head=True),{})
            s=session(key,p.stem,x.get('title'),x.get('cwd'),p)
            s.update(updated=p.stat().st_mtime,readonly=True)
            yield s
        return
    paths=sorted(home.glob(STORES[key]),key=lambda p:p.stat().st_mtime,reverse=True)
    if not paths:return
    db=paths[0]
    wires={p.parents[2].name:p for p in home.glob('.kimi-code/sessions/*/*/agents/main/wire.jsonl')} if key=='kimi' else {}
    query={
        'kimi':'select id,title,cwd,created_at,updated_at,archived,parent_id from session_summary',
        'opencode':'select id,title,directory cwd,time_created created_at,time_updated updated_at,parent_id from session',
        'hermes':'select id,title,cwd,started_at created_at,last_activity_at updated_at,model,archived from sessions',
        'minimax':'select session_id id,title,workspace_dir cwd,created_at_ms created_at,updated_at_ms updated_at,archived,parent_session_id parent_id from local_runtime_sessions',
        'orca':'select session_id id,record_json from agent_session_records',
    }.get(key,'select conversation_id id,title,workspace_uris,last_modified_time updated_at,parent_conversation_id parent_id from conversation_summaries')
    with readonly_db(db) as con:
        for row in con.execute(query):
            r=dict(row);sid=str(r['id'])
            if key=='orca':
                extra=json.loads(r['record_json'])
                r.update(title='Orca · '+str(extra.get('provider') or '')+' · '+sid[:8],updated_at=extra.get('updatedAt'),created_at=extra.get('createdAt'))
            if r.get('workspace_uris'):
                try:
                    uri=urlparse(json.loads(r['workspace_uris'])[0])
                    if uri.scheme=='file' and not uri.netloc:
                        r['cwd']=unquote(uri.path).lstrip('/')
                except (ValueError,TypeError,KeyError,IndexError):pass
            s=session(key,sid,r.get('title') or NAMES[key]+' · '+sid[:8],r.get('cwd'),wires.get(sid,''))
            s.update(kind='external',readonly=True,db=str(db),created=stamp(r.get('created_at')),
                     updated=stamp(r.get('updated_at') or r.get('created_at')),archived=bool(r.get('archived')),
                     subagent=bool(r.get('parent_id')),model=r.get('model') or '')
            if key in ('antigravity','agy'):s['note']='来自应用本地摘要，只显示预览片段。'
            if key=='orca':s['note']='Orca 保存了任务索引，正文由对应的 Agent 管理。'
            yield s

def external_text(s,add):
    from .adapters import readonly_db,events,content_text
    key=s['source'];params=(s['native_id'],)
    if key=='kimi':
        if s.get('path') and Path(s['path']).is_file():
            for row in events(s['path']):
                if row.get('type')!='context.append_message':continue
                msg=row.get('message',{})
                if msg.get('role') in ('user','assistant'):
                    add(msg['role'],content_text(msg.get('content')),row.get('time'))
        return
    with readonly_db(s['db']) as con:
        if key=='opencode':
            for r in con.execute("""SELECT m.data md,p.data pd,p.time_created t FROM part p
                JOIN message m ON m.id=p.message_id WHERE p.session_id=? ORDER BY p.time_created,p.id""",params):
                part=json.loads(r['pd'])
                if part.get('type')=='text':add(json.loads(r['md']).get('role','assistant'),part.get('text'),r['t'])
        if key=='hermes':
            for row in con.execute("select role,content,timestamp from messages where session_id=? and role in ('user','assistant') order by timestamp",params):
                add(*row)
        if key=='minimax':
            for row in con.execute('select role,data_json,created_at_ms from local_runtime_message_rows where session_id=? order by created_at_ms',params):
                add(row[0],content_text(json.loads(row[1]).get('msg_content')),row[2])
        if key in ('antigravity','agy'):
            for r in con.execute('select preview from conversation_summaries where conversation_id=?',params):add('context',r[0],label='应用摘要')
