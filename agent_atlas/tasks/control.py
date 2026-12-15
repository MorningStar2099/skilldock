"""Only launch fixed executable recipes and control separately created jobs."""
from .observe import *
import ctypes as ct
import secrets
import subprocess
import sys
import win32api as api
import win32event as event
import win32process as proc
import win32job as job
import win32crypt
import pywintypes
from win32com.shell import shell, shellcon

BASE=Path(__file__).resolve().parent
def worker(kind):
    if getattr(sys,'frozen',False):
        return [sys.executable,'--task-worker',kind]
    return [sys.executable,'-I','-B',str(BASE/'worker.py'),kind]
STATE=BASE/'.jobs'
SLOTS=('codex','agy','dsh','kimi-cli','hermes-cli','claude-cli','demo')
K=ct.WinDLL('kernel32',use_last_error=True)
PROTECTED=ORCA | {'explorer.exe','cmd.exe','powershell.exe','pwsh.exe','windowsterminal.exe','chatgpt.exe',
   'antigravity.exe','chrome.exe','msedge.exe','firefox.exe','wininit.exe','services.exe','svchost.exe',
   'csrss.exe','lsass.exe','winlogon.exe','system','openfilm.exe','code.exe'}
ALLOWED={'claude.exe','kimi.exe','hermes.exe','node.exe','node_repl.exe','python.exe','codex-code-mode-host.exe','codex-exec-server.exe',
         'codex.exe','agy.exe','deepseek harness.exe','language_server.exe','rg.exe','bun.exe','deno.exe'}


class Refused(Exception): pass


def require(condition,message='身份或归属已变化，已拒绝。请刷新后重试。'):
    if not condition: raise Refused(message)


def encrypt(obj):
    return win32crypt.CryptProtectData(json.dumps(obj).encode(),None,None,None,None,1)


def decrypt(data):
    return json.loads(win32crypt.CryptUnprotectData(data,None,None,None,1)[1])


def pid_info(h):
    buf=ct.create_unicode_buffer(32768)
    size=ct.c_ulong(len(buf))
    require(K.QueryFullProcessImageNameW(ct.c_void_p(int(h)),0,buf,ct.byref(size)))
    times=(ct.c_ulonglong*4)()
    require(K.GetProcessTimes(ct.c_void_p(int(h)),*[ct.byref(times,i*8) for i in range(4)]))
    return (proc.GetProcessId(h),times[0],os.path.normcase(buf.value))


def same_image(actual,expected):
    if actual==expected: return True
    # Codex's fixed launcher is a link to the current versioned executable.
    if expected!=os.path.normcase(BIN['codex']): return False
    try:
        return (Path(actual).is_relative_to(HOME/'.codex/packages/standalone/releases') and
                Path(actual).name=='codex.exe' and os.path.samefile(actual,expected))
    except OSError: return False


def recipe(src):
    if src=='demo': return worker('exercise')
    require(src in ('codex','agy','dsh','kimi-cli','hermes-cli','claude-cli'),'不支持此外部任务')
    exe=BIN[src]
    require(exe.is_file(),'未找到固定入口，请核对安装位置')
    if src=='dsh':
        require(DSH_CMD.is_file() and (DEEP/'resources/app.asar').is_file(),'当前 dsh 包结构与已验证入口不符')
        return [str(exe),'--expose-internals',str(DSH_CLI),'--profile','web','--host','127.0.0.1']
    return [str(exe)]


def choose():
    pidl,_,_=shell.SHBrowseForFolder(0,None,'选取可信本地项目，仅用于新开的空白终端',shellcon.BIF_RETURNONLYFSDIRS | 0x40)
    require(pidl,'未选择目录')
    path=Path(shell.SHGetPathFromIDListW(pidl))
    require(re.match(r'^[A-Za-z]:\\',str(path)) and K.GetDriveTypeW(path.anchor)==3,'仅限本地固定磁盘')
    path=path.resolve()
    require(path.is_dir() and re.match(r'^[A-Za-z]:\\',str(path)) and K.GetDriveTypeW(path.anchor)==3,'无效目录')
    return path


