"""Mirror immutable originals and preserve native edits; fixtures only."""
from pathlib import Path
import json
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from workbench.learning import Memory
from workbench.native_sync import digest, ensure_document, ensure_page, source_document, source_versions


class FixtureAPI:
    def __init__(self): self.calls=[]; self.document=None
    def call(self,method,path,**kwargs):
        self.calls.append((method,path,kwargs))
        if method=='POST':
            payload=kwargs['json']
            self.document=dict(id='fixture-id',knowledge_base_id='kb',metadata={'content':payload['content']})
        return {'data':self.document}


class NativeSyncTests(unittest.TestCase):
    def test_old_and_new_citations_keep_distinct_native_originals(self):
        with tempfile.TemporaryDirectory() as temporary:
            memory=Memory(Path(temporary)/'memory.sqlite3')
            meta=dict(title='Source',scope='prototype',boundary='UI evidence',path='src/view.js',source_sha256=digest('old'))
            memory.observe([dict(id='fixture',content='old',meta=meta)])
            old=memory.sources()[0]
            memory.observe([dict(id='fixture',content='new',meta=dict(meta,scope='implementation',source_sha256=digest('new')))])
            current=memory.sources()[0]
            topics=[dict(references=[dict(source_id='fixture',revision=old['revision']),dict(source_id='fixture',revision=current['revision'])])]
            versions=source_versions(memory,topics,{'fixture':current})
            self.assertEqual(len(versions),2)
            historical=versions['fixture',old['revision']]
            self.assertEqual(historical['scope'],'prototype')
            self.assertIn('text\nold\n',source_document(memory,historical))
            self.assertIn('text\nnew\n',source_document(memory,current))

    def test_unknown_cited_version_fails_before_native_publication(self):
        class Memory:
            def sources(self):return [dict(id='fixture',revision='current')]
            def snapshot(self,*args):raise ValueError('Unknown source revision')
        with self.assertRaises(ValueError):
            source_versions(Memory(),[dict(references=[dict(source_id='fixture',revision='missing')])],{})

    def test_large_source_file_preserves_utf8_and_markup_without_model_calls(self):
        class FileAPI(FixtureAPI):
            def __init__(self):
                super().__init__()
                self.client = self
                self.raw = b''

            def call(self, method, path, **kwargs):
                self.calls.append((method, path, kwargs))
                if method == 'POST':
                    self.raw = kwargs['files']['file'][1]
                    self.document = dict(id='file-fixture', knowledge_base_id='kb')
                return {'data': self.document}

            def get(self, path):
                if path != '/knowledge/file-fixture/download':
                    raise AssertionError('Unexpected download')
                return SimpleNamespace(content=self.raw, raise_for_status=lambda: None)

        with tempfile.TemporaryDirectory() as temporary, patch('workbench.native_sync.MANIFEST', Path(temporary) / 'mirror.json'):
            api = FileAPI()
            manifest = dict(documents={}, pages={})
            content = '<input value="原始内容"><script>原样保存()</script>\r\n' + '长源码中文\n' * 40000
            self.assertGreater(len(content), 200000)
            saved = ensure_document(api, manifest, 'large-revision', 'kb', '原始文件.txt', content, {'kb': {}}, file_mode=True)
            request = api.calls[0][2]
            self.assertEqual(api.raw, content.encode('utf-8'))
            self.assertEqual(saved['sha256'], digest(content))
            processing = json.loads(request['data']['process_config'])
            for name in ('summary_enabled', 'wiki_enabled', 'enable_multimodel', 'graph_enabled'):
                self.assertFalse(processing[name])
            self.assertFalse(processing['question_generation_config']['enabled'])
            self.assertEqual(ensure_document(api, manifest, 'large-revision', 'kb', '原始文件.txt', content, {'kb': {}}, file_mode=True), saved)
            self.assertEqual(sum(method == 'POST' for method, _, _ in api.calls), 1)
            api.raw += '用户更改'.encode('utf-8')
            with self.assertRaisesRegex(RuntimeError, 'edited'):
                ensure_document(api, manifest, 'large-revision', 'kb', '原始文件.txt', content, {'kb': {}}, file_mode=True)

    def test_document_mirror_disables_model_steps_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary, patch('workbench.native_sync.MANIFEST',Path(temporary)/'mirror.json'):
            api=FixtureAPI(); manifest=dict(documents={},pages={}); known={'kb':{}}
            saved=ensure_document(api,manifest,'revision-key','kb','title','原始文字',known)
            payload=api.calls[0][2]['json']
            self.assertFalse(payload['process_config']['wiki_enabled'])
            self.assertFalse(payload['process_config']['summary_enabled'])
            self.assertFalse(payload['process_config']['enable_multimodel'])
            self.assertFalse(payload['process_config']['question_generation_config']['enabled'])
            self.assertEqual(ensure_document(api,manifest,'revision-key','kb','title','原始文字',known),saved)
            self.assertEqual([method for method,_,_ in api.calls],['POST','GET'])
            api.document['metadata']['content']='用户自己修改'
            with self.assertRaisesRegex(RuntimeError,'edited'):
                ensure_document(api,manifest,'revision-key','kb','title','原始文字',known)

    def test_source_mirror_preserves_scope_revision_and_code_fence(self):
        with tempfile.TemporaryDirectory() as temporary:
            memory=Memory(Path(temporary)/'memory.sqlite3')
            raw='原文\n```php\n用户原始代码\n```'
            memory.observe([dict(id='fixture',content=raw,meta=dict(title='聊天原文',scope='discussion',boundary='讨论待确认',path='',source_sha256=digest(raw)))])
            source=memory.sources()[0]
            content=source_document(memory,source)
            self.assertIn(source['revision'],content)
            self.assertIn('讨论',content)
            self.assertIn('````text\n'+raw+'\n````',content)
            self.assertIn('不表示已经精读',content)

    def test_manually_edited_wiki_is_preserved(self):
        api=FixtureAPI(); manifest=dict(documents={},pages={'rebuild/fixture':{'sha256':digest('last generated')}})
        with self.assertRaisesRegex(RuntimeError,'manually edited'):
            ensure_page(api,manifest,'kb','rebuild/fixture','title','new generated',[],{'rebuild/fixture':dict(content='human edit',version=2)})
        self.assertEqual(api.calls,[])

    def test_wiki_reference_update_is_read_back_and_idempotent(self):
        class WikiAPI:
            def __init__(self, drop=False):
                self.drop, self.puts = drop, 0
                self.page = dict(content='same body', version=2, source_refs=['old|old'], chunk_refs=[])

            def call(self, method, path, **kwargs):
                if method == 'PUT':
                    self.puts += 1
                    if not self.drop:
                        self.page.update(kwargs['json'])
                return dict(self.page)

        with tempfile.TemporaryDirectory() as temporary, patch('workbench.native_sync.MANIFEST', Path(temporary) / 'mirror.json'):
            manifest = dict(documents={}, pages={'rebuild/fixture': dict(sha256=digest('same body'), source_refs=['old|old'])})
            api = WikiAPI()
            ensure_page(api, manifest, 'kb', 'rebuild/fixture', 'title', 'same body', ['new|new'], {'rebuild/fixture': dict(api.page)})
            self.assertEqual(manifest['pages']['rebuild/fixture']['source_refs'], ['new|new'])
            self.assertEqual(api.page['chunk_refs'], [])
            ensure_page(api, manifest, 'kb', 'rebuild/fixture', 'title', 'same body', ['new|new'], {'rebuild/fixture': dict(api.page)})
            self.assertEqual(api.puts, 1)
            api.page['source_refs'] = ['human|human']
            with self.assertRaisesRegex(RuntimeError, 'references were manually edited'):
                ensure_page(api, manifest, 'kb', 'rebuild/fixture', 'title', 'same body', ['new|new'], {'rebuild/fixture': dict(api.page)})
            self.assertEqual(api.puts, 1)
            broken = WikiAPI(drop=True)
            original = dict(documents={}, pages={'rebuild/fixture': dict(sha256=digest('same body'), source_refs=['old|old'])})
            with self.assertRaisesRegex(RuntimeError, 'did not preserve current source references'):
                ensure_page(broken, original, 'kb', 'rebuild/fixture', 'title', 'same body', ['new|new'], {'rebuild/fixture': dict(broken.page)})
