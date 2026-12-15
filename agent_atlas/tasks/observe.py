"""本地只读采样。命令行仅用于短暂分类，不进入网页或文件。"""
from pathlib import Path
from collections import Counter
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import time
import urllib.parse
import winreg
from contextlib import closing
from win32com.client import GetObject, Dispatch

HOME = Path.home()
LOCAL = HOME / 'AppData/Local'
DEEP = LOCAL / 'Programs/deepseek harness'
APPS = {
    'desk': 'Codex 桌面', 'anti': 'Antigravity 桌面', 'codex': 'codex CLI',
    'agy': 'agy CLI', 'dsh': 'DeepSeek Harness', 'demo': '本地演练', 'orca':'Orca', 'kimi-cli':'Kimi CLI', 'hermes-cli':'Hermes CLI','claude-cli':'Claude Code CLI'
}
BIN = {
    'claude-cli':HOME/'AppData/Roaming/npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe',
    'kimi-cli': HOME/'.kimi-code/bin/kimi.exe', 'hermes-cli': LOCAL/'hermes/bin/hermes.exe',
    'codex': LOCAL/'Programs/OpenAI/Codex/bin/codex.exe',
    'agy': LOCAL/'agy/bin/agy.exe',
    'anti': LOCAL/'Programs/antigravity/Antigravity.exe',
    'dsh': DEEP/'DeepSeek Harness.exe'
}
DSH_CMD = DEEP/'resources/runtime/cli/bin/dsh.cmd'
DSH_CLI = DEEP/'resources/app.asar/dsh/node_modules/@deepseek-ai/dsh-desktop-host/lib/cli.js'
NAMES = {'codex.exe','agy.exe','deepseek harness.exe','chatgpt.exe','antigravity.exe',
         'language_server.exe','codex-exec-server.exe','codex-code-mode-host.exe','codex-windows-sandbox-service.exe'}
ORCA = {'orca.exe','orca-terminal-host.exe','orca-sidecar.exe'}
HELPERS = {'node_repl.exe','conhost.exe','codex-code-mode-host.exe','codex-exec-server.exe',
           'codex-windows-sandbox-service.exe','codex-computer-use-swift.exe','language_server.exe'}
RUNTIMES = {'node.exe','python.exe','pythonw.exe','powershell.exe','pwsh.exe','cmd.exe','deno.exe','bun.exe'}
UNKNOWN = '项目未知'
salt = os.urandom(16)


def tag(value):
    return hashlib.blake2s(str(value).encode('utf8','replace'),key=salt,digest_size=6).hexdigest()


def project(raw):
    if not isinstance(raw,str):
        return UNKNOWN
    raw = urllib.parse.unquote(raw.removeprefix('file:///')).removeprefix('\\\\?\\')
    if not re.match('^[a-zA-Z]:[\\\\/]',raw):
        return UNKNOWN
    p = Path(raw)
    return ('本地目录' if p == HOME or not p.name else p.name[:45]) + ' · ' + tag(os.path.normcase(p))[:4]


def stamp(s):
    d = dt.datetime.strptime(s[:21],'%Y%m%d%H%M%S.%f')
    return d.replace(tzinfo=dt.timezone(dt.timedelta(minutes=int(s[21:])))).timestamp()


