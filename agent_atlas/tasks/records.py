"""Read only status columns and schedule metadata. Never fetch transcript bodies."""
from .observe import *
import contextlib
from .schedules import deep_next,describe,scheduler


@contextlib.contextmanager
def db(name):
    path=HOME/name
    if not path.is_file(): raise FileNotFoundError()
    # Do not create sidecars for quiescent databases.
    if Path(str(path)+'-wal').exists() and not Path(str(path)+'-shm').exists():
        raise OSError()
    opts='?mode=ro' if Path(str(path)+'-shm').exists() else '?mode=ro&immutable=1'
    with closing(sqlite3.connect(path.as_uri()+opts,uri=True,timeout=.15)) as c:
        c.execute('PRAGMA query_only=ON')
        c.execute('PRAGMA trusted_schema=OFF')
        yield c


def readjson(name):
    p=HOME/'.dsh/storages'/name
    if p.stat().st_size>8000000: raise ValueError()
    return json.loads(p.read_text('utf-8-sig'))['tables']


def date(v):
    try:
        if isinstance(v,(float,int)):
            d=dt.datetime.fromtimestamp(v/1000 if v>1e11 else v)
        else: d=dt.datetime.fromisoformat(v).astimezone()
        return d.strftime('%Y-%m-%d %H:%M')
    except Exception: return '未提供'


def short(k):
    s=str(k)
    return s[-8:] if re.fullmatch('[a-zA-Z0-9_-]{8,90}',s) else tag(k)[:8]


def read_status():
    recent,plans,summaries,missing=[],[],[],[]
    @contextlib.contextmanager
    def check(name):
        try: yield
        except Exception: missing.append(name)
    with check('Codex 自动化 / 活动标记'):
        with db('.codex/sqlite/codex.db') as c:
            autos=list(c.execute('select id,status,next_run_at,last_run_at from automations'))
            for key,status,nxt,last in autos:
                plans.append(dict(src='desk',key=short(key),status={'ACTIVE':'启用','PAUSED':'暂停','INACTIVE':'停用'}.get(str(status).upper(),'未知'),
                             rule='自动化',proj=UNKNOWN,when='下次记录 '+date(nxt)+' · 上次 '+date(last)))
            live=dict(c.execute('select thread_id,max(observed_at_ms) from active_chat_turns group by thread_id'))
            summaries.append('Codex 自动化 %d 条，活动标记 %d 条'%(len(autos),len(live)))
    with check('Codex 队列'):
        with db('.codex/queue_1.sqlite') as c:
            summaries.append('Codex 待处理队列 %s 条'%c.execute('select count(*) from queued_items').fetchone()[0])
    with check('Codex 会话索引'):
        with db('.codex/state_5.sqlite') as c:
            for key,origin,cwd,updated in c.execute("""select id,originator,cwd,updated_at from threads
                        where archived=0 and originator in ('Codex Desktop','codex_work_desktop','codex_cli_rs','codex_exec')
                        order by updated_at desc limit 100"""):
                src='desk' if origin in ('Codex Desktop','codex_work_desktop') else 'codex'
                if key in locals().get('live',{}): state='活动标记 '+date(live[key])
                else: state='近期记录 · 状态未知'
                recent.append(dict(src=src,key=short(key),proj=project(cwd),state=state,when=date(updated)))
    for src,d in [('anti','antigravity'),('agy','antigravity-cli')]:
        with check(APPS[src]+' 会话索引'):
            with db('.gemini/'+d+'/conversation_summaries.db') as c:
                for key,uris,status,killed,busy,when in c.execute("""select conversation_id,workspace_uris,status,killed,
                  not_fully_idle,last_modified_time from conversation_summaries order by last_modified_time desc limit 100"""):
                    state='已终止标记' if killed else '未完全空闲' if busy else {
                      'CASCADE_RUN_STATUS_IDLE':'空闲','CASCADE_RUN_STATUS_RUNNING':'运行标记'}.get(status,'状态未知')
                    try: proj=project(json.loads(uris)[0])
                    except Exception: proj=UNKNOWN
                    recent.append(dict(src=src,key=short(key),proj=proj,state=state,when=date(when)))
    work={}
    with check('DeepSeek 工作区'):
        for w in readjson('workspace.json')['workspaces'].values():
            for key in w.get('sessionIds',[]): work[key]=project(w.get('path'))
        summaries.append('DeepSeek 工作区引用 %d 个会话，运行状态未知'%len(work))
    with check('DeepSeek 计划'):
        for key,v in readjson('schedule.json')['tasks'].items():
            rec=v.get('record') or {}
            target=(v.get('target') or {}).get('sessionId') or v.get('sessionId')
            rrule=str(rec.get('rrule',''))
            freq=re.search(r'FREQ=(DAILY|HOURLY|WEEKLY|MONTHLY|YEARLY)\b',rrule)
            rule={'rrule':'重复计划','after':'一次性'}.get(rec.get('kind'),'计划')
            if freq: rule+=' · '+dict(DAILY='每日',HOURLY='每小时',WEEKLY='每周',MONTHLY='每月',YEARLY='每年')[freq[1]]
            if target: rule+=' · 会话 '+short(target)
            status=v.get('status','active')
            upcoming,overdue=deep_next(rec,status)
            plans.append(dict(src='dsh',key=short(key),status={'active':'启用','inactive':'已结束','ended':'已结束','paused':'暂停'}.get(status,'未知'),
                      next=upcoming,overdue=overdue,
                      rule=rule,proj=work.get(target,UNKNOWN),when='计划记录 '+date(rec.get('scheduledAt'))+
                      ' · 上次投递 '+date((v.get('lastDelivery') or {}).get('deliveredAt'))))
    return dict(recent=sorted(recent,key=lambda r:r['when'],reverse=True),plans=plans,summary=summaries,missing=missing)


