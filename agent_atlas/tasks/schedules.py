"""Schedule metadata and the supported Windows Task Scheduler enable/disable API."""
import datetime as dt
import os
import re
from pathlib import Path
import win32api
import win32security
from win32com.client import Dispatch
from .observe import BIN,APPS
from .control import require
from .external import key

CST=dt.timezone(dt.timedelta(hours=8))


def deep_next(record,status,now=None):
    now=now or dt.datetime.now(dt.timezone.utc)
    if status not in ('active','paused'): return '无下一次' if status in ('inactive','ended') else '下次时间未知',False
    try:
        scheduled=dt.datetime.fromisoformat(record['scheduledAt'])
        if not scheduled.tzinfo: raise ValueError()
        overdue=status=='active' and scheduled<=now
    except (KeyError,TypeError,ValueError):
        scheduled=None
        overdue=False
    rr=str(record.get('rrule',''))
    match=re.fullmatch(r'DTSTART;TZID=Asia/Shanghai:(\d{8}T\d{6})\r?\nRRULE:FREQ=DAILY',rr)
    paused=status=='paused'
    if match:
        try:
            base=dt.datetime.strptime(match[1],'%Y%m%dT%H%M%S').replace(tzinfo=CST)
            current=now.astimezone(CST)
            future=max(base,dt.datetime.combine(current.date(),base.timetz()))
            if future<=current: future+=dt.timedelta(days=1)
            prefix='已暂停 · 若现在恢复，预计 ' if paused else '下一规则时点 '
            return prefix+future.strftime('%Y-%m-%d %H:%M:%S')+' 北京时间',overdue
        except ValueError: pass
    if paused: return '已暂停 · 由原应用在恢复时计算',False
    if scheduled and not overdue: return '计划下次 '+scheduled.astimezone().strftime('%Y-%m-%d %H:%M:%S'),False
    return '下次时间待原应用核实',overdue


def windows_identity():
    token=win32security.OpenProcessToken(win32api.GetCurrentProcess(),8)
    return win32security.GetTokenInformation(token,1)[0]


def allowed_principal(principal):
    # Resolve only the current SID, never arbitrary domains supplied by a task.
    if principal.RunLevel!=0 or principal.LogonType!=3: return False
    sid=windows_identity()
    user,domain,_=win32security.LookupAccountSid(None,sid)
    return str(principal.UserId).lower() in {win32security.ConvertSidToStringSid(sid).lower(),(domain+'\\'+user).lower()}


def describe(task):
    """Only single, exact installed actions registered for the interactive user."""
    definition=task.Definition
    acts=list(definition.Actions)
    if len(acts)!=1 or acts[0].Type!=0 or task.Path.lower().startswith('\\microsoft\\'): return None
    a=acts[0]
    src=next((k for k,p in BIN.items() if k in ('codex','agy','anti','dsh') and os.path.normcase(a.Path)==os.path.normcase(p) and p.is_file()),None)
    if not src or not allowed_principal(definition.Principal): return None
    if definition.Settings.Hidden or task.State in (0,2,4): return None
    args=(a.Arguments or '').strip()
    # Do not re-enable an arbitrary script, plugin, proxy or argument-driven program.
    if args and not (src=='codex' and re.match(r'^(exec|review)\s+',args)
                     or src=='agy' and re.match(r'^(-p |--prompt[= ])',args)): return None
    if '$(' in args: return None
    active=bool(task.Enabled)
    token=key('windows-task',task.Path,task.Xml,active)
    nxt=task.NextRunTime
    when=nxt.strftime('%Y-%m-%d %H:%M') if active and nxt and nxt.year>=2000 else '未提供或按事件触发'
    info=dict(src=src,key=key(task.Path)[:8],name=str(task.Name)[:56],enabled=active,next=when,action=token)
    return info,(task.Path,token,active)


def scheduler():
    service=Dispatch('Schedule.Service')
    service.Connect()
    return service


def toggle(entry):
    path,token,active=entry
    folder,name=path.rsplit('\\',1)
    root=scheduler().GetFolder(folder or '\\')
    task=root.GetTask(name)
    check=describe(task)
    require(check and check[1]==entry,'计划身份、状态或任务定义变化，未操作')
    task.Enabled=not active
    after=root.GetTask(name)
    require(after.Path==path and bool(after.Enabled)!=active,'系统没有确认新状态，请到任务计划程序核对')
    return '已暂停该 Windows 计划，正在运行的任务不受影响。' if active else '已恢复该 Windows 计划，请核对下次触发时间。'
