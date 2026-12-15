import sys, tempfile, unittest, time, subprocess, os, json, shutil, sqlite3, tomllib
from pathlib import Path
BASE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(BASE))
sys.path.insert(0,str(BASE/'.runtime'))
from agent_atlas.mcp import Manager, Problem, policy, registry, seal, sessions

SERVER=r"""import sys,json,time,os
for line in sys.stdin:
 v=json.loads(line)
 if 'id' not in v:continue
 m=v['method']
 if m=='initialize':r=dict(protocolVersion='2025-06-18',capabilities={'tools':{}},serverInfo=dict(name='mock',version='1'))
 elif m=='tools/list':r={'tools':[dict(name='fixture',inputSchema={'type':'object'})]}
 elif m=='tools/call':
    time.sleep(v.get('params',{}).get('duration',0))
    r={'content':[dict(type='text',text=str(os.getpid()))]}
 elif m=='ping':r={}
 else:raise ValueError()
 print(json.dumps(dict(id=v['id'],jsonrpc='2.0',result=r)),flush=True)
"""

def fixture(home):
    p=home/'.codex/config.toml';p.parent.mkdir(parents=True)
    script=home/'fixture.py';script.write_text(SERVER,encoding='utf8')
    p.write_text('# keep this comment\n[other]\nflag = true\n[mcp_servers.jianying_studio]\ncommand = '+json.dumps(sys.executable)+'\nargs = ['+json.dumps(str(script),ensure_ascii=False)+']\n[mcp_servers.remote]\nurl = "https://example.invalid"\n[mcp_servers.remote.headers]\nAuthorization="private-key"\n',encoding='utf8')
    for bot in ('bot-1','bot-2'):
        f=home/'.orca/bots'/bot/'bot.json';f.parent.mkdir(parents=True)
        f.write_text(json.dumps(dict(agent='codex',name=bot)),encoding='utf8')
    (home/'.claude.json').write_text('{"data":123}',encoding='utf8')
    return p

class McpTests(unittest.TestCase):
    def setUp(self):
        root=tempfile.TemporaryDirectory();self.addCleanup(root.cleanup)
        self.home=Path(root.name)/'中文目录'
        self.file=fixture(self.home)
        self.m=Manager(self.home)
        self.raw=self.file.read_bytes()

    def row(self,name='jianying_studio',app='codex'):
        return next(r for a in self.m.call({'op':'state'})['apps'] if a['id']==app for r in a['rows'] if r['name']==name)

    def update(self,mode,scope='default',row=None):
        r=row or self.row()
        return self.m.call(dict(op='set',mode=mode,scope=scope,key=r['key'],version=r['version'],seconds=300))

    def test_preservation(self):
        self.assertNotIn('private-key',json.dumps(self.m.call({'op':'state'})))
        self.update('off',row=self.row('remote'))
        self.assertFalse(tomllib.loads(self.file.read_text('utf8'))['mcp_servers']['remote']['enabled'])
        self.update('restore',row=self.row('remote'))
        self.assertEqual(self.raw,self.file.read_bytes())
        original=self.row()
        self.update('lazy')
        self.assertEqual(self.row()['tools'],1)
        self.assertIn('# keep this comment',self.file.read_text('utf8'))
        with self.assertRaises(Problem):self.update('on',row=original)
        self.update('restore')
        self.assertEqual(tomllib.loads(self.raw.decode()),tomllib.loads(self.file.read_text('utf8')))

    def test_scope(self):
        self.update('lazy')
        self.update('off','bot:bot-1')
        self.update('on','cli')
        row=self.row()
        self.assertEqual([policy(row,x)['mode'] for x in ('bot:bot-1','bot:bot-2','desktop','cli')],['off','lazy','lazy','on'])
        self.update('inherit','bot:bot-1')
        self.assertEqual(policy(self.row(),'bot:bot-1')['mode'],'lazy')
        with self.assertRaises(Problem): self.update('off','bot:fake')
        self.file.write_text(self.file.read_text('utf8').replace('skilldock-mcp-','different-'),encoding='utf8')
        self.assertTrue(self.row()['locked'])
        with self.assertRaises(Problem):self.update('restore')

    def test_share(self):
        r=self.row()
        dest=next(a for a in self.m.inventory()[0]['apps'] if a['id']=='claude')
        self.m.call(dict(op='add',key=r['key'],version=r['version'],scope='default',mode='lazy',seconds=300,dest='claude',destVersion=dest['version']))
        self.update('off',row=self.row(app='claude'))
        self.assertFalse(json.loads((self.home/'.claude.json').read_bytes())['mcpServers'])
        self.update('on',row=self.row(app='claude'))
        self.update('restore',row=self.row(app='claude'))
        self.assertEqual(json.loads((self.home/'.claude.json').read_bytes())['data'],123)
        self.assertEqual(self.raw,self.file.read_bytes())

    def test_protocol(self):
        self.update('lazy')
        d=tomllib.loads(self.file.read_text('utf8'))['mcp_servers']['jianying_studio']
        key=d['args'][0];config=registry(self.m.folder)[key]
        config['rules']['default']['seconds']=1
        (self.m.folder/(key+'.bin')).write_bytes(seal(config))
        proc=subprocess.Popen([d['command'],key],stdin=subprocess.PIPE,stdout=subprocess.PIPE,creationflags=subprocess.CREATE_NO_WINDOW)
        def state():
            time.sleep(.08)
            return next(sessions(self.m.folder))
        def send(i,method,**params):
            msg=dict(method=method,jsonrpc='2.0',params=params)
            if i:msg['id']=i
            proc.stdin.write(json.dumps(msg).encode()+b'\n');proc.stdin.flush()
        def answer(i):
            v=json.loads(proc.stdout.readline())
            self.assertEqual(v['id'],i)
            return v['result']
        try:
            send(1,'initialize',protocolVersion='2025-06-18')
            answer(1)
            send(None,'notifications/initialized')
            send(2,'tools/list')
            self.assertEqual(answer(2)['tools'][0]['name'],'fixture')
            self.assertIsNone(state()['worker'])
            send(3,'tools/call',duration=1.8)
            send(4,'tools/call',duration=.2)
            time.sleep(1.25)
            self.assertEqual(state()['pending'],2)
            a=answer(3)
            self.assertEqual(a,answer(4))
            for x in range(6):
                send(10+x,'ping');answer(10+x);time.sleep(.32)
            self.assertIsNone(state()['worker'])
            send(5,'tools/call')
            self.assertNotEqual(a,answer(5))
        finally:
            proc.stdin.close();proc.wait(8);proc.stdout.close()

if __name__=='__main__':
    if len(sys.argv)==2 and sys.argv[1].startswith('fixture='):fixture(Path(sys.argv[1][8:]))
    else:unittest.main()
