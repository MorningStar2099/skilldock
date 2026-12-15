"""Local MCP configuration and discovery. Requests refer only to inventory IDs."""
from pathlib import Path
import sys, os, time, json, re, secrets, hashlib, subprocess, threading, queue
from dataclasses import dataclass
import win32crypt, win32api, win32event
import tomlkit

class Problem(ValueError):pass
def check(ok,msg='配置已变化，请刷新后再试'):
    if not ok:raise Problem(msg)

def digest(b):return hashlib.sha256(b).hexdigest()
def seal(obj):return win32crypt.CryptProtectData(json.dumps(obj,ensure_ascii=False).encode(),None,None,None,None,1)
def unseal(b):return json.loads(win32crypt.CryptUnprotectData(b,None,None,None,1)[1])
def unique(pairs):
    a=dict(pairs)
    check(len(pairs)==len(a),'配置包含重复字段，已保留原文件')
    return a

def replace(path,raw,old=None):
    path.parent.mkdir(exist_ok=True,parents=True)
    check(not path.is_symlink() and not path.is_junction(),'不修改链接文件')
    tmp=path.with_name(path.name+'.'+secrets.token_hex(8)+'.tmp')
    try:
        with tmp.open('xb') as out:
            out.write(raw);out.flush();os.fsync(out.fileno())
        if old is not None: check(path.read_bytes()==old)
        os.replace(tmp,path)
    finally:tmp.unlink(missing_ok=True)

@dataclass
class Source:
    id:str
    label:str
    brand:str
    path:Path
    table:str='mcpServers'
    def parse(self,raw):
        text=raw.decode('utf-8-sig')
        if self.id=='codex':
            doc=tomlkit.parse(text); data=doc.unwrap()
        else:doc=data=json.loads(text,object_pairs_hook=unique)
        check(isinstance(data,dict) and isinstance(data.get(self.table,{}),dict),'配置结构无法识别')
        return doc,data.get(self.table,{})
    def change(self,raw,name,item):
        doc,old=self.parse(raw)
        if self.table not in doc:doc[self.table]={}
        table=doc[self.table]
        if self.id=='codex':
            if name not in table:table[name]={}
            for k in ('command','args','enabled'):
                if k in item:
                    if old.get(name,{}).get(k)!=item[k]: table[name][k]=item[k]
                elif k in table[name]:del table[name][k]
            text=tomlkit.dumps(doc)
        else:
            if item is None:table.pop(name,None)
            else:table[name]=item
            text=json.dumps(doc,ensure_ascii=False,indent=2,allow_nan=False)+'\n'
        b=(b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b'')+text.encode('utf-8')
        _,after=self.parse(b)
        check(after.get(name)==item,'写入前的配置校验失败')
        return b

def resolve_exe(cmd):
    if not isinstance(cmd,str):return ''
    if cmd in ('node','node.exe'):cmd=str(Path(os.getenv('ProgramFiles',r'C:\Program Files'))/'nodejs/node.exe')
    p=Path(cmd)
    if not re.match(r'^[a-zA-Z]:[\\/]',cmd) or p.suffix.lower()!='.exe' or not p.is_file():return ''
    return str(p)

def transport(src,d):
    if not isinstance(d,dict):return '',[]
    cmd=d.get('command')
    args=d.get('args',[])
    if src.id=='opencode' and isinstance(cmd,list) and cmd:cmd,args=cmd[0],cmd[1:]
    if not isinstance(args,list) or not all(type(a)==str for a in args):return '',[]
    return cmd,args

