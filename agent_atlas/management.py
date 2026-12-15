"""Two-step local management. Never execute paths or shell text supplied by the UI."""
from __future__ import annotations
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from .catalog import PRODUCTS, NAMES, inventory
from .history import _stamp
from .paths import normalized, real, within, is_link, sensitive
from .skills import _row_id, _hash_file, read_skill_text

CATALOG = {p[0]:p for p in PRODUCTS}
NPM = {
    'claude':'@anthropic-ai/claude-code','opencode':'opencode-ai','minimax':'@minimax-ai/code',
    'codebuddy':'@tencent-ai/codebuddy-code','doubao':'@bytedance/doubao-cli',
    'command':'command-code','agent-browser':'agent-browser','codex':'@openai/codex',
    'gemini':'@google/gemini-cli','qwen-cli':'@qwen-code/qwen-code','openclaw':'openclaw',
    'copilot':'@github/copilot','factory':'@factory/cli',
}
CACHE_NAMES = {'cache','caches','tmp','temp','logs','log','gpucache','code cache','crashpad',
               'shadercache','cacheddata','dawncache','crashreports','dumps','.cache'}
PROTECTED = {'auth','credentials','secrets','tokens','keys','keychain','login data','cookies',
             'auth.json','oauth.json','credentials.json','token.json','tokens.json','.git','.env'}
def locked(p):
    return (is_link(p) or sensitive(p) or p.name.casefold() in PROTECTED or
            bool(getattr(p.lstat(),'st_file_attributes',0)&0x400))

def stamp_tree(path, cleanup=False, workspaces=None):
    """Fingerprint every entry without following reparse points."""
    digest=hashlib.sha256()
    count=size=0
    todo=[path]
    while todo:
        p=todo.pop()
        if locked(p) or (workspaces and normalized(p) in workspaces):
            raise ValueError('包含链接、工作区或凭据')
        st=p.lstat()
        digest.update(repr((str(p),st.st_ino,st.st_size,st.st_mtime_ns)).encode())
        if p.is_dir():
            todo.extend(sorted(p.iterdir()))
        else:
            if cleanup and p.suffix.lower() in ('.exe','.dll','.msi','.com','.sys'):
                raise ValueError('含程序组件')
            count+=1
            size+=st.st_size
    return digest.hexdigest(),size,count

def registered(key):
    if os.name!='nt':return []
    import winreg
    result=[]
    names=[NAMES[key]]+{'maibot':['MaiBot OneKey'],'trae-cn':['Trae CN'],'qwen':['Qianwen'],
                      'coze':['Coze','扣子'],'qwenwork':['QwenWorkCN'],'ego':['ego lite']}.get(key,[])
    for hive in (winreg.HKEY_CURRENT_USER,winreg.HKEY_LOCAL_MACHINE):
        for branch in (r'SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall',r'SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall'):
            try:
                with winreg.OpenKey(hive,branch) as reg:
                    for n in range(winreg.QueryInfoKey(reg)[0]):
                        try:
                            with winreg.OpenKey(reg,winreg.EnumKey(reg,n)) as entry:
                                name=winreg.QueryValueEx(entry,'DisplayName')[0].strip()
                                if not any(re.fullmatch(re.escape(label)+r'(?:\s+v?\d[\d.]*.*)?',name,re.I) for label in names):
                                    continue
                                result.append('')
                                result[-1]=winreg.QueryValueEx(entry,'UninstallString')[0]
                        except OSError:continue
            except OSError:continue
    return result

