"""Explicit, cancellable discovery of SKILL.md files. No new write roots."""
import ctypes
import json
import os
from pathlib import Path
import string
import threading
import time
from .paths import normalized, real, sensitive, is_link

EXCLUDE={'.git','.svn','.hg','.ssh','.aws','.gnupg','.sandbox-secrets',
         '$recycle.bin','system volume information','recovery','windows.old',
         '$windows.~bt','__pycache__'}
REPARSE=0x400
OFFLINE=0x1000

def drives(home):
    if os.name!='nt' or home!=Path.home():return [home]
    kernel=ctypes.windll.kernel32
    mask=kernel.GetLogicalDrives()
    return [Path(c+':\\') for i,c in enumerate(string.ascii_uppercase)
            if mask & (1<<i) and kernel.GetDriveTypeW(c+':\\') in (2,3)]

def excluded(sk):
    roots=[sk.data_dir,sk.home/'.skilldock/Recycle',sk.home/'AppData/Local/SkillDock/Recycle']
    if os.name=='nt':roots.append(Path(os.environ.get('SystemRoot','C:/Windows')))
    for p in list(sk.data_dir.parents)[:4]:
        if sk.home==Path.home() and (p/'scripts/skill_flow.cjs').is_file() and (p/'agent_atlas/skills.py').is_file():
            roots.extend([p/'evidence',p/'build'])
    return {normalized(x) for x in roots}

def eligible(path,blocked):
    if ('..' in path.parts or not path.is_absolute() or str(path).startswith('\\\\') or
        any(x.casefold() in EXCLUDE for x in path.parts) or sensitive(path)):return False
    if any(normalized(p) in blocked for p in [path,*path.parents]):return False
    try:
        doc=path/'SKILL.md'
        return (doc.is_file() and not is_link(doc) and 0<doc.stat().st_size<=16*1024*1024
                and real(path)==normalized(path) and not is_link(path))
    except OSError:return False

def catalog_path(sk):return sk.data_dir/'discovery.json'

def saved_paths(sk):
    try:
        d=json.loads(catalog_path(sk).read_text('utf8'))
        if d.get('home')==str(sk.home):return set(d['paths'])
    except (OSError,KeyError,TypeError,ValueError,AttributeError):pass
    return set()

def append_records(sk,skills,links,paths):
    blocked=excluded(sk)
    for raw in sorted(paths):
        path=Path(raw)
        key=normalized(path)
        if key in skills or not eligible(path,blocked):continue
        record=sk._describe(path,'local')
        if not record['content_hash']:continue
        record.update(origins=['local'],discovered=True)
        skills[key]=record
        links.append(dict(skill_key=key,agent='local',path=str(path),kind='discovered',hash=record['content_hash']))

class Discovery:
    def __init__(self,atlas):
        self.a=atlas
        self.lock=threading.Lock()
        self.cancel=threading.Event()
        self.state=dict(status='idle',folders=0,found=0,skipped=0,current='',added=0)
    def call(self,data):
        op=data['op']
        with self.lock:
            running=self.state['status'] in ('running','stopping','indexing')
            if op=='stop':
                if self.state['status']=='running':
                    self.cancel.set()
                    self.state.update(status='stopping')
            elif op=='start':
                if running:raise ValueError('已有扫描正在进行')
                home=self.a.home
                if data.get('scope')=='all':
                    roots=drives(home)
                else:
                    root=Path(str(data.get('path','')).strip().strip('"'))
                    if (not root.is_absolute() or str(root).startswith('\\\\') or
                        home!=Path.home() and not root.is_relative_to(home) or
                        not root.is_dir() or is_link(root) or real(root)!=normalized(root)
                        or '..' in root.parts or any(p.casefold() in EXCLUDE for p in root.parts)
                        or any(normalized(p) in excluded(self.a.skills) for p in [root,*root.parents])):
                        raise ValueError('请选择可访问的本地目录，不能使用链接、受保护目录或回收站')
                    if os.name=='nt' and ctypes.windll.kernel32.GetDriveTypeW(root.anchor) not in (2,3):
                        raise ValueError('请选择本地磁盘')
                    roots=[root]
                if not roots:raise ValueError('没有可扫描的本地磁盘')
                self.cancel.clear()
                self.state=dict(status='running',folders=0,found=0,added=0,skipped=0,current='',
                                scope=data.get('scope'),roots=list(map(str,roots)),started=int(time.time()))
                threading.Thread(target=self.run,args=(roots,),daemon=True).start()
            elif op!='status':raise ValueError('未知扫描操作')
            return dict(self.state)

    def run(self,roots):
        sk=self.a.skills
        state=self.state
        try:
            blocked=excluded(sk)
            found=set()
            todo=list(reversed([str(x) for x in roots]))
            while todo and not self.cancel.is_set():
                folder=todo.pop()
                if normalized(folder) in blocked:continue
                state['folders']+=1
                if state['folders']%256==1:
                    state['current']=folder
                    time.sleep(.001)
                try:
                    with os.scandir(folder) as entries:
                        for entry in entries:
                            if self.cancel.is_set():break
                            name=entry.name.casefold()
                            if name in EXCLUDE:continue
                            if entry.is_dir(follow_symlinks=False):
                                if getattr(entry.stat(follow_symlinks=False),'st_file_attributes',0)&(REPARSE|OFFLINE):continue
                                todo.append(entry.path)
                            elif name=='skill.md' and eligible(Path(folder),blocked):
                                found.add(folder)
                                state['found']=len(found)
                except OSError:state['skipped']+=1
            with self.lock:
                if self.cancel.is_set():
                    state.update(status='cancelled',current='')
                    return
                state.update(status='indexing',current='')
            with sk.scan_lock:
                old=saved_paths(sk)
                paths=found|{s for s in old if not any(Path(s).is_relative_to(p) for p in roots)}
                previous=set(sk.skills)
                path=catalog_path(sk)
                tmp=path.with_suffix('.tmp')
                tmp.write_text(json.dumps(dict(home=str(sk.home),paths=sorted(paths)),ensure_ascii=False),'utf8')
                sk._scan_once(discovered=paths)
                tmp.replace(path)
                state['added']=len((set(sk.skills)-previous)&{normalized(x) for x in found})
                self.a.version+=1
            state.update(status='done',finished=int(time.time()))
        except Exception as e:state.update(status='error',error=str(e)[:240])
