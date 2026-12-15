"""Historical topic evidence must survive later source revisions and removal."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from workbench.topics import read_topic
from workbench.learning import Memory as RealMemory
from workbench.topic_provenance import freeze_topic_provenance


class TopicProvenanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.workspace = Path(self.temp.name)
        self.root = self.workspace / 'knowledge'
        (self.root / 'knowledge-base/topics').mkdir(parents=True)
        (self.root / 'state').mkdir()
        self.content = '# Review\n\n[Source](../../../code/policy.php#L2)\n'
        (self.root / 'knowledge-base/topics/review.md').write_text(self.content, encoding='utf-8')
        self.ref = dict(source_id='registered',path='code/policy.php',revision='old')
        self.save_pin()
        class Memory:
            present = True
            def sources(self):
                return [dict(id='registered',path='code/policy.php',revision='new',present=self.present,title='Policy',scope='implementation')]
            def snapshot(self, source, revision):
                if source != 'registered' or revision not in ('old','new'):
                    raise ValueError('Unknown source revision')
                return dict(content='first\n'+('old evidence' if revision=='old' else 'replacement text'),meta=dict(scope='prototype' if revision=='old' else 'implementation'))
        self.memory = Memory()

    def save_pin(self):
        manifest = dict(topics=dict(review=dict(content_sha256=hashlib.sha256(self.content.encode('utf-8')).hexdigest(),
            references={'../../../code/policy.php#L2':self.ref})))
        (self.root/'state/topic-provenance.json').write_text(json.dumps(manifest),encoding='utf-8')

    def test_new_scan_does_not_retarget_historical_evidence(self):
        ref = read_topic(self.memory,'review',self.root)['references'][0]
        self.assertEqual(ref['revision'],'old')
        self.assertEqual(ref['scope'],'prototype')
        self.assertFalse(ref['matches_current_scan'])
        self.assertEqual(ref['offset'],len('first\n'))

    def test_removed_source_still_reads_registered_snapshot(self):
        self.memory.present=False
        ref=read_topic(self.memory,'review',self.root)['references'][0]
        self.assertEqual(ref['revision'],'old')
        self.assertFalse(ref['matches_current_scan'])

    def test_unknown_revision_is_not_replaced_by_latest(self):
        self.ref['revision']='missing';self.save_pin()
        self.assertEqual(read_topic(self.memory,'review',self.root)['references'],[])

    def test_pin_cannot_redirect_to_another_source(self):
        self.ref['source_id']='unregistered';self.save_pin()
        self.assertEqual(read_topic(self.memory,'review',self.root)['references'],[])

    def test_edited_topic_does_not_reuse_obsolete_pin(self):
        (self.root/'knowledge-base/topics/review.md').write_text(self.content+'\nChanged',encoding='utf-8')
        result=read_topic(self.memory,'review',self.root)
        self.assertEqual(result['provenance_status'],'topic_changed')
        self.assertEqual(result['references'][0]['revision'],'old')

    def test_corrupt_manifest_does_not_fall_back_to_current(self):
        (self.root/'state/topic-provenance.json').write_text('{broken',encoding='utf-8')
        result=read_topic(self.memory,'review',self.root)
        self.assertEqual(result['provenance_status'],'unavailable')
        self.assertEqual(result['references'],[])

    def test_publish_freezes_explicit_revision_and_keeps_it_after_scan(self):
        memory=RealMemory(self.root/'memory.sqlite3')
        meta=dict(path='code/policy.php',scope='prototype',title='Policy',source_sha256='old')
        memory.observe([dict(id='registered',content='first\nold evidence',meta=meta)])
        old=memory.sources()[0]['revision']
        memory.observe([dict(id='registered',content='first\nnew evidence',meta=dict(meta,source_sha256='new',scope='implementation'))])
        (self.root/'state/topic-provenance.json').unlink()
        page=self.root/'knowledge-base/topics/review.md'
        page.write_text(self.content.rstrip()+' · `prototype` · `'+old[:16]+'`\n',encoding='utf-8')
        freeze_topic_provenance(memory,self.root)
        self.assertEqual(read_topic(memory,'review',self.root)['references'][0]['revision'],old)
        memory.observe([dict(id='registered',content='first\nthird version',meta=dict(meta,source_sha256='third'))])
        freeze_topic_provenance(memory,self.root)
        self.assertEqual(read_topic(memory,'review',self.root)['references'][0]['revision'],old)

    def test_image_hash_in_later_table_cell_does_not_select_revision(self):
        memory=RealMemory(self.root/'memory.sqlite3')
        memory.observe([dict(id='registered',content='first\nevidence',meta=dict(path='code/policy.php',scope='requirements',title='Source',source_sha256='fixture'))])
        (self.root/'state/topic-provenance.json').unlink()
        (self.root/'knowledge-base/topics/review.md').write_text('| [Source](../../../code/policy.php) | Image | `'+('a'*64)+'` |\n',encoding='utf-8')
        self.assertEqual(freeze_topic_provenance(memory,self.root)['references'],1)


if __name__=='__main__':
    unittest.main()
