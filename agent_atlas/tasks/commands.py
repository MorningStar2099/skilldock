"""Correlate individual shell calls with live processes. Never send a script to the UI."""
import ctypes as ct
import json
import os
from pathlib import Path
import re
import shlex
import sqlite3
import subprocess
import time
import win32event
import win32process

from .control import require, worker, pid_info
from .observe import HOME, BIN, source, identity, project
from .external import SHELLS, Action, pin, fresh_parent, key
from .records import db

PREFIX='try { [Console]::OutputEncoding=[System.Text.Encoding]::UTF8 } catch {}\n'
PS={'powershell.exe','pwsh.exe'}


def argv(text):
    fn=ct.windll.shell32.CommandLineToArgvW
    fn.restype=ct.POINTER(ct.c_wchar_p)
    n=ct.c_int()
    ptr=fn(text,ct.byref(n))
    if not ptr: return []
    try: return ptr[:n.value]
    finally: ct.windll.kernel32.LocalFree(ct.cast(ptr,ct.c_void_p))


def canonical(args):
    if len(args)<3: return None
    binary=os.path.normcase(args[0])
    flags=[v.lower() for v in args[1:-1]]
    if binary not in SHELLS or flags[-1] not in ('-command','-c','/c'): return None
    if any(v not in ('-noprofile','-noninteractive','-nologo','/d','/s') for v in flags[:-1]): return None
    script=args[-1].replace('\r\n','\n').removeprefix(PREFIX)
    return binary,tuple(flags),script


def bot_label(cwd):
    folder=Path(cwd)
    if folder.parent==HOME/'.orca/bots' and re.fullmatch(r'[\w-]+',folder.name):
        try:
            f=folder/'bot.json'
            if f.resolve().parent==folder and f.stat().st_size<=262144:
                name=json.loads(f.read_text('utf-8-sig')).get('name')
                if isinstance(name,str) and name.strip(): return name[:64]
        except (OSError,ValueError,AttributeError): pass
    return project(cwd)


def running_calls():
    # Only runtime metadata and still-running shell records. Neither chat nor output is read.
    with db('AppData/Roaming/Orca/agent-session-domain.db') as conn:
        query="""SELECT i.session_id,i.item_id,json_extract(i.payload_json,'$.observedAt'),
        json_extract(i.payload_json,'$.body.input.command'),
        json_extract(s.record_json,'$.lastRunPlacement.agent.pid'),
        json_extract(s.record_json,'$.lastRunPlacement.agent.processStartTimeMs'),
        json_extract(s.record_json,'$.launchDirectory'),json_extract(s.record_json,'$.conversationName')
        FROM journal_items i JOIN agent_session_records s ON s.session_id=i.session_id
        WHERE i.kind='tool-call' AND i.lifecycle_state='running' AND i.hidden=0
        AND json_extract(i.payload_json,'$.body.name')='shell'
        AND json_extract(s.record_json,'$.provider')='codex'
        AND json_extract(s.record_json,'$.lastRunPlacement.agent.hostId')='local'
        ORDER BY i.sequence DESC LIMIT 200"""
        for sid,item,when,cmd,pid,start,cwd,chat in conn.execute(query):
            if not (isinstance(cmd,str) and isinstance(when,(int,float)) and isinstance(start,(int,float))): continue
            try: script=canonical(shlex.split(cmd))
            except ValueError: script=None
            name='主聊天' if not chat or chat=='Home' else str(chat)[:48]
            yield dict(owner=pid,birth=start/1000,when=when/1000,pattern=script,
                       bot=bot_label(cwd or ''),chat=name,ref=key(sid,item))


def describe(script):
    files=list(dict.fromkeys(re.findall(r'(?<![\w.-])([\w-]{1,48}\.(?:py|ps1|js|ts|docx|pdf|xlsx|html|md))\b',script,re.I)))
    scripts=[x for x in files if x.endswith(('.py','.ps1','.js','.ts'))]
    export='exportasfixedformat' in script.lower()
    title=('文档检查与 PDF 导出' if scripts else 'Word 文档导出 PDF') if export else '执行脚本' if scripts else '终端命令'
    return title,' · '.join((scripts or files)[:3]),export


