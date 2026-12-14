import json
import unittest
from unittest.mock import patch
from minutes_worker import brief, reference
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store
from test_online import event, page, KEY, Script, extraction, writing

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
        refs=reference.select(self.store,KEY,[rows[-1]])
        self.assertEqual([r['seq'] for r in refs],[1])

    def test_ten_recent_plus_five_same_lane_after_noise(self):
        rows=[self.ev(i) for i in range(1,7)]
        rows += [self.ev(i,'public',('alice','bob')) for i in range(7,19)]
        focus=self.ev(19)
        self.seed(rows+[focus])
        refs=reference.select(self.store,KEY,[focus])
        self.assertEqual([r['seq'] for r in refs],list(range(2,7))+list(range(9,19)))
        self.assertEqual(len({r['event_id'] for r in refs}),15)
        self.assertTrue(all(r['seq']<19 for r in refs))

    def test_missing_readers_uses_same_lane(self):
        rows=[event(1,'public'),event(2,'a'),event(3,'a')]
        self.seed(rows)
        self.assertEqual([r['seq'] for r in reference.select(self.store,KEY,[rows[-1]])],[2])

    def test_same_lane_does_not_bypass_known_reader_restrictions(self):
        rows=[self.ev(1),self.ev(2,readers=('alice','bob'))]
        self.seed(rows)
        self.assertEqual(reference.select(self.store,KEY,[rows[-1]]),[])

    def test_invisible_history_does_not_exhaust_candidate_budget(self):
        rows=[self.ev(i,'private',('bob',)) for i in range(1,402)]+[self.ev(402)]
        self.seed(rows)
        self.assertEqual(reference.select(self.store,KEY,[rows[-1]]),[])

    def test_recent_eligible_references_survive_long_private_noise(self):
        rows=[self.ev(i,'public',('alice','bob')) for i in range(1,13)]
        rows += [self.ev(i,'private',('bob',)) for i in range(13,414)]+[self.ev(414)]
        self.seed(rows)
        refs=reference.select(self.store,KEY,[rows[-1]])
        self.assertEqual([e['seq'] for e in refs],list(range(3,13)))
        request,provided=reference.prepare(KEY,[rows[-1]],refs)
        self.assertEqual(provided,refs)
        self.assertNotIn('m13|',request[1].content)
        self.assertIn('m3|',request[1].content)

    def test_same_lane_qualification_precedes_supplement_limit(self):
        rows=[self.ev(i) for i in range(1,7)]
        rows += [self.ev(i,readers=('bob',)) for i in range(7,408)]
        rows += [self.ev(i,'public',('alice','bob')) for i in range(408,420)]+[self.ev(420)]
        self.seed(rows)
        with patch.object(reference.json,'loads',wraps=json.loads) as decode:
            refs=reference.select(self.store,KEY,[rows[-1]])
        self.assertLessEqual(decode.call_count,15)
        self.assertEqual([e['seq'] for e in refs],list(range(2,7))+list(range(410,420)))

    def test_known_readers_never_borrow_missing_metadata_or_future_or_other_view(self):
        rows=[self.ev(1,'public',('alice','bob')),event(2,'a'),
              self.ev(3,'a',('alice','bob')),self.ev(4,'public',('alice','bob'))]
        self.seed(rows)
        other=page([self.ev(2,'public',('alice','bob'))]);other['view_key']='b'*64
        self.store.ingest(other)
        self.assertEqual([e['seq'] for e in reference.select(self.store,KEY,[rows[2]])],[1])

    def test_reader_ids_are_values_not_sql_or_json_paths(self):
        reader='reader\"\'[] ? OR 1=1 --'
        rows=[self.ev(1,'public',(reader,'bob')),self.ev(2,'private',('bob',)),
              self.ev(3,readers=(reader,))]
        self.seed(rows)
        self.assertEqual([e['seq'] for e in reference.select(self.store,KEY,[rows[-1]])],[1])

    def test_long_ineligible_history_does_not_pause_human_or_bot_extraction(self):
        rows=[self.ev(i,'private',('bob',)) for i in range(1,402)]+[self.ev(402)]
        for bot in (False,True):
            with self.subTest(bot=bot):
                store=Store(':memory:');self.addCleanup(store.db.close)
                if bot:
                    brief.prepare(store,dict(view_key=KEY,bot_id='alice',cutoff_seq=402))
                for start in range(0,len(rows),20):
                    batch=page(rows[start:start+20],after=start,completed=start+20>=len(rows))
                    batch['head_seq']=402
                    store.ingest(batch)
                with store.db:
                    store.db.execute('UPDATE views SET extracted=401,rendered=401 WHERE view_key=?',(KEY,))
                model=Script([extraction('m402')])
                runtime=Runtime(store,model)
                self.assertTrue(runtime.step(KEY))
                self.assertEqual(store.row(KEY)['extracted'],402)
                self.assertNotEqual(store.row(KEY)['status'],'retry_wait')
                self.assertEqual(len(model.calls),1)
                self.assertNotIn('=== HISTORY:',model.calls[0][1].content)
                self.assertEqual(store.evidence(KEY)[0]['context_event_ids'],[])
                model.replies.append(json.dumps(dict(matters=[dict(subject='预算',remaining=[],
                    summary=dict(text='小林提出预算为5元。',refs=['S1']))])) if bot else writing('预算为5元。'))
                for _ in range(5):
                    if not runtime.step(KEY):
                        break
                result=brief.read(store,KEY) if bot else store.response(KEY)
                self.assertEqual(result['status'],'ready' if bot else 'complete')
                self.assertEqual(len(model.calls),2)

    def test_reader_metadata_is_validated_and_immutable(self):
        for bad in (['a','a'],[''],[3],'alice'):
            with self.assertRaises(ValueError):
                self.store.ingest(page([dict(event(1),reference_readers=bad)]))
        self.seed([self.ev(1)])
        with self.assertRaises(ValueError):self.store.ingest(page([self.ev(1,readers=('bob',))]))

    def test_runtime_keeps_borrowed_source_ids(self):
        self.seed([self.ev(1,'public',('alice','bob'))])
        self.store.db.execute('UPDATE views SET extracted=1 WHERE view_key=?',(KEY,))
        self.store.db.commit()
        self.store.ingest(page([self.ev(2)],after=1))
        raw=json.loads(extraction('m2'));raw['evidences'][0]['source_event_ids']=['m2','m1']
        model=Script([json.dumps(raw)])
        Runtime(self.store,model).step(KEY)
        out=self.store.evidence(KEY)[0]
        self.assertEqual(out['source_event_ids'],['m2','m1'])
        self.assertEqual(out['context_event_ids'],['m1'])
        self.assertEqual(out['source_seq'],2)
        self.assertIn('HISTORY: supporting context',model.calls[0][1].content)
        self.assertEqual(model.calls[0][0].content,reference.SYSTEM)

    def test_two_hundred_ineligible_messages_also_provide_no_reference(self):
        rows=[self.ev(i,'private',('bob',)) for i in range(1,201)]+[self.ev(201)]
        self.seed(rows)
        self.assertEqual(reference.select(self.store,KEY,[rows[-1]]),[])

    def test_missing_readers_survives_long_cross_lane_noise(self):
        rows=[event(1,'a')]+[event(i,'b') for i in range(2,204)]+[event(204,'a')]
        self.seed(rows)
        self.assertEqual([e['seq'] for e in reference.select(self.store,KEY,[rows[-1]])],[1])

    def test_eligibility_policy_is_pinned_in_manifest(self):
        from pathlib import Path
        value=json.loads(Path(__file__).parents[1].joinpath('algorithm.json').read_text())
        self.assertEqual(value['extraction']['reference_eligibility'],'trusted-readers-before-candidate-limits')

    def test_prompt_hash_is_pinned_in_manifest(self):
        import hashlib
        from pathlib import Path
        value=json.loads(Path(__file__).parents[1].joinpath('algorithm.json').read_text())
        self.assertEqual(value['extraction']['system_sha256'],
                         hashlib.sha256(reference.SYSTEM.encode()).hexdigest())

    def test_contiguous_focus_can_reference_earlier_cross_lane_in_same_batch(self):
        rows=[self.ev(1,'a',('alice',)),self.ev(2,'public',('alice','bob')),
              self.ev(3,'a',('alice',))]
        self.seed(rows)
        model=Script([extraction('m1'),extraction('m2'),extraction('m3')])
        Runtime(self.store,model).step(KEY)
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
        Runtime(self.store,model).step(KEY)
        self.assertNotIn('m1',model.calls[1][1].content)

    def test_contiguous_keeps_adjacent_same_lane_in_one_call(self):
        self.seed([self.ev(1),self.ev(2)])
        model=Script([extraction('m1')])
        Runtime(self.store,model).step(KEY)
        self.assertEqual(len(model.calls),1)
        self.assertIn('m2',model.calls[0][1].content)
