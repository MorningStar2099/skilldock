"""External control. Authority is derived from a new local sample, never browser PIDs."""
import ctypes as ct
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import secrets
import subprocess
import time
import win32api as api
import win32con as wc
import win32event
import win32gui as gui
import win32process
import win32security
import win32ts

from .control import worker,Refused,require,pid_info,same_image
from .observe import APPS,BIN,DSH_CLI,ORCA,source,role,identity,sample

from ..catalog import PRODUCTS
from .observe import HOME
SECRET=secrets.token_bytes(32)
WINDOWS=Path(api.GetWindowsDirectory())
DESKTOPS={'desk':'chatgpt.exe','anti':'antigravity.exe','dsh':'deepseek harness.exe'}
for ident,brand,desktop_paths,*_ in PRODUCTS:
    if ident in ('codex','orca','antigravity','dsh'): continue
    for fixed in desktop_paths.split('|'):
        if not fixed.lower().endswith('.exe') or '*' in fixed: continue
        app=HOME/fixed
        if app.is_file():
            BIN[ident+'-desktop']=app
            DESKTOPS[ident+'-desktop']=app.name.lower()
            break
CODEX_APP=r'shell:AppsFolder\OpenAI.Codex_2p2nqsd0c76g0!App'
EXPLORER=os.path.normcase(WINDOWS/'explorer.exe')
SHELLS={os.path.normcase(p) for p in [WINDOWS/'System32/cmd.exe',WINDOWS/'System32/WindowsPowerShell/v1.0/powershell.exe',
        Path('C:/Program Files/PowerShell/7/pwsh.exe')]}
BLOCKED=ORCA|{'openfilm.exe','code.exe','cursor.exe','windsurf.exe','devenv.exe'}
def key(*parts):
    return hashlib.blake2b(repr(parts).encode(),key=SECRET,digest_size=16).hexdigest()


def same_user(handle):
    tok=win32security.OpenProcessToken(handle,wc.TOKEN_QUERY)
    mine=win32security.OpenProcessToken(api.GetCurrentProcess(),wc.TOKEN_QUERY)
    return (win32security.GetTokenInformation(tok,1)[0]==win32security.GetTokenInformation(mine,1)[0]
            and not win32security.GetTokenInformation(tok,20)
            and win32ts.ProcessIdToSessionId(win32process.GetProcessId(handle))==win32ts.ProcessIdToSessionId(os.getpid()))


def pin(row,terminate=False):
    require(row['pid'] not in (0,4,os.getpid()))
    h=api.OpenProcess(0x101000 | int(terminate),False,row['pid'])
    pid,ft,path=pid_info(h)
    require(pid==row['pid'] and same_image(path,row['path']) and abs(ft/1e7-11644473600-row['birth'])<.00001)
    require(same_user(h) and win32event.WaitForSingleObject(h,0)==258,'仅允许同一用户会话的普通权限程序')
    return h


def fresh_parent(rows,r):
    p=rows.get(r['ppid'])
    return p if p and p['birth']<r['birth'] else None


def shell_chain(rows,r):
    """Require a positively recognized Explorer/terminal launch, not simply 'not Orca'."""
    chain=[]
    for _ in range(10):
        r=fresh_parent(rows,r)
        if not r or r['name'] in BLOCKED or r['pid']==os.getpid(): return []
        chain.append(r)
        if r['path']==EXPLORER: return chain
        if r['path'] not in SHELLS and not re.fullmatch(
                r'c:\\program files\\windowsapps\\microsoft\.windowsterminal_[^\\]+_8wekyb3d8bbwe\\windowsterminal\.exe',r['path']):
            return []
    return []


def cli_kind(r):
    # Recognize only fixed local executables. Never treat a keyword inside a prompt as an option.
    c=r['cmd'].strip()
    if not c or not r['path']: return ''
    args=re.sub(r'^(?:"[^"]+"|\S+)\s*','',c,1)
    for src in ('claude-cli','kimi-cli','hermes-cli'):
        if r['path']==os.path.normcase(BIN[src]) and not args: return APPS[src]+' 独立终端'
    if r['path']==os.path.normcase(BIN['codex']):
        if re.match(r'^(?:(?:-C |--cd[ =])(?:"[^"]+"|\S+)\s+)?(?:exec|review|e)(?:\s|$)',args):
            return 'codex 单次任务'
        if not args: return 'codex 独立终端'
    if r['path']==os.path.normcase(BIN['agy']):
        if re.match(r'^(?:-p\s+|--prompt[= ])\S',args): return 'agy 单次任务'
        if not args: return 'agy 独立终端'
    if r['path']==os.path.normcase(BIN['dsh']):
        m=re.match(r'^--expose-internals\s+(?:"([^"]+)"|(\S+))\s+(.+)$',args,re.S)
        if m and os.path.normcase(m[1] or m[2])==os.path.normcase(DSH_CLI):
            if re.match(r'^(?:--profile[ =])?headless\s+\S',m[3]): return 'DeepSeek 单次任务'
    return ''