EXACT={}
SCRIPTS={}
def configure(programs):
    from ..catalog import PRODUCTS
    EXACT.clear()
    SCRIPTS.clear()
    for ident,brand,desktop,*_ in PRODUCTS:
        for path in desktop.split('|'):
            if not path.lower().endswith('.exe') or '*' in path: continue
            path=HOME/path
            src=ident+'-desktop'
            APPS[src]=brand+' 桌面'
            EXACT[os.path.normcase(path)]=src
            NAMES.add(path.name.lower())
    for program in programs:
        if not program.get('verified'): continue
        p=Path(program['path'])
        if not p.is_absolute() or not p.drive.endswith(':'): continue
        typ=program['kind']
        src=program['id']+'-'+typ
        APPS.setdefault(src,program['name']+(' 桌面' if typ=='desktop' else ' CLI'))
        if p.suffix.lower()=='.exe' and 'uninstall' not in p.name.lower():
            EXACT[os.path.normcase(p)]=src
            NAMES.add(p.name.lower())
        elif typ=='cli' and p.suffix.lower()=='.cmd' and p.parent==HOME/'AppData/Roaming/npm':
            try:
                shim=p.read_bytes()[:8192].decode('utf8','replace')
                for script in re.findall(r'%dp0%[\\/](node_modules[\\/][^"\r\n]+)',shim,re.I):
                    key=os.path.normcase(p.parent/script)
                    if key.endswith('.exe'):
                        EXACT[key]=src
                        NAMES.add(Path(key).name)
                    else: SCRIPTS[key]=src
            except OSError: pass
    for src in ('kimi-cli','hermes-cli','claude-cli'):
        if BIN[src].is_file():
            EXACT[os.path.normcase(BIN[src])]=src
            NAMES.add(BIN[src].name.lower())
    NAMES.update(ORCA|{'node_repl.exe','node.exe','kimi.exe','hermes.exe'})

def sample():
    wmi = GetObject('winmgmts:root/cimv2')
    fields = 'Name,ProcessId,ParentProcessId,ExecutablePath,CreationDate,WorkingSetSize,KernelModeTime,UserModeTime'
    rows = {}
    for x in wmi.ExecQuery('SELECT '+fields+' FROM Win32_Process','WQL',48):
        try:
            pid = int(x.ProcessId)
            if not pid or not x.CreationDate:
                continue
            rows[pid] = dict(pid=pid,ppid=int(x.ParentProcessId),name=x.Name.lower(),path=(x.ExecutablePath or '').lower(),
                birth=stamp(x.CreationDate),mb=round(int(x.WorkingSetSize or 0)/1048576,1),
                ticks=(int(x.KernelModeTime or 0)+int(x.UserModeTime or 0))/1e7,cmd='')
        except (TypeError,ValueError,OverflowError):
            continue
    # Only request command lines for recognized executables and their runtimes.
    related={i for i,r in rows.items() if r['name'] in NAMES and (source(r) or r['name']=='node.exe')}
    for _ in range(30):
        more={i for i,r in rows.items() if r['ppid'] in related}-related
        if not more: break
        related.update(more)
    targets=[i for i in related if rows[i]['name'] in NAMES|RUNTIMES]
    for start in range(0,len(targets),40):
        wanted = ' OR '.join('ProcessId='+str(i) for i in targets[start:start+40])
        for x in wmi.ExecQuery('SELECT ProcessId,CreationDate,CommandLine FROM Win32_Process WHERE '+wanted,'WQL',48):
            r = rows.get(x.ProcessId)
            if r and x.CreationDate and r['birth']==stamp(x.CreationDate):
                r['cmd'] = x.CommandLine or ''
    return rows


def source(r):
    n, p, c = r['name'],r['path'],r['cmd'].lower()
    if n=='chatgpt.exe' and '\\windowsapps\\openai.codex_' in p: return 'desk'
    if n=='antigravity.exe' and p==str(BIN['anti']).lower(): return 'anti'
    if n=='deepseek harness.exe' and p==str(BIN['dsh']).lower(): return 'dsh'
    if n=='agy.exe' and p==str(BIN['agy']).lower(): return 'agy'
    if n=='language_server.exe' and '\\antigravity\\resources\\bin\\' in p: return 'anti'
    if n=='codex.exe' and ('\\openai\\codex\\' in p or '\\.codex\\' in p or '\\openai.codex_' in p):
        return 'codex'
    if n in HELPERS and n.startswith('codex-') and ('\\codex\\' in p or '\\.codex\\' in p):
        return 'codex'
    if n=='cmd.exe' and str(DSH_CMD).lower() in c: return 'dsh'
    if n=='orca.exe' and (p==os.path.normcase(LOCAL/'Programs/orca/Orca.exe') or
            re.fullmatch(re.escape(os.path.normcase(LOCAL))+r'\\orca\\daemon-host-profiles\\[a-f0-9]+\\[\d.]+\\build-[a-f0-9]+\\orca\.exe',p)):
        return 'orca'
    if n=='node.exe':
        m=re.match(r'^\s*(?:"[^"]+"|\S+)\s+(?:"([^"]+)"|(\S+))',c)
        if m: return SCRIPTS.get(os.path.normcase(m[1] or m[2]))
    return EXACT.get(p)


