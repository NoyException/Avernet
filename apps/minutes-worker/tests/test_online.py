import json
import hashlib
from pathlib import Path
import tempfile
import unittest
from minutes_worker.store import Store
from minutes_worker.runtime import Runtime,parse_evidence
from minutes_worker.markdown_units import structural_plan

KEY = 'a'*64

def event(seq,lane='public',text='预算为5元'):
    return dict(event_id='m'+str(seq),seq=seq,speaker='human_1',text=text,lane=lane,occurred_at=1792454400000)

def page(events,after=0,through=None,completed=False):
    end = through if through is not None else events[-1]['seq'] if events else after
    return dict(view_key=KEY,session_id='session',after_seq=after,scanned_through_seq=end,
                head_seq=end,completed=completed,events=events)

class Script:
    def __init__(self,replies):
        self.replies=list(replies)
        self.calls=[]
    def complete(self,messages):
        self.calls.append(messages)
        result=self.replies.pop(0)
        if isinstance(result,Exception):raise result
        return result

def extraction(message='m1',statement='小林提出预算为5元。'):
    return json.dumps(dict(evidences=[dict(statement=statement,statement_type='proposal',detail=None,source_event_ids=[message])]))

def writing(text, *ordinals):
    ids = ['ev_'+hashlib.sha256(f'{KEY}:{i}'.encode()).hexdigest()[:20] for i in (ordinals or (1,))]
    from minutes_worker.markdown_units import markdown_units
    units = markdown_units(text)
    starts = [0] + [u['start'] for u in units[1:]] + [len(text)]
    return json.dumps(dict(tail_blocks=[dict(markdown=text[a:b],evidence_ids=ids)
                                       for a,b in zip(starts,starts[1:])]),ensure_ascii=False)

class OnlineTests(unittest.TestCase):
    def make(self,replies):
        store=Store(':memory:')
        model=Script(replies)
        return store,Runtime(store,model,sleep=lambda _:None),model

    def drain(self,runtime):
        for _ in range(40):
            if not runtime.step(KEY):return
        self.fail('runtime did not drain')

    def test_midmeeting_read_and_zero_call_flush(self):
        store,runtime,model=self.make([extraction(),writing('## 预算\n\n预算为5元。')])
        store.ingest(page([event(1)]))
        self.assertTrue(runtime.step(KEY))
        self.assertEqual(store.response(KEY)['extracted_through_seq'],1)
        self.assertEqual(store.response(KEY)['rendered_through_seq'],0)
        self.drain(runtime)
        before=store.response(KEY)
        self.assertIn('5元',before['editable_markdown'])
        self.assertEqual(before['evidence_count'],1)
        store.ingest(page([],after=1,completed=True))
        self.drain(runtime)
        final=store.response(KEY)
        self.assertEqual(final['editable_markdown'],'')
        self.assertIn('5元',final['fixed_markdown'])
        self.assertEqual(len(model.calls),2)
        self.drain(runtime)
        self.assertEqual(store.response(KEY)['revision'],final['revision'])

    def test_parse_retry_and_no_checkpoint_on_exhaustion(self):
        store,runtime,model=self.make(['bad','bad','bad'])
        store.ingest(page([event(1)]))
        self.assertFalse(runtime.step(KEY))
        self.assertEqual(len(model.calls),3)
        self.assertEqual(store.response(KEY)['extracted_through_seq'],0)
        self.assertEqual(store.response(KEY)['status'],'retry_wait')
        store.ingest(page([event(1)]))
        runtime.step(KEY)
        self.assertEqual(len(model.calls),3,'periodic ingestion must not reset exhausted failures')

    def test_transport_retry_then_success(self):
        store,runtime,model=self.make([TimeoutError(),'not json',extraction(),writing('- 预算：5元。')])
        store.ingest(page([event(1)]))
        self.drain(runtime)
        self.assertEqual(store.response(KEY)['evidence_count'],1)
        self.assertEqual(len(model.calls),4)

    def test_legitimate_empty_and_hidden_positions_advance(self):
        store,runtime,model=self.make(['{"evidences":[]}'])
        store.ingest(page([event(3,text='好的')],through=9))
        self.drain(runtime)
        out=store.response(KEY)
        self.assertEqual((out['extracted_through_seq'],out['rendered_through_seq']),(9,9))
        self.assertEqual(len(model.calls),1)

    def test_lanes_never_share_reference_context_and_writer_is_chronological(self):
        store,runtime,model=self.make([extraction('m1'),extraction('m2'),extraction('m3'),writing('- 已按时间记录。',1,2),writing('- 已按时间记录。',1,2,3)])
        store.ingest(page([event(1,text='寒暄'),event(2,'private'),event(3)]))
        self.drain(runtime)
        self.assertNotIn('m2',model.calls[0][1].content)
        self.assertNotIn('m1',model.calls[1][1].content)
        data=json.loads(model.calls[3][1].content)
        self.assertEqual([e['source_seq'] for e in data['NEW_UPDATES']],[1,2])

    def test_invalid_source_ids_not_consumed_as_empty(self):
        with self.assertRaises(ValueError):parse_evidence(extraction('invented'),[event(1)],[])
        with self.assertRaises(ValueError):parse_evidence(extraction('m0'),[event(2)],[event(1)])

    def test_replay_is_idempotent_and_mutation_or_gaps_fail(self):
        store=Store(':memory:')
        p=page([event(1)])
        store.ingest(p);store.ingest(p)
        with self.assertRaises(ValueError):store.ingest(page([event(1,text='变更')]))
        with self.assertRaises(ValueError):store.ingest(page([event(3)],after=2))
        self.assertEqual(store.row(KEY)['observed'],1)
        self.assertEqual(store.db.execute('SELECT COUNT(*) FROM sources').fetchone()[0],1)

    def test_persistence_restart_resumes_pending_writer_without_reextracting(self):
        with tempfile.TemporaryDirectory() as folder:
            path=str(Path(folder)/'state.sqlite')
            store=Store(path);store.ingest(page([event(1)]))
            first=Script([extraction()]);Runtime(store,first).step(KEY)
            store.db.close()
            store=Store(path);second=Script([writing('预算5元。')])
            self.drain(Runtime(store,second))
            self.assertEqual(len(second.calls),1)
            self.assertEqual(store.response(KEY)['rendered_through_seq'],1)

    def test_structural_freeze_preserves_display_and_table(self):
        text='## 背景\n\n第一项。\n\n## 表格\n\n| 项目 | 值 |\n|---|---|\n'+''.join('| A | 5 |\n' for _ in range(14))
        plan=structural_plan(text,lines=12)
        self.assertGreater(plan['prefix_end'],0)
        tail=text[plan['suffix_start']:]
        self.assertTrue(tail.startswith('## 表格'))
        self.assertEqual(len(tail.splitlines()),18)

    def test_writer_failure_keeps_evidence_and_visible_previous_text(self):
        store,runtime,model=self.make([extraction(),'bad','bad','bad'])
        store.ingest(page([event(1)]));self.drain(runtime)
        out=store.response(KEY)
        self.assertEqual(out['evidence_count'],1)
        self.assertEqual(out['rendered_through_seq'],0)
        self.assertEqual(out['status'],'retry_wait')

if __name__=='__main__':unittest.main()
