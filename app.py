"""SkillDock: native Windows window + loopback-only local index service."""
from __future__ import annotations

import argparse
import json
import mimetypes
import os
import secrets
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
if not getattr(sys, 'frozen', False):
    sys.path.insert(0, str(BASE / '.runtime'))

from agent_atlas.core import Atlas


def make_handler(atlas, token):
    from agent_atlas.library import Library
    from agent_atlas.canvas import Canvas
    from agent_atlas.discovery import Discovery
    discovery=Discovery(atlas)
    library=Library(atlas)
    canvas=Canvas(library)
    tasks = None
    mcp_manager = None
    task_lock = threading.Lock()
    prefs_file = atlas.data_dir / 'dock.json'

    def preferences():
        try:
            return json.loads(prefs_file.read_text(encoding='utf8'))
        except (OSError, ValueError):
            return {}
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args): pass

        def send(self, status, body, mime='application/json; charset=utf-8', extra=None):
            if isinstance(body, (dict, list)): body = json.dumps(body, ensure_ascii=False).encode('utf-8')
            elif isinstance(body, str): body = body.encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', mime)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'private, max-age=86400' if mime in ('image/png','image/svg+xml') else 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.send_header('Referrer-Policy', 'no-referrer')
            self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' blob:; frame-src 'self'; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'self'")
            if extra:
                for k, v in extra.items(): self.send_header(k, v)
            self.end_headers()
            try: self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError): pass

        def authorized(self, query):
            supplied = self.headers.get('X-Atlas-Token') or query.get('token', [''])[0]
            expected_host = f'127.0.0.1:{self.server.server_port}'
            origin = self.headers.get('Origin')
            return (self.headers.get('Host') == expected_host and
                    (not origin or origin == 'http://' + expected_host) and
                    secrets.compare_digest(supplied, token))

        def do_GET(self):
            url = urlparse(self.path)
            q = parse_qs(url.query)
            one = lambda key, default='': q.get(key, [default])[0]
            if url.path == '/health': return self.send(200, {'app': 'SkillDock', 'version': '0.1.0'})
            if url.path.startswith('/api/') and not self.authorized(q):
                return self.send(403, {'error': '无效的本地访问凭据'})
            try:
                if url.path == '/api/preferences':
                    return self.send(200, preferences())
                if url.path == '/api/status':
                    return self.send(200, dict(sources=atlas.sources, scanning=atlas.scanning,
                                              progress=atlas.progress, last_scan=atlas.last_scan, version=atlas.version))
                if url.path.startswith(('/api/overview', '/api/session', '/api/message', '/api/asset',
                                        '/api/files', '/api/preview', '/api/content', '/api/history')):
                    atlas.await_inventory()
                if url.path == '/api/overview':
                    data = atlas.overview(one('q'), one('source', 'all'), one('scope', 'all'),
                                                       max(0, int(one('offset', '0'))), min(200, max(1, int(one('limit', '80')))),
                                                       one('sort', 'updated'), one('dir', 'desc'),
                                                       max(0, int(one('after', '0'))), max(0, int(one('before', '0'))),
                                                       max(0, int(one('minFiles', '0'))), one('has', ''), one('project', ''))
                    if one('compact'):
                        data['sessions'] = [{k: v for k,v in x.items() if k != 'files'} for x in data['sessions']]
                    return self.send(200, data)
                if url.path == '/api/history/plan':
                    return self.send(200, atlas.history.plan(
                        [x for x in one('ids', '').split(',') if x],
                        one('workspace') in ('1', 'true'), one('products') not in ('0', 'false')))
                if url.path == '/api/history/trash':
                    return self.send(200, {'items': atlas.history.trashed(), 'hidden':list(atlas.management.hidden_rows.values())})
                if url.path == '/api/history/audit':
                    return self.send(200, {'events': atlas.history.read_audit(
                        min(300, max(1, int(one('limit', '60')))))})
                if url.path == '/api/session':
                    return self.send(200, atlas.detail(one('id'), max(0, int(one('offset', '0'))), compact=bool(one('compact'))))
                if url.path == '/api/message':
                    return self.send(200, atlas.message(one('id'), int(one('index')), one('revision')))
                if url.path == '/api/assets':
                    return self.send(200, atlas.assets.list(
                        one('q'), one('kind', 'all'), one('source', 'all'), one('folder', ''),
                        max(0, int(one('since', '0'))), max(0, int(one('until', '0'))),
                        max(0, int(one('minSize', '0'))), max(0, int(one('maxSize', '0'))),
                        one('scope', 'all'), one('sort', 'modified'), one('dir', 'desc'),
                        max(0, int(one('offset', '0'))), min(300, max(1, int(one('limit', '240'))))))
                if url.path == '/api/asset/plan':
                    return self.send(200, atlas.assets.plan([x for x in one('ids', '').split(',') if x]))
                if url.path == '/api/asset/folders':
                    return self.send(200, {'folders': atlas.assets.folders()})
                if url.path == '/api/files':
                    s = atlas.get_session(one('id'))
                    return self.send(200, {'files': atlas.files_for(s)})
                if url.path == '/api/preview': return self.send(200, atlas.preview(one('id'), one('file')))
                if url.path == '/api/skills':
                    data = atlas.skills.manifest(scan_if_empty=False)
                    hidden = atlas.management.hidden_ids('skill')
                    data['skills'] = [x for x in data['skills'] if x['id'] not in hidden]
                    data['stats'].update(total=len(data['skills']), orphan=sum(not x['enabled'] for x in data['skills']),
                                         conflicts=sum(bool(x['conflict']) for x in data['skills']))
                    if one('compact'):
                        for x in data['skills']:
                            x.pop('instances', None)
                            x['cells'] = {k: {name: c[name] for name in ('origin','note','readonly','state') if name in c}
                                          for k,c in x['cells'].items()}
                    return self.send(200, data)
                if url.path == '/api/skill': return self.send(200, atlas.skills.detail(one('id')))
                if url.path == '/api/skill/snapshots':
                    return self.send(200, {'snapshots': atlas.skills.store.snapshots()})
                if url.path == '/api/skill/audit':
                    return self.send(200, {'events': atlas.skills.store.read_audit(min(500, max(1, int(one('limit', '80')))))})
                if url.path == '/api/content':
                    f = atlas.file_by_id(one('id'), one('file'))
                    if f['kind'] not in ('image', 'audio', 'video', 'pdf'):
                        return self.send(415, {'error': '此文件请使用文字预览'})
                    # Range support for video/audio seeking. Files stream in chunks.
                    p = Path(f['path']); size = p.stat().st_size
                    start, end = 0, size-1
                    requested = self.headers.get('Range', '')
                    if requested.startswith('bytes='):
                        first, last = requested[6:].split('-', 1)
                        if first: start = int(first); end = min(int(last) if last else size-1, size-1)
                        elif last: start = max(0, size-int(last))
                    if start > end or start < 0: return self.send(416, '', extra={'Content-Range': f'bytes */{size}'})
                    self.send_response(206 if requested else 200)
                    self.send_header('Content-Type', mimetypes.guess_type(p)[0] or 'application/octet-stream')
                    self.send_header('Content-Length', str(end-start+1))
                    self.send_header('Accept-Ranges', 'bytes')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    if requested: self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
                    self.end_headers()
                    with p.open('rb') as stream:
                        stream.seek(start); remaining = end-start+1
                        while remaining:
                            chunk = stream.read(min(262144, remaining))
                            if not chunk: break
                            try: self.wfile.write(chunk)
                            except (BrokenPipeError, ConnectionResetError): break
                            remaining -= len(chunk)
                    return
                assets = {'/library.js':('library.js','text/javascript; charset=utf-8'),'/canvas.js':('canvas.js','text/javascript; charset=utf-8'),'/library.css':('library.css','text/css; charset=utf-8'),'/mcp.js': ('mcp.js','text/javascript; charset=utf-8'), '/mcp.css': ('mcp.css','text/css; charset=utf-8'), '/tasks.js': ('tasks.js','text/javascript; charset=utf-8'), '/tasks.css': ('tasks.css','text/css; charset=utf-8'), '/': ('index.html', 'text/html; charset=utf-8'), '/app.js': ('app.js', 'text/javascript; charset=utf-8'),
                          '/skills.js': ('skills.js', 'text/javascript; charset=utf-8'),
                          '/history.js': ('history.js', 'text/javascript; charset=utf-8'),
                          '/assets.js': ('assets.js', 'text/javascript; charset=utf-8'),
                          '/style.css': ('style.css', 'text/css; charset=utf-8'), '/icon.svg': ('icon.svg', 'image/svg+xml')}
                if url.path.startswith('/logos/'):
                    import re
                    name = url.path[7:]
                    if re.fullmatch('[a-z0-9-]+[.]png', name):
                        return self.send(200, (BASE/'web'/'logos'/name).read_bytes(), 'image/png')
                if url.path in assets:
                    name, mime = assets[url.path]
                    return self.send(200, (BASE / 'web' / name).read_bytes(), mime)
                self.send(404, {'error': '页面不存在'})
            except FileNotFoundError as e: self.send(404, {'error': str(e)})
            except PermissionError as e: self.send(403, {'error': str(e)})
            except (ValueError, KeyError) as e: self.send(400, {'error': str(e)})
            except Exception as e: self.send(500, {'error': str(e)})

        def do_POST(self):
            url = urlparse(self.path)
            if not self.authorized(parse_qs(url.query)): return self.send(403, {'error': '无效的本地访问凭据'})
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if url.path == '/api/skill/import-part':
                    if self.headers.get('X-Atlas-Token')!=token or not 0<=size<=4*1024*1024:return self.send(400,{'error':'上传分片不合法'})
                    query=parse_qs(url.query)
                    chunk=self.rfile.read(size)
                    if len(chunk)!=size:raise ValueError('传输不完整')
                    return self.send(200,library.part(query['ticket'][0],query['file'][0],int(query['offset'][0]),chunk))
                if size<0 or size > (1024*1024 if url.path=='/api/skill/canvas' else 262144): return self.send(413, {'error': '请求过大'})
                data = json.loads(self.rfile.read(size) or b'{}')
                if url.path == '/api/preferences':
                    with atlas.lock:
                        prefs = preferences()
                        prefs.update({k:data[k] for k in ('stars', 'dark', 'layout', 'compact') if k in data})
                        tmp = prefs_file.with_suffix('.tmp')
                        tmp.write_text(json.dumps(prefs), encoding='utf8')
                        tmp.replace(prefs_file)
                    return self.send(200, prefs)
                if url.path not in ('/api/window/show', '/api/shutdown'):
                    atlas.await_inventory()
                if url.path == '/api/mcp':
                    nonlocal mcp_manager
                    if not isinstance(data,dict) or self.headers.get('X-Atlas-Token')!=token:
                        return self.send(403,{'error':'请从本机工作台操作'})
                    from agent_atlas.mcp import Manager,Problem
                    with task_lock:
                        if mcp_manager is None:mcp_manager=Manager(atlas.home)
                    try:return self.send(200,mcp_manager.call(data))
                    except Problem as e:return self.send(409,{'error':str(e)})
                    except Exception as e:return self.send(500,{'error':'MCP 配置未能完成更新，请刷新检查。'+type(e).__name__})
                if url.path == '/api/tasks':
                    nonlocal tasks
                    if not isinstance(data,dict) or self.headers.get('X-Atlas-Token')!=token:
                        return self.send(403,{'error':'请从本机工作台操作'})
                    from agent_atlas.tasks.panel import Panel, Refused
                    try:
                        with task_lock:
                            if tasks is None: tasks=Panel(atlas.data_dir/'tasks')
                            reply=tasks.call(data,atlas.skills.programs)
                        return self.send(200,reply)
                    except Refused as e: return self.send(409,{'error':str(e)})
                    except Exception as e:
                        return self.send(500,{'error':'无法完成后台任务操作，请刷新核对。'+type(e).__name__})
                if url.path == '/api/manage/reveal':return self.send(200,atlas.management.reveal(data))
                if url.path == '/api/manage/plan': return self.send(200,atlas.management.plan(data))
                if url.path == '/api/manage/apply': return self.send(200,atlas.management.apply(data))
                if url.path == '/api/manage/visibility':
                    return self.send(200,atlas.management.visibility(data['type'],data['id'],bool(data.get('restore'))))
                if url.path in ('/api/asset/plan','/api/history/plan'):
                    ids=list(dict.fromkeys(str(i) for i in data['ids']))
                    if url.path=='/api/asset/plan': return self.send(200,atlas.assets.plan(ids))
                    return self.send(200,atlas.history.plan(ids,bool(data.get('dropWorkspace')),bool(data.get('dropProducts'))))
                if url.path == '/api/scan': return self.send(200, {'started': atlas.start_scan()})
                if url.path == '/api/add-root':
                    atlas.add_root(data.get('path', ''))
                    return self.send(200, {'ok': True})
                if url.path == '/api/reveal':
                    if data.get('file'):
                        f = atlas.file_by_id(data['id'], data['file'])
                        if os.name == 'nt': subprocess.Popen(['explorer.exe', '/select,', f['path']])
                    else:
                        s = atlas.get_session(data['id'])
                        p = Path(s['cwd'])
                        if not s['cwd'] or not p.is_dir(): raise FileNotFoundError('工作区路径不存在')
                        if os.name == 'nt': os.startfile(str(p))
                    return self.send(200, {'ok': True})
                if url.path.startswith('/api/skill/') and self.headers.get('X-Atlas-Token')==token:
                    if url.path=='/api/skill/discover':
                        if data.get('op')=='pick':
                            if not hasattr(self.server,'choose_folder'):raise ValueError('请在桌面版选择文件夹，或直接填写完整路径')
                            choice=self.server.choose_folder()
                            return self.send(200,dict(path=(choice if isinstance(choice,str) else str(choice[0])) if choice else ''))
                        return self.send(200,discovery.call(data))
                    if url.path=='/api/skill/canvas':
                        if data['op']=='reveal-result':
                            r=canvas.call(dict(id=data['id'],op='status'))
                            path=Path(r['paths'][data['node']])
                            if not atlas.headless and path.is_file():os.startfile(str(path.parent))
                            return self.send(200,dict(path=str(path)))
                        return self.send(200,canvas.call(data))
                    if url.path=='/api/skill/targets':return self.send(200,library.targets(data['id']))
                    if url.path=='/api/skill/mount':return self.send(200,library.change(data))
                    if url.path=='/api/skill/import-begin':return self.send(200,library.begin(data['name']))
                    if url.path=='/api/skill/import-end':return self.send(200,library.finish(data['ticket']))
                    if url.path=='/api/skill/import-cancel':return self.send(200,library.cancel(data['ticket']))
                if url.path == '/api/skill/create':
                    return self.send(200, atlas.skills.create(data.get('name',''),data.get('agent',''),
                                                               data.get('description',''),data.get('text','')))
                if url.path == '/api/export':
                    dest = atlas.export_markdown(data['id'])
                    if os.name == 'nt' and not getattr(atlas, 'headless', False):
                        subprocess.Popen(['explorer.exe', '/select,', str(dest)])
                    return self.send(200, {'path': str(dest)})
                if url.path == '/api/skill/toggle':
                    return self.send(200, atlas.skills.toggle(str(data.get('skillId') or data.get('id', '')),
                                                              str(data.get('agent', '')),
                                                              bool(data.get('enable', data.get('enabled')))))
                if url.path == '/api/skill/distribute':
                    return self.send(200, atlas.skills.distribute(str(data.get('skillId') or data.get('id', '')),
                                                                  list(data.get('targets') or []),
                                                                  str(data.get('mode', 'copy'))))
                if url.path == '/api/skill/conflict':
                    return self.send(200, atlas.skills.conflict_pair(str(data.get('skillId') or data.get('id', ''))))
                if url.path == '/api/skill/resolve':
                    return self.send(200, atlas.skills.resolve_conflict(str(data.get('skillId') or data.get('id', '')),
                                                                        str(data.get('agent', '')),
                                                                        str(data.get('action', ''))))
                if url.path == '/api/skill/restore':
                    return self.send(200, atlas.skills.decide(str(data.get('snapshotId') or data.get('snapshot', '')),
                                                              bool(data.get('keep'))))
                if url.path == '/api/skill/reveal':
                    return self.send(200, atlas.skills.reveal(str(data.get('path', ''))))
                if url.path == '/api/skill/open':
                    return self.send(200, atlas.skills.open_default(str(data.get('id', ''))))
                if url.path == '/api/skill/write':
                    return self.send(200, atlas.skills.set_write(bool(data.get('enabled'))))
                if url.path == '/api/skill/add-root':
                    return self.send(200, atlas.skills.add_root(data.get('path', '')))
                if url.path in ('/api/skill/scan', '/api/skills/scan'):
                    return self.send(200, atlas.skills.scan())
                if url.path == '/api/asset/delete':
                    ids = [str(x) for x in (data.get('ids') or []) if str(x).strip()]
                    if not ids: raise ValueError('请选择要删除的产物')
                    return self.send(200, atlas.assets.delete(ids))
                if url.path == '/api/asset/reveal':
                    path = atlas.assets.reveal(str(data.get('id', '')))
                    if os.name == 'nt': subprocess.Popen(['explorer.exe', '/select,', path])
                    return self.send(200, {'ok': True, 'path': path})
                if url.path == '/api/history/delete':
                    ids = [str(x) for x in (data.get('ids') or []) if str(x).strip()]
                    if not ids: raise ValueError('请选择要删除的对话')
                    return self.send(200, atlas.history.execute(ids, bool(data.get('dropWorkspace')),
                                                                bool(data.get('dropProducts', False))))
                if url.path == '/api/history/undo':
                    return self.send(200, atlas.history.undo(str(data.get('trash') or data.get('id', ''))))
                if url.path == '/api/history/purge':
                    return self.send(200, atlas.history.purge(str(data.get('trash') or data.get('id', ''))))
                if url.path == '/api/window/show' and hasattr(self.server, 'show_window'):
                    self.server.show_window()
                    return self.send(200, {'ok': True})
                if url.path == '/api/shutdown' and hasattr(self.server, 'quit_window'):
                    self.server.quit_window()
                    return self.send(200, {'ok': True})
                if url.path == '/api/shutdown':
                    threading.Thread(target=self.server.shutdown, daemon=True).start()
                    return self.send(200, {'ok': True})
                self.send(404, {'error': '操作不存在'})
            except FileNotFoundError as e: self.send(404, {'error': str(e)})
            except PermissionError as e: self.send(403, {'error': str(e)})
            except Exception as e: self.send(400, {'error': str(e)})
    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--serve', action='store_true', help='只启动本机服务，用于开发/测试')
    parser.add_argument('--tray', action='store_true', help='启动后收起至托盘')
    parser.add_argument('--port', type=int, default=0)
    parser.add_argument('--data-dir', type=Path)
    parser.add_argument('--home', type=Path, help='开发测试使用的 Agent 数据根目录')
    args = parser.parse_args()
    data_dir = args.data_dir or ((Path(sys.executable).parent if getattr(sys, 'frozen', False) else BASE) / 'data')
    from agent_atlas.tray import restore_running, install_tray
    if not args.serve and restore_running(data_dir):
        return
    atlas = Atlas(data_dir, args.home, defer_inventory=True)
    atlas.headless = args.serve
    token = secrets.token_urlsafe(32)
    server = ThreadingHTTPServer(('127.0.0.1', args.port), make_handler(atlas, token))
    server.daemon_threads = True
    server.start_in_tray = args.tray
    url = f'http://127.0.0.1:{server.server_port}/#{token}'
    (data_dir / 'server.json').write_text(json.dumps({'url': url, 'pid': os.getpid()}, ensure_ascii=False), encoding='utf-8')
    if args.serve:
        print(f'SkillDock listening on 127.0.0.1:{server.server_port}', flush=True)
        try: server.serve_forever()
        except KeyboardInterrupt: pass
    else:
        import webview
        threading.Thread(target=server.serve_forever, daemon=True).start()
        window = webview.create_window('SkillDock · 本地技能工作台', url, width=1560, height=980,
                                       min_size=(1080, 700), background_color='#f5f7fa')
        try:
            server.choose_folder=lambda:window.create_file_dialog(webview.FileDialog.FOLDER)
            webview.start(install_tray, (window, server, BASE / 'web' / 'app.ico', data_dir), gui='edgechromium', private_mode=True)
        finally:
            server.shutdown()
    server.server_close()
    (data_dir / 'server.json').unlink(missing_ok=True)


if __name__ == '__main__':
    if sys.argv[1:2]==['--task-worker']:
        from agent_atlas.tasks.worker import run
        sys.exit(run(sys.argv[2:]))
    try: main()
    except Exception:
        import traceback
        log_dir = Path(sys.executable).parent if getattr(sys, 'frozen', False) else BASE
        (log_dir / 'startup-error.log').write_text(traceback.format_exc(), encoding='utf-8')
        if getattr(sys, 'frozen', False):
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, '启动失败，详情见软件目录中的 startup-error.log。\n请确认 Windows WebView2 Runtime 已安装。', 'SkillDock', 16)
        else: raise