class Slot:
    def __init__(self,src):
        self.src=src
        self.cwd=HOME
        self.handle=None
        self.root=None
        self.name=None
        self.signal=None
        self.force=None
        self.generation=secrets.token_hex(12)

    def accepts(self,path):
        if self.src=='demo': return path==os.path.normcase(sys.executable) or Path(path).name=='conhost.exe'
        return Path(path).name in ALLOWED|{'conhost.exe'}

    def ids(self):
        if not self.handle: return ()
        return tuple(sorted(job.QueryInformationJobObject(self.handle,job.JobObjectBasicProcessIdList)))

    def clear(self):
        if self.handle: self.handle.Close()
        self.handle=self.signal=self.force=self.root=self.name=None
        self.generation=secrets.token_hex(12)

    def validate(self,pid,terminate=False):
        require(pid not in (os.getpid(),os.getppid(),0,4))
        h=api.OpenProcess(0x101000 | int(terminate),False,pid)
        require(job.IsProcessInJob(h,self.handle) and event.WaitForSingleObject(h,0)==258)
        info=pid_info(h)
        require(info[1]>=self.root[1])
        if pid==self.root[0]: require(info==self.root)
        if terminate: require(Path(info[2]).name not in PROTECTED,'组内有受保护进程，请回原终端处理')
        return h,info

    def members(self,terminate=False):
        pids=self.ids()
        require(pids,'任务已退出')
        handles=[self.validate(pid,terminate) for pid in pids]
        require(self.ids()==pids)
        return handles

    def start(self):
        require(not self.handle,'已有托管实例，已阻止重复启动')
        args=recipe(self.src)
        self.name='Local\\AiTask-'+secrets.token_hex(24)
        self.handle=job.CreateJobObject(None,self.name)
        require(api.GetLastError()!=183)
        env={k:v for k,v in os.environ.items() if not k.upper().startswith(('ORCA_','CODEX_THREAD','CODEX_SESSION','ELECTRON_RUN_AS_NODE','NODE_OPTIONS'))}
        flags=proc.CREATE_SUSPENDED | proc.CREATE_UNICODE_ENVIRONMENT
        if self.src=='demo':
            self.signal=event.CreateEvent(None,True,False,self.name+'-end')
            args.append(self.name+'-end')
            flags|=proc.CREATE_NO_WINDOW
        else:
            flags|=proc.CREATE_NEW_CONSOLE
            if self.src=='dsh':
                # Never boot the desktop profile or its potentially overdue automations.
                env={k:v for k,v in env.items() if not k.upper().startswith('DSH_')}
                isolated=self.store/'.dsh-local'
                require(not isolated.is_symlink() and not isolated.is_junction(),'隔离目录不能是链接')
                env.update(ELECTRON_RUN_AS_NODE='1',DSH_HOME=str(isolated),DSH_AGENTS_HOME=str(isolated/'agents'))
        h=None
        try:
            h,t,pid,_=proc.CreateProcess(args[0],subprocess.list2cmdline(args),None,None,False,
                                       flags,env,str(self.cwd),proc.STARTUPINFO())
            self.root=pid_info(h)
            require(self.root[0]==pid and same_image(self.root[2],os.path.normcase(args[0])))
            job.AssignProcessToJobObject(self.handle,h)
            require(job.IsProcessInJob(h,self.handle))
            # Retain a query-only job handle in the new suspended root. Once the
            # last handle closes Windows drops the name even with live members.
            keeper=api.DuplicateHandle(api.GetCurrentProcess(),self.handle,h,job.JOB_OBJECT_QUERY,False,0)
            keeper.Detach()
            self.generation=secrets.token_hex(12)
            proc.ResumeThread(t)
        except Exception:
            if h: proc.TerminateProcess(h,1)  # Only this newly created, suspended handle
            self.clear()
            raise
        finally:
            if h: h.Close(); t.Close()
        time.sleep(.35)
        require(self.ids(),'进程启动后已退出，请核对终端或安装状态')

    def stop(self,force_token=None):
        handles=self.members(bool(force_token))
        current=tuple(info for _,info in handles)
        require(all(self.accepts(info[2]) for info in current),'存在未知或共享程序，请在原终端手动退出')
        if force_token:
            require(self.force and self.force[0]==force_token and time.monotonic()<self.force[1] and self.force[2]==current,
                    '强制确认已过期或成员发生变化，请重新检查')
            self.force=None
            # Stop only pinned, user-reviewed members. A new child is never swept into this action.
            for h,info in sorted(handles,key=lambda v:v[1][1],reverse=True):
                if Path(info[2]).name!='conhost.exe' and event.WaitForSingleObject(h,0)==258:
                    require(pid_info(h)==info and job.IsProcessInJob(h,self.handle))
                    proc.TerminateProcess(h,1)
        elif self.src=='demo':
            event.SetEvent(self.signal)
        elif self.root[0] in self.ids():
            subprocess.run([*worker('interrupt'),str(self.root[0]),self.name],
                           timeout=4,creationflags=proc.CREATE_NO_WINDOW,check=False)
        deadline=time.monotonic()+2.5
        while self.ids() and time.monotonic()<deadline: time.sleep(.08)
        if self.ids():
            later=tuple(info for _,info in self.members())
            require(later==current,'成员发生变化，请重新检查剩余进程')
            self.force=(secrets.token_hex(12),time.monotonic()+40,later)
            raise Refused('进程仍在运行，请在终端退出，或核对成员后在 40 秒内单独确认强制结束。')
        self.clear()


