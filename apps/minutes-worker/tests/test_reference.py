import json
import unittest
from minutes_worker import reference
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store
from test_online import event, page, KEY, Script, extraction


class ReferenceTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(':memory:')
        self.addCleanup(self.store.db.close)

    def seed(self, rows):
        for start in range(0, len(rows), 20):
            part = rows[start:start+20]
            self.store.ingest(page(part, after=rows[start-1]['seq'] if start else 0))

    def ev(self, seq, lane='a', readers=('alice',), text='预算为5元'):
        return dict(event(seq,lane,text),reference_readers=list(readers))

    def test_broad_context_requires_all_focus_readers(self):
        rows=[self.ev(1,'public',('alice','bob')),self.ev(2,'private',('bob',)),
              self.ev(3,'sibling',('alice','carol')),self.ev(4,'a',('alice','bob'))]
        self.seed(rows)
        refs=reference.select(self.store,KEY,[rows[-1]],reference.CANDIDATE)
        self.assertEqual([r['seq'] for r in refs],[1])

    def test_ten_recent_plus_five_same_lane_after_noise(self):
        rows=[self.ev(i) for i in range(1,7)]
        rows += [self.ev(i,'public',('alice','bob')) for i in range(7,19)]
        focus=self.ev(19)
        self.seed(rows+[focus])
        refs=reference.select(self.store,KEY,[focus],reference.CANDIDATE)
        self.assertEqual([r['seq'] for r in refs],list(range(2,7))+list(range(9,19)))
        self.assertEqual(len({r['event_id'] for r in refs}),15)
        self.assertTrue(all(r['seq']<19 for r in refs))

    def test_legacy_missing_readers_fails_closed_to_same_lane(self):
        rows=[event(1,'public'),event(2,'a'),event(3,'a')]
        self.seed(rows)
        self.assertEqual([r['seq'] for r in reference.select(self.store,KEY,[rows[-1]],reference.CANDIDATE)],[2])

    def test_same_lane_does_not_bypass_known_reader_restrictions(self):
        rows=[self.ev(1),self.ev(2,readers=('alice','bob'))]
        self.seed(rows)
        self.assertEqual(reference.select(self.store,KEY,[rows[-1]],reference.CANDIDATE),[])

    def test_budget_and_search_exhaustion_do_not_silently_drop_history(self):
        rows=[self.ev(1,text='x'*20000),self.ev(2,text='x'*20000),self.ev(3)]
        self.seed(rows)
        with self.assertRaisesRegex(ValueError,'32 KiB'):
            reference.select(self.store,KEY,[rows[-1]],reference.CANDIDATE)
        self.store.db.execute('DELETE FROM sources')
        rows=[self.ev(i,'private',('bob',)) for i in range(1,202)]+[self.ev(202)]
        self.seed(rows)
        with self.assertRaisesRegex(ValueError,'horizon'):
            reference.select(self.store,KEY,[rows[-1]],reference.CANDIDATE)

    def test_policy_is_bound_not_relabelled_on_runtime_switch(self):
        self.seed([event(1)])
        self.assertEqual(reference.bind(self.store,KEY,reference.LEGACY),reference.LEGACY)
        self.assertEqual(reference.bind(self.store,KEY,reference.CANDIDATE),reference.LEGACY)

    def test_reader_metadata_is_validated_and_immutable(self):
        for bad in (['a','a'],[''],[3],'alice'):
            with self.assertRaises(ValueError):
                self.store.ingest(page([dict(event(1),reference_readers=bad)]))
        self.seed([self.ev(1)])
        with self.assertRaises(ValueError):self.store.ingest(page([self.ev(1,readers=('bob',))]))

    def test_candidate_real_runtime_keeps_borrowed_source_ids(self):
        self.seed([self.ev(1,'public',('alice','bob'))])
        reference.bind(self.store,KEY,reference.CANDIDATE)
        self.store.db.execute('UPDATE views SET extracted=1 WHERE view_key=?',(KEY,))
        self.store.db.commit()
        self.store.ingest(page([self.ev(2)],after=1))
        raw=json.loads(extraction('m2'));raw['evidences'][0]['source_event_ids']=['m2','m1']
        model=Script([json.dumps(raw)])
        Runtime(self.store,model,extraction_policy=reference.CANDIDATE).step(KEY)
        out=self.store.evidence(KEY)[0]
        self.assertEqual(out['source_event_ids'],['m2','m1'])
        self.assertEqual(out['context_event_ids'],['m1'])
        self.assertEqual(out['source_seq'],2)
        self.assertIn('HISTORY: supporting context',model.calls[0][1].content)
        self.assertEqual(model.calls[0][0].content,reference.SYSTEM)

    def test_exact_horizon_with_no_older_history_is_not_exhaustion(self):
        rows=[self.ev(i,'private',('bob',)) for i in range(1,201)]+[self.ev(201)]
        self.seed(rows)
        self.assertEqual(reference.select(self.store,KEY,[rows[-1]],reference.CANDIDATE),[])

    def test_pre_upgrade_database_preserves_legacy_extraction_binding(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            path=str(Path(folder)/'old.sqlite')
            old=Store(path)
            old.ingest(page([event(1)]))
            old.db.execute('UPDATE views SET extracted=1')
            old.db.execute('ALTER TABLE views DROP COLUMN extraction_policy')
            old.db.commit();old.db.close()
            upgraded=Store(path)
            self.addCleanup(upgraded.db.close)
            self.assertEqual(reference.bind(upgraded,KEY,reference.CANDIDATE),reference.LEGACY)

    def test_legacy_metadata_fallback_survives_long_cross_lane_noise(self):
        rows=[event(1,'a')]+[event(i,'b') for i in range(2,204)]+[event(204,'a')]
        self.seed(rows)
        self.assertEqual([e['seq'] for e in reference.select(self.store,KEY,[rows[-1]],reference.CANDIDATE)],[1])

    def test_candidate_prompt_hash_is_pinned_in_manifest(self):
        import hashlib
        from pathlib import Path
        value=json.loads(Path(__file__).parents[1].joinpath('algorithm.json').read_text())
        self.assertEqual(value['extraction_candidates'][reference.CANDIDATE]['system_sha256'],
                         hashlib.sha256(reference.SYSTEM.encode()).hexdigest())

    def test_legacy_keeps_original_lane_only_grouping(self):
        rows=[self.ev(1,readers=('alice',)),self.ev(2,readers=('bob',))]
        self.seed(rows)
        model=Script([extraction('m1')])
        Runtime(self.store,model,extraction_policy=reference.LEGACY).step(KEY)
        self.assertEqual(len(model.calls),1)
        self.assertIn('m2',model.calls[0][1].content)

    def test_candidate_separates_different_trusted_readers_in_same_lane(self):
        rows=[self.ev(1,readers=('alice',)),self.ev(2,readers=('bob',))]
        self.seed(rows)
        model=Script([extraction('m1'),extraction('m2')])
        Runtime(self.store,model,extraction_policy=reference.CANDIDATE).step(KEY)
        self.assertEqual(len(model.calls),2)
        self.assertNotIn('m1',model.calls[1][1].content)

    def test_contiguous_focus_can_reference_earlier_cross_lane_in_same_batch(self):
        rows=[self.ev(1,'a',('alice',)),self.ev(2,'public',('alice','bob')),
              self.ev(3,'a',('alice',))]
        self.seed(rows)
        model=Script([extraction('m1'),extraction('m2'),extraction('m3')])
        Runtime(self.store,model,extraction_policy=reference.CONTIGUOUS).step(KEY)
        self.assertEqual(len(model.calls),3)
        last=model.calls[2][1].content
        history,new=last.split('=== NEW:')
        self.assertIn('m1',history)
        self.assertIn('m2',history)
        self.assertIn('m3',new)
        self.assertNotIn('m3',history)
        self.assertEqual([e['source_seq'] for e in self.store.evidence(KEY)],[1,2,3])

    def test_contiguous_does_not_expose_an_earlier_private_source(self):
        rows=[self.ev(1,'private',('bob',)),self.ev(2,'a',('alice',))]
        self.seed(rows)
        model=Script([extraction('m1'),extraction('m2')])
        Runtime(self.store,model,extraction_policy=reference.CONTIGUOUS).step(KEY)
        self.assertNotIn('m1',model.calls[1][1].content)

    def test_contiguous_keeps_adjacent_same_lane_in_one_call(self):
        self.seed([self.ev(1),self.ev(2)])
        model=Script([extraction('m1')])
        Runtime(self.store,model,extraction_policy=reference.CONTIGUOUS).step(KEY)
        self.assertEqual(len(model.calls),1)
        self.assertIn('m2',model.calls[0][1].content)