def role(r):
    n,c = r['name'],r['cmd']
    args = re.sub(r'^\s*(?:"[^"]+"|\S+)\s*','',c).lower()
    if n in HELPERS or re.search(r'(?:^|\s)--type=',args): return '辅助'
    if n=='codex.exe':
        if not c: return '未知'
        if re.match(r'^(?:-c\s+(?:"[^"]*"|\S+)\s+)*(app-server|exec-server|mcp-server|proxy|daemon)\b',args):
            return '辅助'
        if re.match(r'^(?:(?:-c |--cd[ =])(?:"[^"]+"|\S+)\s+)?(exec|review|resume|e)(?:\s|$)',args): return '任务'
        return '终端' if not args else '未知'
    if n=='agy.exe':
        if not c: return '未知'
        if re.match(r'^(serve|daemon|acp|remote-control|mic-serve)\b',args): return '辅助'
        if re.match(r'^(?:-p\s+|--prompt[= ])\S',args): return '任务'
        return '终端' if not args else '未知'
    if n=='deepseek harness.exe' and 'dsh-desktop-host\\lib\\cli.js' in args:
        if re.search(r'cli\.js"?\s+(?:--profile[ =])?headless\s+',args): return '任务'
        return '终端'
    if n in ('chatgpt.exe','antigravity.exe','deepseek harness.exe'):
        return '宿主' if c else '未知'
    src=source(r) or ''
    if src=='orca' or src.endswith('-desktop'): return '宿主'
    if src.endswith('-cli'): return '终端'
    if n in RUNTIMES and re.search(r'(?:\\|/|^|\s)(?:[^\s\\/:]*[-_])?mcp(?:[\s/\\._-]|$)|\bdaemon\b',args):
        return '辅助'
    return '未知'


def explicit_project(r):
    if r['name'] not in ('codex.exe','agy.exe'): return UNKNOWN
    # Only a leading explicit directory flag. Text embedded in prompts is not a project.
    m = re.match(r'^\s*(?:"[^"]+"|\S+)\s+(?:exec\s+)?(?:-C |--cd[ =]|--cwd[ =])(?:"([^"]+)"|(\S+))',r['cmd'])
    return project(m[1] or m[2]) if m else UNKNOWN


def identity(r):
    return (r['pid'],r['birth'],r['path'])


