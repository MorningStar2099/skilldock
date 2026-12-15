"""One panel per SkillDock instance. Sampling is demand-driven."""
import time
import pythoncom
from .control import Controller, Refused, require
from .observe import APPS, Monitor, configure, sample
from .external import External
from .records import system_sources, read_status


class Panel:
    def __init__(self,folder):
        self.monitor=Monitor()
        self.external=External()
        self.problem=''
        try: self.ctrl=Controller(folder/'.jobs')
        except (Refused,OSError):
            self.ctrl=None
            self.problem='托管记录不能验证或目录不可写，托管操作已暂停。'

    def snapshot(self):
        rows=sample()
        slots,owners=self.ctrl.inspect(rows) if self.ctrl else ([],{})
        groups=self.monitor.scan(rows,owners,time.time())
        desktops=self.external.snapshot(rows,groups)
        for g in groups:
            if g['managed'] and not next(s['valid'] for s in slots if s['src']==g['managed']):
                g['blocked']=True
                g['why'].append('含未知或受保护进程，已锁定控制操作')
        return dict(groups=groups,slots=slots,apps=APPS.copy(),desktops=desktops,problem=self.problem,
                    services=self.external.services,commands=self.external.commands,warning=self.external.warning,at=time.strftime('%H:%M:%S'))

    def call(self,data,programs):
        pythoncom.CoInitialize()
        try:
            configure(programs)
            if data=={'op':'state'}: return self.snapshot()
            if data=={'op':'plans'}:
                system,jobs,self.external.schedules=system_sources()
                return dict(system=system,windowsJobs=jobs,**read_status())
            require(all(type(v)==str and len(v)<=64 for v in data.values()),'无效参数')
            op=data.get('op')
            if op in ('prepare','apply'): return self.external.call(data)
            require(self.ctrl and set(data)=={'op','src','generation','force'},'拒绝未定义操作')
            msg=self.ctrl.perform(op,data['src'],data['generation'],data['force'],
                                  sample() if op in ('start','restart') else {})
            return dict(message=msg)
        finally: pythoncom.CoUninitialize()
