"""Folder imports, trusted skill destinations and reversible per-installation moves."""
from pathlib import Path
import hashlib,json,os,re,secrets,shutil,threading,time
from .catalog import PRODUCTS,NAMES
from .skills import AGENTS, SKIP_DIRS, read_skill_text, _hash_file, _row_id, local_record
from .paths import normalized,real,within,is_link,sensitive

def require(ok,msg='技能状态已变化，请刷新后重试'):
    if not ok:raise ValueError(msg)

def leaf(s):
    require(isinstance(s,str) and s and s not in ('.','..') and not re.search(r'[\x00-\x1f:"?*/<>|\\]',s) and not s.endswith((' ','.')) and not Path(s).is_reserved(),'目录或文件名不合法')
    return s

def safe(path):
    require(not is_link(path) and normalized(path)==real(path) and not sensitive(path),'存在链接、重定向路径或敏感文件，未操作')

def tag(p):
    return hashlib.sha256(normalized(p).encode()).hexdigest()[:24]

def destinations(sk):
    # Only direct, user-writable skill roots. Never infer an install root from an app's resources.
    seen=set()
    for a in AGENTS:
        key=a['id']
        if key in ('local','shared','custom'):continue
        patterns=next((r[-1].split('|') for r in PRODUCTS if r[0]==key),[])
        roots=[Path(sk.store.expand(s[:-2])) for s in a['roots'] if '*' not in s[:-2]]
        for pat in patterns:
            if not pat.endswith('/skills') or Path(pat).is_absolute() or any(v in pat for v in ('plugins','builtin','resources','plugin-cache','/bin/','/Application/','/Programs/')):continue
            if '*' in pat:
                if key=='orca':continue
                roots.extend(sk.home.glob(pat))
            else:roots.append(sk.home/pat)
        if key=='dsh':roots.extend(sk.home.glob('.dsh/profiles/*/skills'))
        if key=='orca':
            for f in sorted(sk.home.glob('.orca/bots/*/bot.json')):
                roots.append(f.parent/'skills')
                if (f.parent/'.agents/skills').is_dir():roots.append(f.parent/'.agents/skills')
        for root in roots:
            if root.name!='skills' or normalized(root) in seen or not root.is_relative_to(sk.home):continue
            seen.add(normalized(root))
            label=NAMES.get(key,key)
            if key=='orca':
                p=root.parent.parent if root.parent.name=='.agents' else root.parent
                try:
                    label='Orca · '+str(json.loads((p/'bot.json').read_text('utf-8-sig'))['name'])[:60]
                except Exception:continue
                if root.parent.name=='.agents':label+=' · .agents'
            elif len(roots)>1:label+=' · '+root.parent.name
            yield key,root,label

    # Custom targets are only folders explicitly added through the write-allowlist UI.
    known={normalized(r) for key,roots in sk.extra.items() if key!='local' for r in roots}
    for raw in sk.store.settings()['extra_roots']:
        root=Path(sk.store.expand(raw))
        if not root.is_absolute() or not root.is_dir() or normalized(root) in seen|known:continue
        if root.name.casefold()!='skills' or read_skill_text(root)[0]:continue
        if any(k.lower() in ('.system','plugins','resources','builtin','program files','program files (x86)','windows','.agents','marvisagent','computer-use') for k in root.parts):continue
        seen.add(normalized(root))
        key='local' if root in sk.extra.get('local',[]) else 'custom'
        yield key,root,'自定义 · '+root.parent.name

def parked(sk):
    shelf=sk.store.store_dir/'.shelf'
    if not shelf.is_dir():return
    for root in shelf.iterdir():
        if not re.fullmatch('[a-f0-9]{24}',root.name) or is_link(root):continue
        try:
            agent=(root/'.agent').read_text('utf8')
            if agent not in {a['id'] for a in AGENTS}:continue
            for folder in root.iterdir():
                if folder.is_dir() and not is_link(folder) and read_skill_text(folder)[0]:
                    yield dict(agent=agent,path=folder)
        except OSError:continue