def npm_package(key, launcher, home):
    pkg=NPM.get(key)
    prefix=home/'AppData/Roaming/npm'
    if not pkg or normalized(launcher.parent)!=normalized(prefix) or launcher.suffix.lower() not in ('.cmd','.ps1',''):
        return
    root=prefix/'node_modules'/pkg
    try:
        meta=json.loads((root/'package.json').read_text('utf8'))
        if meta.get('name')!=pkg or not within(root,prefix/'node_modules'):return
        if not re.fullmatch(r'[a-z0-9@/_.-]+',pkg):return
        if ('node_modules/'+pkg+'/') not in launcher.read_text('utf8',errors='replace').replace('\\','/'):return
        node=Path(os.environ.get('ProgramFiles',r'C:\Program Files'))/'nodejs/node.exe'
        npm=node.parent/'node_modules/npm/bin/npm-cli.js'
        if not node.is_file() or not npm.is_file():return
        return [str(node),str(npm),'uninstall','--global','--ignore-scripts','--no-audit','--no-fund',
                '--prefix',str(prefix),pkg]
    except (ValueError,OSError):return

def uninstaller(row, home, entries):
    key=row['id']
    launcher=Path(row['path'])
    if row['kind']=='cli':
        npm=npm_package(key,launcher,home)
        if npm:return 'npm',npm
        single={'agy':'AppData/Local/agy/bin/agy.exe','kimi':'.kimi-code/bin/kimi.exe'}
        if (key in single and normalized(launcher)==normalized(home/single[key]) and launcher.is_file()
                and real(launcher)==normalized(launcher) and not locked(launcher)):
            return 'standalone',[str(launcher)]
    elif launcher.is_file():
        for line in entries:
            match=re.fullmatch(r'\s*(?:"([^"]+\.exe)"|([^"]+?\.exe))(?:\s+.*)?',line,re.I)
            if not match:continue
            exe=Path(match[1] or match[2])
            if not re.fullmatch(r'unins(?:tall(?:er)?(?:[ -].*)?|\d+)\.exe',exe.name,re.I):continue
            if not exe.is_absolute() or not exe.is_file() or is_link(exe):continue
            if normalized(exe.parent)!=normalized(launcher.parent) or real(exe)!=normalized(exe):continue
            args=[]
            if key=='marvis':
                # Keep the two registered interactive-entry arguments, never silent switches.
                extra=line[match.end(1 if match[1] else 2):].lstrip('"').strip()
                if extra:
                    if not re.fullmatch(r'--oem-uninstall=[01]\s+--uninstall-entry=\d{1,3}',extra):continue
                    args=extra.split()
            return 'installer',[str(exe),*args]
    return 'windows',[]