def desktop_path(src,r):
    if src=='desk':
        return bool(re.fullmatch(r'c:\\program files\\windowsapps\\openai\.codex_[0-9.]+_(?:x64|arm64)__2p2nqsd0c76g0\\app\\chatgpt\.exe',r['path']))
    return r['path']==os.path.normcase(BIN[src])


def main_windows(pid):
    hits=[]
    def collect(hwnd,_):
        if win32process.GetWindowThreadProcessId(hwnd)[1]!=pid: return
        if not gui.IsWindowVisible(hwnd) or gui.GetWindow(hwnd,wc.GW_OWNER): return
        if gui.GetClassName(hwnd)!='Chrome_WidgetWin_1': return
        style=gui.GetWindowLong(hwnd,wc.GWL_STYLE)
        ex=gui.GetWindowLong(hwnd,wc.GWL_EXSTYLE)
        if style & wc.WS_CHILD or ex & wc.WS_EX_TOOLWINDOW: return
        if not style & wc.WS_THICKFRAME or not style & wc.WS_MAXIMIZEBOX: return
        hits.append(hwnd)
    gui.EnumWindows(collect,None)
    if len(hits)!=1 or not gui.IsWindowEnabled(hits[0]): return []
    hwnd=hits[0]
    popup=ct.windll.user32.GetLastActivePopup
    popup.restype=ct.c_void_p
    if popup(ct.c_void_p(hwnd))!=hwnd: return []
    return [(hwnd,*win32process.GetWindowThreadProcessId(hwnd))]


def desktop(src,rows):
    candidates=[r for r in rows.values() if r['name']==DESKTOPS[src]]
    # A CLI process inside the DeepSeek binary is never a desktop window.
    hosts=[r for r in candidates if desktop_path(src,r) and role(r)=='宿主']
    data=dict(src=src,status='未打开',pid=None)
    if not candidates:
        return data,None,()
    data['status']='已有进程 · 无唯一主窗口'
    if len(hosts)!=1: return data,None,None
    r=hosts[0]
    data['pid']=r['pid']
    # Only trust top-level applications from a verified launch chain.
    try:
        parent=fresh_parent(rows,r)
        if not ((parent and parent['pid']==os.getpid()) or shell_chain(rows,r)): return data,None,None
        h=pin(r)
        wins=main_windows(r['pid'])
        if len(wins)!=1: return data,None,None
        data['status']='已最小化' if gui.IsIconic(wins[0][0]) else '运行中'
        return data,r,wins[0]
    except Exception:
        return data,None,None


def send_window(action,src,r,win):
    h=pin(r)
    require(desktop_path(src,r) and main_windows(r['pid'])==[win])
    hwnd,thread,pid=win
    require((thread,pid)==win32process.GetWindowThreadProcessId(hwnd) and pid==r['pid'])
    require(win32event.WaitForSingleObject(h,0)==258)
    if action=='close':
        gui.PostMessage(hwnd,wc.WM_CLOSE,0,0)
        return '已向唯一主窗口发送正常关闭请求。请在应用中处理保存提示，并核对任务状态。'
    require(action=='focus')
    if gui.IsIconic(hwnd): ct.windll.user32.ShowWindowAsync(ct.c_void_p(hwnd),wc.SW_RESTORE)
    try: gui.SetForegroundWindow(hwnd)
    except Exception: pass
    if gui.GetForegroundWindow()!=hwnd:
        gui.FlashWindowEx(hwnd,3,3,0)
        return 'Windows 限制前台切换，请点击闪烁的任务栏图标。'
    return '已切回应用'


def open_desktop(src):
    require(src in DESKTOPS)
    if src=='desk': os.startfile(CODEX_APP)
    else:
        exe=BIN[src]
        require(exe.is_file(),'固定安装入口不存在')
        # Shell activation avoids an inherited console, executable arguments and prompts.
        os.startfile(str(exe),'open',cwd=str(exe.parent))
    return '打开请求已发出，30 秒内不会再次启动。请留意应用自己的恢复提示。'