def validate_tree(root):
    from .management import stamp_tree
    safe(root)
    doc,text=read_skill_text(root)
    require(doc and text.strip(),'文件夹根目录需要有非空的 SKILL.md')
    return stamp_tree(root)

def copy_new(src,dst):
    safe(src);safe(dst);safe(dst.parent)
    require(not os.path.lexists(dst),'目标已存在同名目录，不会覆盖')
    require(not within(dst,src),'目标不能位于源目录内')
    before=validate_tree(src)
    dst.parent.mkdir(parents=True,exist_ok=True)
    tmp=dst.parent/('.skilldock-'+secrets.token_hex(12))
    try:
        shutil.copytree(src,tmp,symlinks=True)
        require(validate_tree(tmp)[1:]==before[1:] and before==validate_tree(src))
        require(not os.path.lexists(dst),'同名目录已存在')
        tmp.rename(dst)
    finally:
        if tmp.is_dir() and not is_link(tmp):shutil.rmtree(tmp)

class Library:
    def __init__(self,atlas):
        self.a=atlas
        self.sk=atlas.skills
        self.lock=threading.RLock()
        self.uploads={}

    def source(self,ident,selected=None):
        sk=self.sk
        r=sk._resolve(ident)
        require(r,'找不到技能，请刷新')
        group=[x for x in sk.skills.values() if x['name'].lower()==r['name'].lower()]
        group.sort(key=lambda x:(not local_record(x),bool(x.get('store_key')),x['agent']!='custom',x['agent']!='local',x['source_dir']))
        if selected:
            candidate=next((x for x in group if tag(x['source_dir'])==selected),None)
            require(candidate)
            return candidate,group
        return group[0],group

    def targets(self,ident):
        src,group=self.source(ident)
        verified={x['id'] for x in self.sk.programs if x['verified']}
        items=[]
        for agent,root,label in destinations(self.sk):
            dest=root/leaf(src['name'])
            found=next((x for x in group if x['agent']==agent and normalized(Path(x['source_dir']).parent)==normalized(root)),None)
            if found:dest=Path(found['source_dir'])
            store=self.sk.store.store_dir/'.shelf'/tag(root)/dest.name
            if not store.is_dir() and agent in ('codex','claude','dsh','gemini','workbuddy') and root==self.sk.roots_for(agent)[0]:
                old=self.sk._store_path(agent,dest.name)
                if old.is_dir():store=old
            state='load';why=''
            if normalized(root)!=real(root) or is_link(root):why='目录为链接，无法安全写入'
            elif found:
                c=found['cells'][agent]
                if c.get('origin') in ('builtin','plugin','shared') or c.get('kind')=='symlink' or len(found['origins'])!=1:why='应用自带或共享，受保护'
                elif agent in ('custom','local') and c.get('origin')!='copy':why='自定义目录的原件已保护，可卸载从这里装入的副本'
                elif os.path.lexists(store):why='暂存区已有另一份同名技能'
                else:state='unload'
            elif os.path.lexists(dest):why='已有同名文件，请刷新核对'
            elif store.is_dir():state='restore'
            elif any(x['agent']==agent and not x.get('store_key') and not local_record(x) for x in group):
                why='此 Agent 已自带或共用同名技能'
            elif agent not in verified and not root.is_dir() and agent not in ('claude','codex','gemini','dsh','workbuddy'):continue
            items.append(dict(agent=agent,label=label,key=tag(root),path=str(dest),park=str(store),
                              state='protected' if why else state,why=why,verified=agent in verified or agent in ('custom','local')))
        items.sort(key=lambda x:({'unload':0,'restore':1,'load':2,'protected':3}[x['state']],not x['verified'],x['label']))
        return dict(id=ident,name=src['name'],targets=items,versions=[dict(key=tag(x['source_dir']),path=x['source_dir'],agent=x['agent'],hash=x['content_hash'][:9]) for x in group])

    def change(self,data):
        with self.lock,self.sk.scan_lock:
            self.sk._require_write()
            ident=data['id']
            row=next((x for x in self.targets(ident)['targets'] if x['key']==data['key']),None)
            require(row and row['state']==data['op'] and not row['why'])
            dest=Path(row['path']);store=Path(row['park'])
            safe(dest);safe(store)
            op=data['op']
            if op=='load':
                record,_=self.source(ident,data.get('source'))
                src=Path(record['source_dir'])
                require(_hash_file(Path(record['skill_md']))==record['content_hash'])
                copy_new(src,dest)
                self.sk.store.add_copy(dest,src,row['agent'])
            elif op in ('restore','unload'):
                src,dst=(dest,store) if op=='unload' else (store,dest)
                require(not os.path.lexists(dst))
                record=self.sk.skills.get(real(src))
                require(record and _hash_file(Path(record['skill_md']))==record['content_hash'])
                validate_tree(src)
                require(not any(within(v['cwd'],src) for v in list(self.a.sessions.values()) if v.get('cwd')),'该文件夹包含工作区，未移动')
                dst.parent.mkdir(parents=True,exist_ok=True)
                if op=='unload':
                    marker=dst.parent/'.agent'
                    safe(marker)
                    if marker.exists():require(marker.read_text('utf8')==row['agent'])
                    else:
                        with marker.open('x',encoding='utf8') as f:f.write(row['agent'])
                shutil.move(str(src),str(dst))
            else:raise ValueError('操作不支持')
            self.sk.store.audit(op,str(dest))
            self.sk._scan_once()
            return dict(note='已从该 Agent 卸载，完整文件已暂存，可随时装回' if op=='unload' else '技能已装载，部分 Agent 需要重新打开会话')

    def begin(self,name):
        self.sk._require_write()
        name=leaf(name)
        require(not name.startswith('.') and name.casefold() not in SKIP_DIRS,'请选择技能文件夹')
        with self.lock:
            for t,v in list(self.uploads.items()):
                if time.monotonic()-v[1]>1800:self.cancel(t)
            require(len(self.uploads)<12,'同时导入的目录过多')
            token=secrets.token_hex(20)
            path=self.a.data_dir/'imports'/token/name
            safe(path)
            path.mkdir(parents=True)
            self.uploads[token]=[path,time.monotonic()]
            return dict(ticket=token)

    def part(self,ticket,rel,offset,raw):
        with self.lock:
            require(ticket in self.uploads,'导入已失效')
            stage=self.uploads[ticket];stage[1]=time.monotonic()
            file=stage[0].joinpath(*(leaf(v) for v in rel.split('/')))
            safe(file)
            require(within(file,stage[0]))
            file.parent.mkdir(parents=True,exist_ok=True)
            if offset:require(file.stat().st_size==offset)
            with file.open('ab' if offset else 'xb') as out:out.write(raw)
            return dict(ok=True)

    def cancel(self,ticket):
        with self.lock:
            staged=self.uploads.pop(ticket,None)
            if staged:
                folder=staged[0].parent
                safe(folder)
                if folder.is_dir() and folder.name==ticket:shutil.rmtree(folder)
        return dict(ok=True)

    def finish(self,ticket):
        with self.lock,self.sk.scan_lock:
            self.sk._require_write()
            require(ticket in self.uploads,'请重新选择文件夹')
            src=self.uploads[ticket][0]
            dest=self.sk.roots_for('custom')[0]/src.name
            try:
                copy_new(src,dest)
                self.sk.store.audit('import',str(dest))
                self.sk._scan_once()
            finally:self.cancel(ticket)
        if _row_id(src.name) in self.a.management.hidden_ids('skill'):
            self.a.management.visibility('skill',_row_id(src.name),True)
        return dict(note='已导入到本地技能库',name=dest.name,path=str(dest))