def catalog(exe,args,item):
    check(Path(exe).is_file(),'启动文件不可用')
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(('PYTHONHOME','PYTHONPATH','_PYI_','NODE_OPTIONS','ELECTRON_RUN_AS_NODE'))}
    for k,v in (item.get('env') or item.get('environment') or {}).items():
        check(isinstance(k,str) and isinstance(v,str) and '$'+'{' not in v,'动态环境变量服务请使用常驻模式')
        env[k]=v
    env['PYTHONIOENCODING']='utf-8'
    cwd=item.get('cwd') or str(Path.home())
    check(re.match(r'^[a-zA-Z]:[\\/]',cwd) and Path(cwd).is_dir(),'启动目录不可用')
    p=subprocess.Popen([exe,*args],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,cwd=cwd,creationflags=subprocess.CREATE_NO_WINDOW)
    lines=queue.Queue(maxsize=128)
    def read():
        try:
            while True:
                line=p.stdout.readline(8*1024*1024)
                if not line:break
                lines.put_nowait(line)
        except (OSError,ValueError,queue.Full):pass
        finally:
            try:lines.put_nowait(None)
            except queue.Full:pass
    threading.Thread(target=read,daemon=True).start()
    deadline=time.monotonic()+25
    def ask(method,params,seq):
        packet={'jsonrpc':'2.0','method':method,'params':params}
        if seq:packet['id']=seq
        p.stdin.write(json.dumps(packet).encode()+b'\n');p.stdin.flush()
        if not seq:return
        while True:
            try:line=lines.get(timeout=max(.01,deadline-time.monotonic()))
            except queue.Empty:raise Problem('工具发现超时，已保留现有设置')
            check(line,'服务在响应前退出，已保留现有设置')
            try:r=json.loads(line)
            except ValueError:continue
            if not isinstance(r,dict) or r.get('id')!=seq or 'method' in r:continue
            check(isinstance(r.get('result'),dict),'该服务不支持离线工具列表，请使用常驻模式')
            return r['result']
    try:
        init=ask('initialize',dict(protocolVersion='2025-06-18',capabilities={},clientInfo={'name':'SkillDock','version':'1.0'}),1)
        ask('notifications/initialized',{},None)
        check('tools' in init.get('capabilities',{}),'该服务未提供工具列表')
        out={'initialize':init}
        for i,(cap,method,field) in enumerate([('tools','tools/list','tools'),('resources','resources/list','resources'),('resources','resources/templates/list','resourceTemplates'),('prompts','prompts/list','prompts')],2):
            if cap not in init['capabilities']:continue
            result=ask(method,{},i)
            check(isinstance(result.get(field),list) and not result.get('nextCursor'),'分页或动态工具目录不支持按需启动')
            out[method]=result
        check(0<len(out['tools/list']['tools']) and len(json.dumps(out))<4_000_000,'工具目录为空或过大')
        return out
    finally:
        try:p.stdin.close()
        except OSError:pass
        try:p.wait(4)
        except subprocess.TimeoutExpired:p.terminate();p.wait(3)
        p.stdout.close()

def packaged_bridge():
    if getattr(sys,'frozen',False):return Path(sys._MEIPASS)/'skilldock-mcp.exe'
    return Path(__file__).resolve().parents[1]/'mcp_bridge/target/release/skilldock-mcp.exe'

def store_path(home):
    return home/'.skilldock/MCP'

def key_for(src,name):
    return digest((str(src.path).lower()+'\0'+name).encode())[:32]

def registry(folder):
    state={}
    for f in folder.glob('*.bin'):
        try:
            if not re.fullmatch('[a-f0-9]{32}',f.stem) or f.stat().st_size>12_000_000:continue
            d=unseal(f.read_bytes())
            if d['key']==f.stem:state[f.stem]=d
        except Exception:continue
    return state

def sessions(folder):
    for f in folder.glob('active-*.json'):
        try:
            if f.stat().st_size>2048:continue
            v=json.loads(f.read_bytes())
            if f.name!='active-%s.json'%v['pid']:continue
            h=win32api.OpenProcess(0x101000,False,v['pid'])
            from .tasks.control import pid_info
            _,_,path=pid_info(h)
            if win32event.WaitForSingleObject(h,0)==258 and Path(path).parent==folder and Path(path).name.startswith('skilldock-mcp-'):
                yield v
        except Exception:continue

def targets(src,home):
    base=[dict(id='default',name=src.label,icon=src.brand)]
    if src.id=='codex':
        base.extend([dict(id='desktop',name='Codex 桌面端',icon='codex'),dict(id='cli',name='Codex CLI',icon='codex'),dict(id='orca',name='Orca 全部 Codex 助手',icon='orca')])
        for f in sorted((home/'.orca/bots').glob('*/bot.json')):
            try:
                if f.stat().st_size>262144 or f.resolve()!=f:continue
                bot=json.loads(f.read_text('utf-8-sig'))
                if bot.get('agent')=='codex':base.append(dict(id='bot:'+f.parent.name,name=str(bot['name'])[:64],icon='orca'))
            except Exception:continue
    return base

