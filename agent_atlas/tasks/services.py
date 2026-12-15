"""Match configured stdio MCP processes, including Python venv launcher pairs."""
from collections import defaultdict
import json
import os
from pathlib import Path
import re
import tomllib
import win32event
import win32process

from .observe import HOME, source, identity
from .commands import argv, bot_label
from .records import db
from .external import Action, fresh_parent, pin, key
from .control import require

CONFIGS={'codex':'.codex/config.toml','claude':'.claude.json','gemini':'.gemini/settings.json'}


def configs():
    items=defaultdict(list)
    for src,name in CONFIGS.items():
        try:
            f=HOME/name
            if not f.is_file() or f.stat().st_size>4_000_000: continue
            text=f.read_text('utf-8-sig')
            data=(tomllib.loads(text).get('mcp_servers',{}) if name.endswith('.toml')
                  else json.loads(text).get('mcpServers',{}))
            for k,v in data.items():
                if not isinstance(v,dict) or not re.fullmatch(r'[\w.-]{1,70}',k): continue
                if v.get('url') or v.get('type','stdio')!='stdio': continue
                cmd=v.get('command')
                args=v.get('args',[])
                if not cmd or not isinstance(cmd,str) or not isinstance(args,list) or not all(isinstance(x,str) for x in args): continue
                items[src].append((k,os.path.normcase(cmd),args))
        except (ValueError,OSError,AttributeError): pass
    # Keep recognizing direct instances from before a route change until they exit.
    from ..mcp import registry,store_path
    for d in registry(store_path(HOME)).values():
        if d['src'] not in CONFIGS:continue
        v=d['original']
        if not isinstance(v.get('command'),str):continue
        item=(d['name'],os.path.normcase(v['command']),v.get('args',[]))
        if item not in items[d['src']]:items[d['src']].append(item)
    return items


def orca_owners():
    owners={}
    try:
        with db('AppData/Roaming/Orca/agent-session-domain.db') as c:
            for pid,start,cwd in c.execute("""SELECT json_extract(record_json,'$.lastRunPlacement.agent.pid'),
                json_extract(record_json,'$.lastRunPlacement.agent.processStartTimeMs'),
                json_extract(record_json,'$.launchDirectory') FROM agent_session_records
                WHERE json_extract(record_json,'$.lastRunPlacement.agent.hostId')='local'"""):
                if isinstance(pid,int) and isinstance(start,(float,int)) and isinstance(cwd,str):
                    if pid not in owners or owners[pid][0]<start/1000: owners[pid]=(start/1000,cwd)
    except Exception: pass
    return owners


def visible_children(rows,r):
    return [v for v in rows.values() if v['ppid']==r['pid'] and v['birth']>=r['birth'] and v['name']!='conhost.exe']


def identify(rows,actions):
    configured=configs()
    owners=orca_owners() if any(source(r)=='orca' for r in rows.values()) else {}
    services=[]
    for r in rows.values():
        if r['name'] not in ('node.exe','python.exe','node_repl.exe','bun.exe') or not r['cmd']: continue
        agent=fresh_parent(rows,r)
        if not agent: continue
        src=(source(agent) or '').removesuffix('-cli').removesuffix('-desktop')
        if src not in configured: continue
        args=argv(r['cmd'])
        matches=[(name,path,flags) for name,path,flags in configured[src] if
                 (path==r['path'] or path in (r['name'],r['name'].removesuffix('.exe'))) and args[1:]==flags]
        if len(matches)!=1: continue
        name,path,flags=matches[0]
        host=fresh_parent(rows,agent)
        owner=src
        label=''
        if host and source(host)=='orca':
            owner='orca'
            start,cwd=owners.get(agent['pid'],(0,''))
            if abs(start-agent['birth'])<.01: label=bot_label(cwd)
        elif host and source(host)=='desk': owner='desk'
        target=r
        chain=[agent]
        children=visible_children(rows,r)
        if (len(children)==1 and r['name']=='python.exe' and children[0]['name']=='python.exe'
                and argv(children[0]['cmd'])[1:]==flags and not visible_children(rows,children[0])):
            target=children[0]
            chain.append(r)
        title=Path(flags[0]).parent.name if len(flags)==1 and Path(flags[0]).is_absolute() else ''
        item=dict(src=owner,agent=src,name=name,title=title[:44],bot=label,owner=agent['pid'],
                  pid=target['pid'],wrapper=r['pid'] if target!=r else None,
                  mb=target['mb']+(r['mb'] if target!=r else 0),cpu=target.get('cpu'),when=target['birth'])
        services.append(item)
        # Offer direct termination only for a single locally configured script, never a shared runtime.
        if (path!=r['path'] or len(flags)!=1 or not re.fullmatch(r'[a-zA-Z]:[\\/].+\.(?:py|js|mjs|cjs)',flags[0],re.I)
            or r['name'] not in ('python.exe','node.exe') or visible_children(rows,target)): continue
        try: handles=[pin(p) for p in [target,*chain]]
        except Exception: continue
        token=key('service',name,[identity(p) for p in [target,*chain]],target['cmd'],r['cmd'])
        actions[token]=Action('service',src,(target,chain),token)
        item['stop']=token
    from ..mcp import sessions,registry,store_path
    folder=store_path(HOME)
    records=registry(folder)
    for live in sessions(folder):
        d=records.get(live['key']);p=rows.get(live['pid'])
        if not d or not p:continue
        child=rows.get(live.get('worker'))
        if child and (child['ppid']!=p['pid'] or child['birth']<p['birth']):child=None
        target=child or p
        scope=live['scope']
        owner='orca' if scope=='orca' or scope.startswith('bot:') else d['src']
        label=bot_label(str(HOME/'.orca/bots'/scope[4:])) if scope.startswith('bot:') else ''
        state='调用中' if live['pending'] else '等待回收' if child else '仅连接 · 未启动服务'
        members=[p]+([child]+visible_children(rows,child) if child else [])
        services.append(dict(src=owner,agent=d['src'],name=d['name'],title=state,bot=label,owner=p['ppid'],
            pid=target['pid'],wrapper=p['pid'] if child else None,mb=sum(m['mb'] for m in members),
            cpu=target.get('cpu'),when=target['birth']))
    return services


def stop(target,chain):
    handles=[pin(p) for p in chain]
    h=pin(target,terminate=True)
    require(all(win32event.WaitForSingleObject(x,0)==258 for x in handles))
    win32process.TerminateProcess(h,1)
    require(win32event.WaitForSingleObject(h,2500)==0,'尚未确认服务进程退出，请刷新核对')
    return '已确认服务进程 '+str(target['pid'])+' 退出。所属应用可能按需重新启动服务。'