class Monitor:
    def __init__(self):
        self.previous = {}
        self.seen = {}
        self.at = 0

    def scan(self,rows,owners,now):
        old,self.previous = self.previous,{}
        elapsed,self.at = now-self.at,now
        parents,children = {},{}
        for i,r in rows.items():
            j = r['ppid']
            if j!=i and j in rows and rows[j]['birth']<=r['birth']:
                parents[i]=j
                children.setdefault(j,[]).append(i)
            k=identity(r)
            self.previous[k]=r['ticks']
            r['cpu']=round(max(0,r['ticks']-old[k])*100/elapsed/(os.cpu_count() or 1),2) if k in old and elapsed>0 else None
            r['role']=role(r)
        active,seen,groups = set(),{},[]
        def lineage(pid):
            out=[]
            while pid and pid not in out:
                out.append(pid)
                pid=parents.get(pid)
            return out
        chains={i:lineage(i) for i in rows}
        def walk(i,depth,g):
            if i in active or depth>70: return
            r=rows[i]
            active.add(i)
            if r['path']:
                seen[identity(r)]=(g['source'],g['project'],g['orca'],i in parents or '疑似残留' in g['risks'])
            if g['managed']=='demo' and r['name']=='python.exe': r['role']='任务'
            if g['managed'] and owners[i][3]==i: r['role']='任务'
            g['nodes'].append(dict(pid=i,ppid=r['ppid'],name=r['name'],role=r['role'],depth=depth,
                            cpu=r['cpu'],mb=r['mb'],age=max(0,int(now-r['birth']))))
            for child in children.get(i,[]):
                if owners.get(child)!=owners.get(i): continue
                item=rows[child]
                if not g['managed'] and not g['orca'] and source(item) and item['role'] in ('任务','终端'):
                    continue
                walk(child,depth+1,g)
        def group(i,src,proj,orca,left=False,managed=None):
            r=rows[i]
            why = ['父进程 PID '+str(r['ppid'])+' · '+('创建时间顺序有效' if i in parents else '父链无法验证')]
            if orca: why.append('Orca 宿主受保护，已核验的单条命令可在上方管理')
            if i in parents and rows[parents[i]]['name'] in ('openfilm.exe','code.exe','chatgpt.exe','antigravity.exe'):
                why.append('上级应用 '+rows[parents[i]]['name'])
            if r['name']=='agy.exe' and re.search(r'\bagy(?:\.exe)?"?\s+acp\b',r['cmd'],re.I):
                why.append('ACP 编辑器连接，不能据此推断正在执行对话')
            if managed: why.append('独立 Windows 作业对象，成员身份已核验')
            elif r['role']=='辅助': why.append('基础服务或辅助组件，可服务多个会话')
            elif r['role']=='宿主': why.append('应用入口，子进程数量不等于任务数量')
            elif r['role']=='未知': why.append('仅能确认进程来源，工作状态未知')
            if left: why.append('此前采样已验证该来源，原父链已断开，可能是独立常驻服务')
            g=dict(key=managed or tag(identity(r)),source=src,project=proj,orca=orca,managed=managed,
                   role='托管' if managed else r['role'],title=r['name'],why=why,risks=['疑似残留'] if left else [],nodes=[])
            walk(i,0,g)
            groups.append(g)
            return g
        # An owned tree can be underneath the launcher. Never infer ownership from ancestry.
        for i in sorted(owners,key=lambda p:len(chains.get(p,[]))):
            if i in active or i not in rows: continue
            key,src,proj,root=owners[i]
            existing=next((g for g in groups if g['managed']==key),None)
            if existing: walk(i,0,existing)
            else: group(i,src,proj,False,root not in owners,key)
        for i in sorted(rows,key=lambda p:len(chains[p])):
            if i in active: continue
            r=rows[i]
            if os.getpid() in chains[i] and not (r['ppid']==os.getpid() and r['role']=='宿主'): continue
            src=source(r)
            before=self.seen.get(identity(r))
            orca=any(rows[x]['name'] in ORCA for x in chains[i])
            if before and before[3] and i not in parents and r['path']:
                group(i,before[0],before[1],before[2] or orca,True)
            elif src:
                ancestor=next((source(rows[p]) for p in chains[i][1:] if source(rows[p]) in ('desk','anti','dsh')),None)
                group(i,ancestor or src,explicit_project(r),orca)
        self.seen=seen
        counts=Counter()
        for g in groups:
            root=rows[g['nodes'][0]['pid']]
            if not g['managed'] and not g['orca'] and g['role']=='任务' and root['cmd']:
                g['_sig']=tag((root['path'],root['cmd']))
                counts[g['_sig']]+=1
        for g in groups:
            if counts[g.pop('_sig',None)]>1:
                g['risks'].append('可能重复')
                g['why'].append('独立任务的程序路径与完整启动参数一致，实际意图未知')
        return groups