def sources(h):
    known=[
        ('codex','Codex 公共配置','codex','.codex/config.toml','mcp_servers'),
        ('claude','Claude Code','claude','.claude.json'),
        ('claude-desktop','Claude 桌面端','claude','AppData/Roaming/Claude/claude_desktop_config.json'),
        ('agy','Antigravity CLI','antigravity','.gemini/config/mcp_config.json'),
        ('gemini','Gemini CLI','gemini','.gemini/settings.json'),
        ('antigravity','Antigravity','antigravity','.gemini/antigravity/mcp_config.json'),
        ('kimi','Kimi','kimi','.kimi/mcp.json'),
        ('kimi-code','Kimi Code','kimi','.kimi-code/mcp.json'),
        ('cursor','Cursor','cursor','.cursor/mcp.json'),
        ('codebuddy','CodeBuddy','codebuddy','.codebuddy/mcp.json'),
        ('qoder','Qoder','qoder','.qoder/mcp.json'),
        ('trae','TRAE','trae','.trae/mcp.json'),
        ('windsurf','Windsurf','windsurf','.codeium/windsurf/mcp_config.json'),
        ('opencode','OpenCode','opencode','.config/opencode/opencode.json','mcp'),
        ('vscode','VS Code','vscode','AppData/Roaming/Code/User/mcp.json','servers')]
    for ident,label,brand,path,*table in known:
        if (h/path).is_file():yield Source(ident,label,brand,h/path,*table)
    for path in (h/'.dsh/mcp').glob('*/mcp-config.json'):
        yield Source('dsh-'+path.parent.name,'DeepSeek · '+path.parent.name,'dsh',path)
    for path in (h/'.workbuddy/connectors').glob('*/mcp.json'):
        yield Source('wb-'+path.parent.name,'WorkBuddy 连接器','workbuddy',path)

def remember(d,raw,changed):
    # Keep only reverse edits inside the DPAPI record. Never restore an unrelated revision.
    import difflib
    base=original_bytes(d,raw)
    if base is None:
        if d.get('undo'):return
        base=raw
    before=base.decode('utf-8').splitlines(True)
    after=changed.decode('utf-8').splitlines(True)
    if len(after)+len(before)>12000:return
    edits=[[i,j,''.join(before[a:b])] for op,i,j,a,b in difflib.SequenceMatcher(None,after,before).get_opcodes() if op!='equal']
    if len(json.dumps(edits))<1000000:d['undo']={'hash':digest(changed),'edits':edits}

def original_bytes(d,raw):
    undo=d.get('undo')
    if not undo or undo['hash']!=digest(raw):return None
    lines=raw.decode('utf-8').splitlines(True)
    for i,j,old in reversed(undo['edits']):lines[i:j]=[old]
    return ''.join(lines).encode('utf-8')

def policy(d,scope):
    rules=d['rules']
    return rules.get(scope) or (rules.get('orca') if scope.startswith('bot:') else None) or rules['default']

def simplified(source,name):
    return {'jianying_studio':'剪映 MCP 整合版','creation_studio':'超级创作台','jianying':'剪映 MCP','lovart':'Lovart','node_repl':'Node 运行环境','chrome-devtools':'Chrome 开发者工具'}.get(name,name)

def assess(src,name,d):
    origin=d['original']
    cmd,args=transport(src,origin)
    exe=resolve_exe(cmd)
    remote=bool(origin.get('url') or origin.get('httpUrl') or origin.get('serverUrl'))
    reserved=name=='node_repl' or (src.id.startswith('wb-') and type(origin.get('disabled'))!=bool) or (not cmd and not remote)
    script=bool(exe and args and re.match(r'^[A-Za-z]:[\\/]',args[0]) and Path(args[0]).is_file() and Path(args[0]).suffix.lower() in ('.py','.cjs','.js','.mjs') and Path(exe).name.lower() in ('node.exe','python.exe'))
    return dict(remote=remote,locked=reserved,lazy=script and not reserved and not remote,cmd=Path(cmd).name if isinstance(cmd,str) else '',entry=str(args[0]) if script else '')