def interrupt_external(r,chain):
    handles=[pin(i) for i in [r]+chain]
    h=handles[0]
    require(cli_kind(r) and chain and chain[-1]['path']==EXPLORER)
    require(all(win32event.WaitForSingleObject(x,0)==258 for x in handles))
    proc=subprocess.run([*worker('console'),str(r['pid']),str(pid_info(h)[1])],
                        timeout=12,creationflags=subprocess.CREATE_NO_WINDOW)
    require(proc.returncode==0,'未发信号。没有独占控制台、与 Shell 共享，或进程身份已变化。请回原终端停止。')
    if win32event.WaitForSingleObject(h,1600)==0: return '已发送 Ctrl+C，根进程已退出。请核对剩余子进程。'
    return '已发送一次 Ctrl+C，程序仍在运行。请回原终端检查，没有强制结束。'


@dataclass
class Action:
    op:str
    src:str
    target:object
    signature:str


class External:
    def __init__(self):
        self.cooldown={}
        self.pending={}
        self.visible={}
        self.schedules={}

    def discover(self,rows,groups=None):
        actions={}
        desktops=[]
        for src in DESKTOPS:
            if src!='desk' and not BIN[src].is_file(): continue
            item,r,window=desktop(src,rows)
            desktops.append(item)
            if window is None: continue
            options=['focus','close'] if r else ['open']
            for op in options:
                if self.cooldown.get((op,src),0)>time.monotonic():
                    if op=='open': item['status']='已请求打开 · 防重中'
                    continue
                token=key(op,src,identity(r) if r else None,window)
                item[op]=token
                actions[token]=Action(op,src,(r,window),token)
        group_map={g['nodes'][0]['pid']:g for g in groups or [] if g['nodes']}
        for pid,r in rows.items():
            kind=cli_kind(r)
            if not kind or role(r)=='辅助': continue
            group=group_map.get(pid)
            if group and (group['managed'] or group['orca']): continue
            chain=shell_chain(rows,r)
            if not chain:
                if group: group['why'].append('未验证独立启动链，禁止从此处中断')
                continue
            try: pin(r)
            except Exception: continue
            token=key('interrupt',identity(r),r['cmd'],[identity(p) for p in chain])
            if self.cooldown.get(('interrupt',token),0)>time.monotonic(): continue
            if groups is not None and group is None: continue
            if group:
                group['external']=token
                group['why'].append(kind+' · 已核对启动链和用户。发送前还需确认独占控制台。')
            actions[token]=Action('interrupt',source(r),(r,chain),token)
        from .commands import identify
        self.commands,self.warning=identify(rows,actions)
        from . import services
        self.services=services.identify(rows,actions)
        if groups:
            names={v[k]:v['name'] for v in self.services for k in ('pid','wrapper') if v.get(k)}
            for g in groups:
                for n in g['nodes']:
                    if n['pid'] in names: n['role']='MCP · '+names[n['pid']]
        return desktops,actions

    def snapshot(self,rows,groups):
        desktops,actions=self.discover(rows,groups)
        self.visible={k:a.op for k,a in actions.items()}
        return desktops

    def call(self,data):
        require(set(data)=={'op','action','ticket'} and all(type(v)==str and len(v)<=64 for v in data.values()))
        token,ticket=data['action'],data['ticket']
        now=time.monotonic()
        if data['op']=='prepare':
            require(not ticket and (token in self.visible or token in self.schedules))
            self.pending={k:v for k,v in self.pending.items() if v[1]>now}
            require(len(self.pending)<20,'待确认操作过多，请稍后再试')
            nonce=secrets.token_hex(16)
            self.pending[nonce]=(token,now+45)
            return dict(ticket=nonce)
        require(data['op']=='apply')
        saved=self.pending.pop(ticket,None)
        require(saved and saved[0]==token and saved[1]>now,'确认已失效，请刷新后重试')
        self.pending={k:v for k,v in self.pending.items() if v[0]!=token}
        if token in self.schedules:
            from .schedules import toggle
            msg=toggle(self.schedules.pop(token))
            return dict(message=msg)
        require(token in self.visible)
        desktops,actions=self.discover(sample())
        a=actions.get(token)
        require(a and self.visible.pop(token)==a.op,'目标发生变化或正在防重，未执行操作')
        r,extra=a.target
        if a.op=='service':
            from .services import stop
            return dict(message=stop(r,extra))
        if a.op in ('cancel','end'):
            from .commands import execute
            return dict(message=execute(a.op,r,extra))
        if a.op=='interrupt':
            self.cooldown[(a.op,token)]=time.monotonic()+12
            msg=interrupt_external(r,extra)
        elif a.op=='open':
            self.cooldown[(a.op,a.src)]=time.monotonic()+30
            msg=open_desktop(a.src)
        else:
            if a.op=='close': self.cooldown[(a.op,a.src)]=time.monotonic()+12
            msg=send_window(a.op,a.src,r,extra)
        return dict(message=msg)