class Controller:
    def __init__(self,state=STATE):
        self.state=state
        state.parent.mkdir(exist_ok=True,parents=True)
        self.slots={s:Slot(s) for s in SLOTS}
        for slot in self.slots.values(): slot.store=state.parent
        if not state.exists(): return
        try:
            for src,item in decrypt(state.read_bytes()).items():
                s=self.slots[src]
                s.name=item['name']
                s.root=tuple(item['root'])
                s.cwd=Path(item['cwd'])
                require(re.fullmatch(r'Local\\AiTask-[0-9a-f]{48}',s.name))
                require(same_image(s.root[2],os.path.normcase(recipe(src)[0])))
                try: s.handle=job.OpenJobObject(job.JOB_OBJECT_QUERY,False,s.name)
                except pywintypes.error as e:
                    if e.winerror==2:
                        s.clear()
                        continue
                    raise
                if src=='demo': s.signal=event.CreateEvent(None,True,False,s.name+'-end')
        except Exception as e:
            raise Refused('托管记录不能验证，为安全起见暂停控制') from e

    def save(self):
        data={src:dict(name=s.name,root=s.root,cwd=str(s.cwd)) for src,s in self.slots.items() if s.handle}
        if not data: self.state.unlink(missing_ok=True);return
        tmp=self.state.with_suffix('.next')
        tmp.write_bytes(encrypt(data))
        tmp.replace(self.state)

    def inspect(self,rows):
        owners,slots={},[]
        for src,s in self.slots.items():
            valid=True
            if s.handle and not s.ids():
                s.clear()
                self.save()
            if s.handle:
                try:
                    members=s.members()
                    for h,(pid,ft,path) in members:
                        r=rows.get(pid)
                        require(r and same_image(path,r['path']) and abs(r['birth']-(ft/1e7-11644473600))<.00001)
                        owners[pid]=(src,src,project(str(s.cwd)),s.root[0])
                        if not s.accepts(path): valid=False
                except Exception:
                    valid=False
                    owners={i:v for i,v in owners.items() if v[0]!=src}
            slots.append(dict(src=src,project=project(str(s.cwd)),live=bool(s.handle),valid=valid,
                       generation=s.generation,force=s.force[0] if s.force and s.force[1]>time.monotonic() else None,
                       chosen=s.cwd!=HOME,ready=src=='demo' or BIN[src].is_file()))
        return slots,owners

    def perform(self,op,src,generation,force,rows):
        require(src in self.slots and op in ('start','stop','restart','force','choose'),'无此操作')
        s=self.slots[src]
        require(s.generation==generation,'页面已过期，请刷新')
        if op=='choose':
            require(not s.handle and src!='demo')
            s.cwd=choose()
            require(s.cwd!=HOME,'请选择具体的项目文件夹')
            s.generation=secrets.token_hex(12)
            return '已选取本地项目'
        if op in ('start','restart'):
            mine=set(s.ids())
            for pid,r in rows.items():
                if pid in mine or src!=source(r): continue
                if src=='dsh':
                    require(False,'已有 DeepSeek 进程，已阻止另开宿主。请在「进程」检查。')
                # Exclude known application infrastructure from independent terminal slots.
                if role(r) in ('辅助','宿主'): continue
                require(False,'发现同来源终端或未知实例，已阻止重复启动。请先检查进程树。')
        if op in ('stop','restart','force'):
            require(s.handle is not None,'任务已退出')
            require(op!='force' or force)
            s.stop(force if op=='force' else None)
            self.save()
        if op in ('start','restart'):
            if src!='demo': require(s.cwd!=HOME and s.cwd.is_dir(),'请先为此终端选择本地项目目录')
            s.start()
            self.save()
        return {'start':'已启动独立实例','stop':'已正常退出','restart':'已重新启动空白实例','force':'已结束核验过的成员'}[op]

