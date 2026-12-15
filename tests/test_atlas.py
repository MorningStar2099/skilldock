import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from http.server import ThreadingHTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / '.runtime'))
from agent_atlas.adapters import events, session, transcript, discover_imported, discover_deepseek
from agent_atlas.core import Atlas, describe_file, normalized, walk_workspace, sensitive
from app import make_handler


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self): self.temp.cleanup()

    def write_log(self, entries, name='chat.jsonl'):
        p = self.root / name
        p.write_text('\n'.join(json.dumps(e, ensure_ascii=False) for e in entries), encoding='utf-8')
        return p

    def test_live_incomplete_tail_does_not_hide_messages(self):
        p = self.write_log([{'role': 'user', 'content': '你好'}, {'role': 'assistant', 'content': '已完成'}])
        with p.open('a') as f: f.write('\n{"unfinished":')
        self.assertEqual(len(list(events(p))), 2)

    def test_zstd_concatenated_frames(self):
        import zstandard
        p = self.root / 'session.v4.jsonl.zstd'
        compressor = zstandard.ZstdCompressor()
        p.write_bytes(compressor.compress(b'{"type":"session"}\n') + compressor.compress(b'{"type":"user/message"}\n'))
        self.assertEqual([x['type'] for x in events(p)], ['session', 'user/message'])

    def test_read_and_shell_calls_are_not_attributed_as_created_files(self):
        p = self.write_log([
            {'type': 'function_call', 'name': 'read', 'arguments': {'path': 'readme.md'}},
            {'type': 'function_call', 'name': 'exec_command', 'arguments': {'cmd': 'echo something > maybe.txt'}},
            {'type': 'function_call', 'name': 'write', 'arguments': {'file_path': 'created.txt'}},
            {'role': 'assistant', 'content': '<script>alert(1)</script>'}])
        messages, links = transcript(session('imported', 'x', path=p))
        self.assertEqual(links, [('created.txt', '记录到写入/编辑调用')])
        self.assertEqual(messages[-1]['text'], '<script>alert(1)</script>')

    def test_deepseek_metadata_and_transcript(self):
        import zstandard
        d = self.root / '.dsh/sessions/workspace/abc'
        d.mkdir(parents=True)
        raw = '\n'.join(json.dumps(r) for r in [
            {'type': 'session', 'cwd': str(self.root), 'createdAt': 1790000000000},
            {'type': 'session/title', 'data': {'title': 'Harness 测试'}},
            {'type': 'user/message', 'data': {'content': [{'type': 'text', 'text': '你好'}]}},
            {'type': 'assistant/message', 'data': {'message': {'role': 'assistant', 'content': [{'type': 'text', 'text': '完成'}]}}}])+'\n'
        (d / 'session.v4.jsonl.zstd').write_bytes(zstandard.ZstdCompressor().compress(raw.encode()))
        records = list(discover_deepseek(self.root))
        self.assertEqual(records[0]['title'], 'Harness 测试')
        self.assertEqual([m['text'] for m in transcript(records[0])[0]], ['你好', '完成'])

    def test_harness_injected_context_is_separate_from_user_prompt(self):
        p = self.write_log([
            {'type': 'user/message', 'data': {'content': [{'type':'text','text':'Time sampled while preparing turn 1, step 1: today'}]}},
            {'type': 'user/message', 'data': {'content': [{'type':'text','text':'请整理这个项目'}]}}])
        s = session('deepseek', 'test', path=p)
        s['kind'] = 'deepseek'
        self.assertEqual([m['role'] for m in transcript(s)[0]], ['context', 'user'])

    def test_workspace_excludes_dependencies_and_secrets(self):
        (self.root / 'node_modules').mkdir()
        (self.root / 'node_modules/dependency.txt').write_text('skip')
        (self.root / '.env').write_text('SECRET')
        (self.root / 'hello.md').write_text('hello')
        self.assertEqual([f['name'] for f in walk_workspace(self.root)['files']], ['hello.md'])
        self.assertTrue(sensitive(self.root / '.env.production'))

    @unittest.skipUnless(os.name == 'nt', 'Windows path normalization')
    def test_windows_extended_and_regular_paths_share_workspace(self):
        self.assertEqual(normalized(str(self.root)), normalized('\\\\?\\' + str(self.root)))

    def test_explicit_generic_import(self):
        p = self.write_log([{'role': 'user', 'content': '你好', 'cwd': str(self.root)}])
        (self.root / 'auth.json').write_text('{"messages":[{"role":"user","content":"secret"}]}')
        records = list(discover_imported(self.root))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]['title'], '你好')


class APITests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / 'work'
        self.workspace.mkdir()
        self.file = self.workspace / '中文 file.md'
        self.file.write_text('# 你好\nTest', encoding='utf-8')
        self.video = self.workspace / 'sample.mp4'
        self.video.write_bytes(b'0123456789')
        self.atlas = Atlas(self.root / 'data', self.root)
        s = session('imported', 'x', '测试', self.workspace)
        s['linked_files'] = []
        self.atlas.sessions[s['id']] = s
        self.atlas.workspaces[normalized(self.workspace)] = walk_workspace(self.workspace)
        self.server = ThreadingHTTPServer(('127.0.0.1', 0), make_handler(self.atlas, 'test-token'))
        self.url = f'http://127.0.0.1:{self.server.server_port}'
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown(); self.server.server_close(); self.temp.cleanup()

    def get(self, path, auth=True, extra=None):
        headers = {'X-Atlas-Token': 'test-token'} if auth else {}
        headers.update(extra or {})
        return urlopen(Request(self.url+path, headers=headers))

    def test_api_requires_token_and_rejects_foreign_origin(self):
        with self.assertRaises(HTTPError) as e: self.get('/api/overview', auth=False)
        self.assertEqual(e.exception.code, 403)
        with self.assertRaises(HTTPError) as e: self.get('/api/overview', extra={'Origin':'https://evil.example'})
        self.assertEqual(e.exception.code, 403)

    def test_file_inventory_and_unicode_preview(self):
        d = json.load(self.get('/api/overview'))
        s = d['sessions'][0]
        self.assertEqual(s['file_count'], 2)
        f = next(f for f in s['files'] if f['kind'] == 'text')
        text = json.load(self.get('/api/preview?id=imported%3Ax&file='+f['id']))['text']
        self.assertEqual(text, '# 你好\nTest')

    def test_file_id_cannot_read_arbitrary_paths(self):
        with self.assertRaises(HTTPError) as e: self.get('/api/preview?id=imported%3Ax&file=..%2Fetc%2Fpasswd')
        self.assertEqual(e.exception.code, 404)

    def test_video_range_for_seeking(self):
        f = describe_file(self.video, self.workspace)
        r = self.get('/api/content?id=imported%3Ax&file='+f['id'], extra={'Range':'bytes=2-5'})
        self.assertEqual(r.status, 206)
        self.assertEqual(r.read(), b'2345')
        self.assertEqual(r.headers['Content-Range'], 'bytes 2-5/10')

    def test_unknown_file_format_never_served_as_active_html(self):
        f = describe_file(self.file, self.workspace)
        with self.assertRaises(HTTPError) as e: self.get('/api/content?id=imported%3Ax&file='+f['id'])
        self.assertEqual(e.exception.code, 415)


if __name__ == '__main__': unittest.main(verbosity=2)