def parent_chain(rows,r):
    if r['name'] not in PS|{'cmd.exe'} or r['path'] not in SHELLS: return
    parent=fresh_parent(rows,r)
    if not parent or parent['path']!=os.path.normcase(BIN['codex']): return
    host=fresh_parent(rows,parent)
    if host and source(host)=='orca' and host['name']=='orca.exe':
        return parent,host


def alone(rows,r):
    return not any(v['ppid']==r['pid'] and v['birth']>=r['birth'] and v['name']!='conhost.exe'
                   for v in rows.values())


def match(rows,call):
    parent=rows.get(call['owner'])
    if not parent or abs(parent['birth']-call['birth'])>.01 or not call['pattern']: return []
    found=[]
    for r in rows.values():
        if r['ppid']!=parent['pid'] or abs(r['birth']-call['when'])>4: continue
        chain=parent_chain(rows,r)
        if chain and r['cmd'] and canonical(argv(r['cmd']))==call['pattern']:
            found.append((r,chain))
    return found


def identify(rows,actions):
    if not any(source(r)=='orca' for r in rows.values()): return [],''
    try: calls=list(running_calls())
    except (OSError,sqlite3.Error,ValueError,TypeError):
        return [],'Orca 会话索引暂不可读，已保留进程视图。'
    pairs=[(call,match(rows,call)) for call in calls]
    candidates=[r['pid'] for _,hits in pairs for r,_ in hits]
    out=[]
    for call,hits in pairs:
        title,files,export=describe(call['pattern'][-1] if call['pattern'] else '')
        view=dict(bot=call['bot'],chat=call['chat'],title=title,files=files,export=export,
                  when=call['when'],owner=call['owner'],pid=None,reason='Orca 仍有运行标记，未匹配到唯一在运行的命令')
        out.append(view)
        if len(hits)!=1: continue
        r,chain=hits[0]
        if candidates.count(r['pid'])!=1: continue
        view.update(pid=r['pid'],name=r['name'],mb=r['mb'],cpu=r.get('cpu'),when=r['birth'])
        if not alone(rows,r):
            view['reason']='仍有下属任务，不能单独结束外层命令'
            continue
        try:
            handles=[pin(x) for x in (r,*chain)]
        except Exception:
            view['reason']='无法验证本机用户、进程权限或运行状态'
            continue
        view['reason']=''
        for op in ('cancel','end'):
            token=key(op,call['ref'],[identity(x) for x in (r,*chain)],r['cmd'])
            actions[token]=Action(op,'orca',(r,chain),token)
            view[op]=token
    return sorted(out,key=lambda v:(not v['pid'],v['when'])),''


def execute(op,r,chain):
    # The caller has just re-sampled and re-matched the signed identity and one-time ticket.
    require(op in ('cancel','end'))
    parents=[pin(x) for x in chain]
    h=pin(r,terminate=op=='end')
    require(all(win32event.WaitForSingleObject(p,0)==258 for p in parents))
    if op=='cancel':
        sent=subprocess.run([*worker('signal'),str(r['pid']),str(pid_info(h)[1])],
                            creationflags=subprocess.CREATE_NO_WINDOW,timeout=15)
        require(sent.returncode==0,'未能确认独占控制台，未发送中断。请刷新后核对单条命令。')
        if win32event.WaitForSingleObject(h,2200)==258: return '已请求中断，该命令仍在运行。请稍后刷新核对。'
    else:
        win32process.TerminateProcess(h,1)
        require(win32event.WaitForSingleObject(h,2500)==0,'尚未确认进程退出，请刷新核对')
    return '已确认 PID '+str(r['pid'])+' 退出。Orca 的运行标记可能稍后更新。'