class Management:
    def __init__(self, atlas):
        self.a=atlas
        self.pending={}
        self.lock=threading.RLock()
        self.hidden=atlas.data_dir/'hidden.json'
        try:self.hidden_rows=json.loads(self.hidden.read_text('utf8'))
        except (ValueError,OSError):self.hidden_rows={}

    def hidden_ids(self,kind):
        return {r['id'] for r in self.hidden_rows.values() if r['type']==kind}

    def visibility(self, kind, ident, restore=False):
        with self.lock:
            if kind not in ('session','skill'):raise ValueError('类型不支持')
            rows=self.hidden_rows.copy()
            key=kind+':'+ident
            if restore:rows.pop(key,None)
            else:
                if kind=='session':
                    title=self.a.get_session(ident)['title']
                else:
                    x=self.a.skills._resolve(ident)
                    if not x:raise ValueError('技能已更新')
                    ident=_row_id(x['name'])
                    key=kind+':'+ident
                    title=x['name']
                rows[key]=dict(type=kind,id=ident,title=title)
            tmp=self.hidden.with_suffix('.tmp')
            tmp.write_text(json.dumps(rows,ensure_ascii=False),'utf8')
            tmp.replace(self.hidden)
            self.hidden_rows=rows
            self.a.version+=1
            return dict(note='已恢复显示' if restore else '已隐藏，可在回收站的「已隐藏」中恢复')

    def program(self, key, kind, ref):
        if key not in CATALOG:raise ValueError('无法识别此应用')
        programs,_=inventory(self.a.home)
        candidates=[x for x in programs if x['id']==key]
        row=next((x for x in candidates if x['kind']==kind and normalized(x['path'])==normalized(ref)),None)
        if not row:raise ValueError('安装状态已变，请先手动刷新')
        return row,candidates

    def managed_user(self,agent,cell,folder):
        # Only direct skill leaves in recognized user-data roots, never bundled application code.
        if agent=='local' and cell.get('origin')=='local' and self.a.home==Path.home():
            return any(within(folder,p) and real(folder)!=real(p) for p in CATALOG['local'][5].split('|'))
        if cell.get('origin') in ('copy','user'):
            from .library import destinations
            if any(agent==a and real(folder.parent)==real(p) and normalized(p)==real(p)
                   for a,p,_ in destinations(self.a.skills)):return True
        if cell.get('origin')!='user' or agent not in ('qwen','orca'):return False
        base=self.a.home/CATALOG[agent][4]
        return (folder.parent.name=='skills' and within(folder,base)
                and any(normalized(folder.parent)==normalized(p) for p in self.a.skills.extra.get(agent,[])))

    def skill_choices(self, ident):
        sk=self.a.skills
        sk._require_write()
        r=sk._resolve(ident)
        if not r:raise ValueError('技能已更新，请刷新')
        items=[]
        for record in list(sk.skills.values()):
            if record['name'].casefold()!=r['name'].casefold():continue
            folder=Path(record['source_dir'])
            agent=record['agent']
            cell=record['cells'].get(agent,{})
            extra_user=self.managed_user(agent,cell,folder)
            if cell.get('origin') in ('builtin','plugin','shared'):continue
            if (cell.get('readonly') and not extra_user) or len(record['origins'])!=1 or cell.get('kind')=='symlink':continue
            if real(folder)!=normalized(folder) or not folder.is_dir():continue
            if not extra_user and not any(within(folder,b) and real(folder)!=real(b) for b in sk.store.allowed_roots()+[sk.store.store_dir]):continue
            if any(real(folder)==real(b) for b in sk.store.allowed_roots()):continue
            doc,_=read_skill_text(folder)
            if not doc or _hash_file(doc)!=record['content_hash']:continue
            if not extra_user:sk._guard(folder)
            try:signature,size,count=stamp_tree(folder,workspaces={normalized(x['cwd']) for x in self.a.sessions.values() if x.get('cwd')})
            except (OSError,ValueError):continue
            items.append(dict(path=str(folder),label=NAMES.get(agent,agent),agent=agent,
                              signature=signature,size=size,count=count,cache=False))
        if not items:raise ValueError('此版本由应用管理、目录受保护或内容已更改。可刷新后重试，或仅隐藏。')
        return r['name'],items

    def clean_choices(self, row, candidates, entries):
        home=self.a.home
        key=row['id']
        if any(x['verified'] for x in candidates) or entries:
            raise ValueError('检测到安装信息，不能作为残留数据清理。请先刷新并核对安装状态。')
        if row['kind']=='unknown':
            base=Path(row['path'])
            if base.name!='skills' or base.parent.parent!=home or not base.parent.name.startswith('.'):
                raise ValueError('无法确认数据目录')
        else:
            data=CATALOG[key][4]
            if not data:raise ValueError('不能确认独立数据目录，已保留')
            base=home/data
        if (not base.is_dir() or normalized(base)!=normalized(row['path']) or real(base)!=normalized(base)
                or not within(base,home) or real(base)==real(home) or locked(base) or within(self.a.data_dir,base)):
            raise ValueError('数据目录不存在、包含链接或归属不明确，请手动刷新')
        workspaces={normalized(s['cwd']) for s in self.a.sessions.values() if s.get('cwd')}
        if normalized(base) in workspaces:raise ValueError('该目录正在作为项目工作区使用，已保留')
        shared=[home/d for k,_,_,_,d,_ in PRODUCTS if d and k!=key]
        if any(within(base,p) for p in shared):raise ValueError('其他应用也使用此目录，已保留')
        items=[]; skipped=[]
        children=sorted(base.iterdir())
        def inspect(p, depth=0):
            label=str(p.relative_to(base)) if p!=base else base.name
            try:
                if any(within(other,p) for other in shared):raise ValueError('其他程序共用')
                sig,size,count=stamp_tree(p,True,workspaces)
                cache=p.name.casefold() in CACHE_NAMES or p.suffix.lower() in ('.tmp','.log')
                items.append(dict(path=str(p),label=label,signature=sig,size=size,count=count,cache=cache))
            except (ValueError,OSError) as e:
                # Mixed browser profiles often keep cache next to cookies and executables.
                # Offer only independent, checked subtrees and never descend through a link.
                if (isinstance(e,ValueError) and depth<2 and p.is_dir() and not locked(p)
                        and normalized(p) not in workspaces and not any(within(p,d) for d in shared)):
                    try:subdirs=sorted(child for child in p.iterdir() if child.is_dir())
                    except OSError:subdirs=[]
                    if len(subdirs)<=120:
                        for sub in subdirs:
                            if depth==0 or sub.name.casefold() in CACHE_NAMES:inspect(sub,depth+1)
                skipped.append(label+' · 保护文件保留')
        for p in children or [base]:inspect(p)
        items.sort(key=lambda x:not x['cache'])
        return items,skipped

    def describe(self, request):
        op=request['op'];key=request['id']
        skipped=[];items=[];cmd=[];method='';kind=request.get('kind','')
        if op=='skill':
            title,items=self.skill_choices(key)
        else:
            row,candidates=self.program(key,kind,request.get('ref',''))
            title=row['name']
            entries=registered(key) if self.a.home==Path.home() else []
            if op=='clean':
                items,skipped=self.clean_choices(row,candidates,entries)
            elif op=='uninstall' and row['verified']:
                method,cmd=uninstaller(row,self.a.home,entries)
                if method=='standalone':
                    sig,size,n=stamp_tree(Path(cmd[0]))
                    items=[dict(path=cmd[0],label=title,signature=sig,size=size,count=n,cache=False)]
            else:raise ValueError('安装状态与操作不匹配，请手动刷新')
        sig=stamp_tree(Path(cmd[0]))[0] if method=='installer' else ''
        return dict(signature=sig,op=op,title=title,items=items,skipped=skipped,method=method,cmd=cmd,base=normalized(request.get('ref','')))

    def plan(self, request):
        with self.lock:
            self.pending={k:v for k,v in self.pending.items() if time.monotonic()-v[0]<300}
            plan=self.describe(request)
            ticket=secrets.token_urlsafe(24)
            if len(self.pending)>=64:self.pending.pop(next(iter(self.pending)))
            self.pending[ticket]=(time.monotonic(),dict(request),plan)
            return dict(ticket=ticket,op=plan['op'],title=plan['title'],items=plan['items'],fingerprint=plan['signature'],
                        skipped=plan['skipped'],method=plan['method'],
                        target=(subprocess.list2cmdline(plan['cmd']) if plan['method']=='installer' else plan['cmd'][-1] if plan['cmd'] else request.get('ref','')))

    def reveal(self,data):
        with self.lock:
            saved=self.pending.get(data.get('ticket',''))
            if not saved or time.monotonic()-saved[0]>300:raise ValueError('请先点击重新核对')
            plan=saved[2]
            i=data.get('index')
            if plan['op'] not in ('skill','clean') or type(i)!=int or not 0<=i<len(plan['items']):
                raise ValueError('项目无效')
            path=Path(plan['items'][i]['path'])
            if not path.exists() or normalized(path)!=real(path) or locked(path):
                raise ValueError('位置已改变，请重新核对')
            if plan['op']=='clean' and not within(path,plan['base']):raise ValueError('目录已改变')
            if not self.a.headless and os.name=='nt':
                explorer=Path(os.environ['SystemRoot'])/'explorer.exe'
                subprocess.Popen([str(explorer),'/select,',str(path)],shell=False)
            return dict(path=str(path))

    def clean_batch(self,ticket,plan,items,report):
        # A new, unrelated profile entry must never inherit the old checkbox.
        by_path={x['path']:x for x in plan['items']}
        failures=[]
        moves=[]
        history=self.a.history
        with history.lock:
            root=history.trash_dir/(_stamp()+'-'+secrets.token_hex(4))
            # On Windows keep each payload on its source volume. Rename is atomic even
            # when a child is locked. Never fall back to copy-then-recursive-delete.
            payload=history.clean_payload(root)
            root.mkdir()
            try:
                payload.mkdir(parents=True)
                if history.clean_payload(root)!=payload:raise ValueError('回收站路径已变化')
            except Exception:
                root.rmdir()
                raise
            doc=dict(id=root.name,kind='clean',title=plan['title'],created=int(time.time()),
                     sessions=[],moves=moves,rows=[],failures=failures)
            def save():
                tmp=root/'pending.json'
                tmp.write_text(json.dumps(doc,ensure_ascii=False),'utf8')
                tmp.replace(root/'manifest.json')
            workspaces={normalized(s['cwd']) for s in list(self.a.sessions.values()) if s.get('cwd')}
            for i,item in enumerate(items):
                src=Path(item['path'])
                reason=''
                def record_error(reason):
                    failures.append(dict(path=str(src),label=item['label'],reason=reason))
                if by_path.get(str(src))!=item:
                    if not os.path.lexists(src):reason='已不存在或已移走'
                    elif str(src) not in by_path:reason='不再符合清理条件，可能包含受保护文件'
                    else:reason='内容或修改时间已变化，请重新核对'
                    record_error(reason)
                    continue
                try:
                    if (real(src)!=normalized(src) or not within(src,plan['base']) or
                        stamp_tree(src,True,workspaces)!=(item['signature'],item['size'],item['count'])):
                        raise ValueError('内容或位置已变化')
                except (OSError,ValueError):
                    record_error('文件已变动或无法访问，请重新核对')
                    continue
                dst=payload/str(i)
                move=dict(src=str(src),dst=str(dst),tip=item['label'])
                moves.append(move)
                save()
                try:src.rename(dst)
                except OSError as e:
                    moves.pop()
                    code=getattr(e,'winerror',None)
                    if code in (32,33):reason='正在使用，请关闭相关程序后重试'
                    elif isinstance(e,FileNotFoundError):reason='已移走或不存在'
                    else:reason='被占用或无移动权限，请关闭相关程序后重试'
                    record_error(reason)
            if moves:
                save()
                self.pending.pop(ticket,None)
                history.audit('clean-remove',plan['title'],'partial' if failures else 'ok',
                              f'{len(moves)} 项移入回收站，{len(failures)} 项保留')
            else:
                (root/'manifest.json').unlink(missing_ok=True)
                payload.rmdir()
                root.rmdir()
                if not report:raise ValueError(failures[0]['label']+' · '+failures[0]['reason'])
        if moves:
            base=Path(plan['base'])
            if any(normalized(Path(x['src']).parent)==normalized(base) for x in moves):
                try:base.rmdir()
                except OSError:pass
            self.a.start_scan()
        return dict(trash=root.name if moves else '',moved=len(moves),failures=failures)

    def apply(self, data):
        with self.lock:
            ticket=data.get('ticket','')
            saved=self.pending.get(ticket)
            if not saved or time.monotonic()-saved[0]>300:raise ValueError('预览已过期，请重新打开')
            _,request,before=saved
            if self.a.scanning:raise ValueError('正在刷新，请稍后重新预览')
            plan=self.describe(request)

            if plan['op']=='clean':
                # Unchosen caches may change independently. Bind every selected path to its original preview.
                chosen=data.get('selected',[])
                if not chosen or any(type(i)!=int or not 0<=i<len(before['items']) for i in chosen):
                    raise ValueError('请选择要移入回收站的项目')
                items=[before['items'][i] for i in sorted(set(chosen))]
                return self.clean_batch(ticket,plan,items,data.get('report') is True)
            if plan['op']!='uninstall' or plan['method']=='standalone': self.pending.pop(ticket,None)
            if plan!=before:raise ValueError('内容或安装状态有变化，请重新预览')
            if plan['op']=='uninstall':
                if plan['method']=='standalone':
                    if self.a.headless or self.a.home!=Path.home():raise PermissionError('只允许从桌面版卸载')
                    return self.recycle(plan,plan['items'])
                result=self.launch(plan)
                self.pending.pop(ticket,None)
                return result
            chosen=data.get('selected',[])
            if not chosen or any(type(i)!=int or not 0<=i<len(plan['items']) for i in chosen):
                raise ValueError('请选择要移入回收站的项目')
            return self.recycle(plan,[plan['items'][i] for i in sorted(set(chosen))])

    def launch(self, plan):
        if os.name!='nt' or self.a.headless or self.a.home!=Path.home():
            raise PermissionError('卸载仅能在本机桌面版中启动')
        method=plan['method']
        if method=='windows':
            os.startfile('ms-settings:appsfeatures')
            note='已打开 Windows 已安装的应用，请在系统中核对名称并卸载。'
        elif method=='installer':
            exe,*args=plan['cmd']
            # ShellExecute lets Windows handle manifests and UAC. No cmd.exe.
            try:
                params=subprocess.list2cmdline(args)
                cwd=str(Path(exe).parent)
                try:os.startfile(exe,'open',params,cwd)
                except OSError as error:
                    if error.winerror!=740:raise
                    os.startfile(exe,'runas',params,cwd)
            except OSError as e:
                if e.winerror==1223:raise ValueError('已取消 Windows 权限确认，可重新启动向导')
                raise ValueError('无法启动卸载器，请关闭目标程序后重试。Windows 错误 '+str(e.winerror)) from e
            note='已启动卸载向导，完成后请手动刷新。'
        elif method=='npm':
            result=subprocess.run(plan['cmd'],cwd=self.a.home,stdin=subprocess.DEVNULL,
                capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=150,shell=False)
            if result.returncode:raise ValueError('npm 卸载未完成，请检查程序占用或安装权限')
            self.a.skills.scan()
            note='npm 已处理卸载，应用列表已更新。'
        else:raise ValueError('没有匹配的卸载方式')
        self.a.history.audit('uninstall',plan['title'],detail=note)
        return dict(note=note)

    def recycle(self, plan, selected):
        history=self.a.history
        with history.lock:
            root=history.trash_dir/(_stamp()+'-'+secrets.token_hex(4))
            payload=root/'payload'
            payload.mkdir(parents=True)
            manifest=dict(id=root.name,kind=plan['op'],title=plan['title'],created=int(time.time()),
                          sessions=[],moves=[],rows=[],failures=[])
            for i,item in enumerate(selected):
                src=Path(item['path'])
                manifest['moves'].append(dict(src=str(src),dst=str(payload/str(i)),tip=item['label']))
            (root/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False),'utf8')
            moved=[]
            try:
                for m in manifest['moves']:
                    shutil.move(m['src'],m['dst'])
                    moved.append(m)
            except (OSError,shutil.Error):
                for m in reversed(moved):
                    if not os.path.lexists(m['src']):shutil.move(m['dst'],m['src'])
                raise ValueError('部分文件无法移动，请检查占用。回收站保留了还原清单。')
            history.audit(plan['op']+'-remove',plan['title'],detail=f'{len(moved)} 项移入回收站')
        self.a.skills.scan()
        return dict(trash=root.name,moved=len(moved))