class Manager:
    def __init__(self,home=None,bridge=None):
        self.home=home or Path.home()
        self.folder=store_path(self.home)
        self.bridge=bridge or packaged_bridge()
        self.lock=threading.Lock()

    def inventory(self):
        records=registry(self.folder)
        active=list(sessions(self.folder))
        items={};apps=[];warnings=[]
        for src in sources(self.home):
            try:
                check(src.path.stat().st_size<=6_000_000 and src.path.resolve()==src.path)
                raw=src.path.read_bytes()
                _,table=src.parse(raw)
                for d in records.values():
                    if d['src']==src.id and d['applied'] is None and d['name'] not in table:
                        table[d['name']]=None
                scopes=targets(src,self.home);rows=[]
                for name,current in table.items():
                    if not isinstance(name,str) or len(name)>128:continue
                    key=key_for(src,name)
                    saved=records.get(key)
                    conflict=saved is not None and current!=saved['applied']
                    if current is not None and not isinstance(current,dict):continue
                    if not saved and current is None:continue
                    default='off' if current and (current.get('enabled') is False or current.get('disabled') is True) else 'on'
                    state=saved or dict(src=src.id,key=key,name=name,original=current,applied=current,rules={'default':dict(mode=default,seconds=300)},catalog={})
                    info=assess(src,name,state)
                    if not saved and info['cmd'].lower().startswith('skilldock-mcp-'):conflict=True
                    if conflict:info['locked']=True
                    ver=digest(raw+(self.folder/(key+'.bin')).read_bytes() if saved else raw)
                    rows.append(dict(key=key,name=name,title=simplified(src,name),version=ver,rules=state['rules'],
                        shareable=src.id=='codex' and info['lazy'] and not info['locked'] and set(state['original'])<=set(('args','command','enabled')) and len(state['original'].get('args',[]))==1,
                        managed=bool(saved),conflict=conflict,tools=len(state['catalog'].get('tools/list',{}).get('tools',[])),
                        active=[{k:v.get(k) for k in ('scope','pid','worker','last','pending')} for v in active if v['key']==key],**info))
                    items[key]=(src,raw,state,rows[-1],scopes)
                apps.append(dict(id=src.id,version=digest(raw),brand=src.brand,label=src.label,targets=scopes,rows=rows))
            except Exception:warnings.append(src.label+' 配置暂不可读，已跳过')
        return dict(apps=apps,warnings=warnings),items

    def add(self,data,items):
        check(set(data)=={'op','key','scope','mode','version','seconds','dest','destVersion'})
        check(data['scope']=='default' and data['mode']=='lazy' and type(data['seconds'])==int and data['seconds'] in (60,180,300,600,900,1800))
        check(data['dest'] in ('claude','opencode','agy','gemini','cursor','claude-desktop'))
        _,_,source,row,_=items[data['key']]
        check(row['shareable'] and data['version']==row['version'])
        dest=next(src for src in sources(self.home) if src.id==data['dest'])
        raw=dest.path.read_bytes()
        check(digest(raw)==data['destVersion'] and dest.path.resolve()==dest.path)
        name=source['name']
        key=key_for(dest,name)
        check(name not in dest.parse(raw)[1] and key not in items)
        exe=resolve_exe(source['original']['command'])
        args=source['original']['args']
        result=catalog(exe,args,{})
        binary=self.bridge.read_bytes()
        route=self.folder/('skilldock-mcp-'+digest(binary)[:12]+'.exe')
        self.folder.mkdir(parents=True,exist_ok=True)
        check(self.folder.resolve()==self.folder)
        if not route.exists():replace(route,binary)
        check(route.read_bytes()==binary)
        if dest.id=='opencode':
            original=dict(type='local',command=[exe,*args],enabled=True)
            item=dict(type='local',command=[str(route),key],enabled=True)
        else:
            original=dict(command=exe,args=args)
            item=dict(command=str(route),args=[key])
        state=dict(src=dest.id,key=key,name=name,original=original,applied=item,added=True,
                   rules={'default':dict(mode='lazy',seconds=data['seconds'])},exe=exe,args=args,catalog=result)
        changed=dest.change(raw,name,item)
        remember(state,raw,changed)
        path=self.folder/(key+'.bin')
        check(not path.exists())
        replace(path,seal(state))
        try:replace(dest.path,changed,raw)
        except Exception:
            path.unlink(missing_ok=True)
            raise
        return {'message':'已接入，重新连接后生效。'}

    def call(self,data):
        with self.lock:
            view,items=self.inventory()
            if data=={'op':'state'}:return view
            if data.get('op')=='add':
                return self.add(data,items)
            check(set(data)=={'op','key','version','scope','mode','seconds'} and data['op']=='set','无效的设置')
            key=data['key'];mode=data['mode'];scope=data['scope'];sec=data['seconds']
            check(type(key)==str and key in items)
            src,raw,d,row,scopes=items[key]
            check(row['version']==data['version'])
            check(len(data['scope'])<160 and isinstance(mode,str),'无效的设置')
            check(not row['locked'],'配置受保护或已经被外部修改')
            check(scope in [a['id'] for a in scopes] and mode in ('on','off','lazy','inherit','restore','rescan'))
            check(type(sec)==int and sec in (60,180,300,600,900,1800))
            name=d['name'];item=d['original'].copy();rules=d['rules']
            path=self.folder/(key+'.bin')
            if mode=='restore':
                check(row['managed'] and scope=='default')
                changed=original_bytes(d,raw) or src.change(raw,name,None if d.get('added') else item)
                replace(src.path,changed,raw)
                path.unlink(missing_ok=True)
                return {'message':'已恢复原始配置，新连接生效'}
            if mode=='inherit':
                check(scope!='default');rules.pop(scope,None)
            elif mode=='rescan':
                check(row['lazy'] and row['managed'])
                d['catalog']={}
            else:
                check(mode!='lazy' or row['lazy'],'该服务暂不支持按需启动')
                check(scope=='default' or row['lazy'],'此服务只能修改公共开关')
                rules[scope]=dict(mode=mode,seconds=sec)
            on=rules['default']['mode']!='off'
            lazy=any(v['mode']=='lazy' for v in rules.values())
            routed=lazy or len(rules)>1
            if routed:
                check(row['lazy'],'无法核实本机启动入口')
                cmd,args=transport(src,item)
                d.update(exe=resolve_exe(cmd),args=args)
                if lazy and not d['catalog']:
                    d['catalog']=catalog(d['exe'],args,item)
                self.folder.mkdir(parents=True,exist_ok=True)
                check(self.folder.resolve()==self.folder,'不向链接目录写入')
                binary=self.bridge.read_bytes()
                route=self.folder/('skilldock-mcp-'+digest(binary)[:12]+'.exe')
                if not route.exists():replace(route,binary)
                check(digest(route.read_bytes())==digest(binary),'连接程序完整性校验失败')
                if src.id=='opencode':item['command']=[str(route),key]
                else:item.update(command=str(route),args=[key])
                on=True
            if src.id in ('codex','opencode'):
                if not on or 'enabled' in item:item['enabled']=on
            elif src.id.startswith('wb-'):item['disabled']=not on
            elif not on:item=None
            elif 'disabled' in item:item['disabled']=False
            elif 'enabled' in item:item['enabled']=True
            d['applied']=item
            changed=src.change(raw,name,item) if item!=row_current(raw,src,name) else raw
            previous=path.read_bytes() if path.exists() else None
            check(digest(raw+(previous or b''))==row['version'])
            check(src.path.read_bytes()==raw)
            remember(d,raw,changed)
            replace(path,seal(d),previous)
            try:
                if changed!=raw:replace(src.path,changed,raw)
            except Exception:
                if previous is not None:replace(path,previous)
                else:path.unlink(missing_ok=True)
                raise
            return {'message':'已保存，新连接生效。现有任务不受影响。'}

def row_current(raw,src,name):
    return src.parse(raw)[1].get(name)
