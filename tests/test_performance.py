import json
import tempfile
import unittest
from pathlib import Path
from agent_atlas.core import Atlas
from agent_atlas.adapters import session


class CacheTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.data = self.home / 'index'
        self.app = Atlas(self.data, self.home)
        self.chat = session('imported','foo','Test',path=self.home/'example.json')
        self.chat.update(model=None,kind='generic_json')
        self.app.sessions[self.chat['id']] = self.chat

    def test_null_fields_and_invalidating_queries(self):
        self.assertEqual(self.app.overview(q='test')['total'],1)
        self.assertEqual(self.app.overview(q='missing')['total'],0)
        self.chat['title']='Missing'
        self.app.version += 1
        self.assertEqual(self.app.overview(q='missing')['total'],1)
        self.app.save_index()
        other=Atlas(self.data, self.home, defer_inventory=True)
        other.await_inventory()
        self.assertEqual(other.overview(q='missing')['total'],1)

    def test_lazy_message_keeps_full_export_and_revision(self):
        text='abc'*50000
        path=Path(self.chat['path'])
        path.write_text(json.dumps({'messages':[dict(role=r,content=text) for r in ('user','assistant','tool')]}))
        sid=self.chat['id']
        page=self.app.detail(sid, compact=True)
        self.assertTrue(all(x['deferred'] for x in page['messages']))
        self.assertLess(len(json.dumps(page)),5000)
        self.assertEqual(self.app.message(sid,2,page['revision'])['text'],text)
        with self.assertRaises(ValueError):self.app.message(sid,2,'obsolete')
        self.assertEqual(self.app.detail(sid)['messages'][0]['text'],text)
        self.assertIn(text,self.app.export_markdown(sid).read_text('utf8'))