def system_sources():
    found=[]
    jobs=[]
    actions={}
    def inspect(value,where):
        for app,pattern in [('Codex',r'\bcodex(?:\.exe|\b)|OpenAI\.Codex'),('Antigravity',r'\bantigravity\b'),
                             ('agy',r'\bagy(?:\.exe|\b)'),('DeepSeek',r'deepseek harness|\bdsh\.cmd')]:
            if re.search(pattern,value,re.I):
                found.append(app+' · '+where)
    try:
        sch=scheduler()
        def visit(folder):
            try:
                for task in folder.GetTasks(1):
                    try:
                        pair=describe(task)
                        if pair:
                            info,entry=pair
                            jobs.append(info)
                            actions[info['action']]=entry
                            continue
                    except Exception: pass
                    for action in task.Definition.Actions:
                        if action.Type==0:
                            inspect(str(action.Path)+' '+str(action.Arguments),'任务计划程序 / '+('启用' if task.Enabled else '停用'))
                for sub in folder.GetFolders(0):
                    if sub.Name.lower()!='microsoft': visit(sub)
            except Exception: found.append('计划任务有部分不可读')
        visit(sch.GetFolder('\\'))
    except Exception: found.append('计划任务不可读')
    for root in (winreg.HKEY_LOCAL_MACHINE,winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root,r'SOFTWARE\Microsoft\Windows\CurrentVersion\Run') as k:
                for i in range(winreg.QueryInfoKey(k)[1]):
                    inspect(str(winreg.EnumValue(k,i)[1]),'注册表 Run')
        except OSError: found.append('有 Run 项不可读')
    for path in (HOME/'AppData/Roaming',Path('C:/ProgramData')):
        p=path/'Microsoft/Windows/Start Menu/Programs/Startup'
        if p.is_dir():
            for i in p.iterdir(): inspect(i.name,'启动文件夹')
    return list(dict.fromkeys(found)),jobs,actions
