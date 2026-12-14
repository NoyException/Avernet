"""Length-pressure fixtures are synthetic and independent of BCS case content."""
import json
import unittest
from unittest.mock import patch
from minutes_worker import brief, reference, reference_budget as budget
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store
from test_online import writing, event, page, KEY, Script, extraction
from test_brief import answer


def trace(messages):
    body=messages[1].content
    return json.loads(body.split('=== REFERENCE WINDOW: program selection metadata ===\n')[1].split('\n\n=== NEW:')[0])


class ReferenceBudgetTests(unittest.TestCase):
    def setUp(self):
        self.store=Store(':memory:')
        self.addCleanup(self.store.db.close)

    def seed(self, rows):
        for start in range(0,len(rows),20):
            self.store.ingest(page(rows[start:start+20],after=rows[start-1]['seq'] if start else 0))

    def test_small_window_is_byte_identical_without_metadata_or_source_mutation(self):
        refs=[event(1,text='完整参考')];focus=[event(2,text='新决定')]
        before=json.dumps(refs,ensure_ascii=False)
        messages,provided=reference.prepare(KEY,focus,refs)
        self.assertEqual(messages,reference.messages(KEY,focus,refs))
        self.assertEqual(provided,refs)
        self.assertEqual(json.dumps(refs,ensure_ascii=False),before)
        self.assertNotIn('REFERENCE WINDOW:',messages[1].content)

    def test_heads_and_tails_share_budget_keep_all_references_and_focus_verbatim(self):
        refs=[event(i,text=f'目标{i}\n'+('中间材料\n'*1500)+f'\n结论{i}') for i in range(1,11)]
        focus=[event(11,text='本批正文不截断。'*100)]
        messages,provided=reference.prepare(KEY,focus,refs)
        self.assertEqual([e['seq'] for e in provided],list(range(1,11)))
        self.assertLessEqual(sum(len(e['text'].encode()) for e in provided),budget.REFERENCE_BYTES)
        self.assertLessEqual(budget.message_bytes(messages),budget.MESSAGE_BYTES)
        self.assertIn(focus[0]['text'],messages[1].content.split('=== NEW:')[1])
        audit=trace(messages)
        self.assertEqual(audit['omitted_event_ids'],[])
        self.assertTrue(audit['same_lane_target_met'])
        for original,selected,record in zip(refs,provided,audit['references'],strict=True):
            self.assertTrue(record['excerpt'])
            self.assertTrue(selected['text'].startswith('目标'))
            self.assertTrue(selected['text'].endswith('结论'+str(original['seq'])))
            self.assertIn(budget.OMISSION,selected['text'])
            ranges=record['ranges']
            self.assertEqual(selected['text'],original['text'][slice(*ranges[0])]+budget.OMISSION+original['text'][slice(*ranges[1])])
            self.assertEqual(record['original_bytes'],len(original['text'].encode()))
            self.assertLess(ranges[0][1],ranges[1][0])

    def test_one_long_reference_is_excerpted_not_dropped_beside_short_records(self):
        refs=[event(1,text='开头目标\n'+'中段'*10000+'\n结尾结论'),event(2,text='短记录')]
        messages,provided=reference.prepare(KEY,[event(3)],refs)
        self.assertEqual(len(provided),2)
        self.assertIn(budget.OMISSION,provided[0]['text'])
        self.assertEqual(provided[1],refs[1])
        self.assertFalse(trace(messages)['references'][1]['excerpt'])

    def test_utf8_and_line_boundaries_and_literal_ellipsis_are_unambiguous(self):
        e=event(1,text='头🙂\n'+'数据😀α\n'*1000+'尾…\n结论🙂')
        selected,record=budget.excerpt(e,1024)
        self.assertNotIn('\ufffd',selected['text'])
        self.assertLessEqual(len(selected['text'].encode()),1024)
        self.assertTrue(selected['text'].endswith('结论🙂'))
        self.assertEqual(len(record['ranges']),2)
        whole,record=budget.excerpt(e,len(e['text'].encode()))
        self.assertEqual(whole,e)
        self.assertFalse(record['excerpt'])

    def test_drop_only_after_excerpts_prioritizes_same_lane_then_recent(self):
        refs=[event(1,'a','长'*1000),event(2,'a','长'*1000),event(3,'public','长'*1000)]
        selected,audit=budget.pack(refs,'a',2048)
        self.assertEqual([e['seq'] for e in selected],[1,2])
        self.assertEqual(audit['omitted_event_ids'],['m3'])
        selected,audit=budget.pack(refs,'a',1024)
        self.assertEqual([e['seq'] for e in selected],[2])
        self.assertFalse(audit['same_lane_target_met'])
        selected,audit=budget.pack(refs,'a',0)
        self.assertEqual(selected,[])
        self.assertEqual(set(audit['omitted_event_ids']),{'m1','m2','m3'})

    def test_serialized_escape_overhead_is_included_and_can_fall_back_to_no_reference(self):
        focus=[event(2,text='\x00'*1000)]
        refs=[event(1,text='旧'*1000)]
        base=budget.message_bytes(reference.messages(KEY,focus,[]))
        with patch.object(budget,'MESSAGE_BYTES',base+600):
            messages,provided=reference.prepare(KEY,focus,refs)
        self.assertEqual(provided,[])
        self.assertLessEqual(budget.message_bytes(messages),base+600)
        self.assertEqual(trace(messages)['omitted_event_ids'],['m1'])
        self.assertIn(focus[0]['text'],messages[1].content)

    def test_focus_batch_reduces_whole_records_for_json_overhead_not_text(self):
        rows=[event(1,text='\x00'*10000),event(2,text='\x00'*10000)]
        selected=reference.focus_batch(KEY,rows)
        self.assertEqual(selected,[rows[0]])
        self.assertLessEqual(budget.message_bytes(reference.messages(KEY,selected,[])),budget.MESSAGE_BYTES)
        with self.assertRaisesRegex(ValueError,'Single Focus'):
            reference.focus_batch(KEY,[event(1,text='\x00'*20000)])

    def test_runtime_advances_after_large_history_and_keeps_exact_context_ids(self):
        refs=[event(i,text='头\n'+'材料'*5000+'\n尾结论') for i in range(1,6)]
        self.seed(refs)
        self.store.db.execute('UPDATE views SET extracted=5,rendered=5 WHERE view_key=?',(KEY,))
        self.store.db.commit()
        self.store.ingest(page([event(6,text='按前述要求执行')],after=5))
        raw=json.loads(extraction('m6'));raw['evidences'][0]['source_event_ids']=['m6','m5']
        model=Script([json.dumps(raw),writing('- 新决定。')])
        runtime=Runtime(self.store,model,sleep=lambda _:None)
        for _ in range(10):
            if not runtime.step(KEY):break
        out=self.store.response(KEY)
        self.assertEqual(out['extracted_through_seq'],6)
        self.assertEqual(out['rendered_through_seq'],6)
        self.assertEqual(out['status'],'live')
        self.assertEqual(self.store.evidence(KEY)[0]['context_event_ids'],[e['event_id'] for e in refs])
        self.assertIn(budget.OMISSION,model.calls[0][1].content)
        stored=json.loads(self.store.db.execute('SELECT data FROM sources WHERE seq=1').fetchone()[0])
        self.assertEqual(stored['text'],refs[0]['text'])

    def test_omitted_reference_is_not_an_allowed_source_or_context_dependency(self):
        refs=[event(1,text='旧'*1000),event(2,text='旧'*1000)];focus=[event(3)]
        base=budget.message_bytes(reference.messages(KEY,focus,[]))
        with patch.object(budget,'MESSAGE_BYTES',base+600):
            _,provided=reference.prepare(KEY,focus,refs)
        self.assertEqual(provided,[])
        raw=json.loads(extraction('m3'));raw['evidences'][0]['source_event_ids']+=['m1']
        from minutes_worker.runtime import parse_evidence
        with self.assertRaises(ValueError):parse_evidence(json.dumps(raw),focus,provided)

    def test_visibility_filter_precedes_excerpting(self):
        rows=[dict(event(1,'secret','秘密'*5000),reference_readers=['bob']),
              dict(event(2,'public','头\n'+'公共'*5000+'\n尾'),reference_readers=['alice','bob']),
              dict(event(3,'a'),reference_readers=['alice'])]
        self.seed(rows)
        refs=reference.select(self.store,KEY,[rows[-1]])
        messages,provided=reference.prepare(KEY,[rows[-1]],refs)
        self.assertNotIn('秘密',messages[1].content)
        self.assertEqual([e['event_id'] for e in provided],['m2'])

    def test_budget_failure_does_not_advance_or_call_model(self):
        self.seed([event(1,text='\x00'*20000)])
        model=Script([])
        self.assertFalse(Runtime(self.store,model).step(KEY))
        self.assertEqual(self.store.row(KEY)['extracted'],0)
        self.assertEqual(model.calls,[])

    def test_brief_extraction_uses_same_budget_without_human_writer(self):
        brief.prepare(self.store,dict(view_key=KEY,bot_id='new',cutoff_seq=6))
        rows=[event(i,text='头\n'+'材料'*5000+'\n尾') for i in range(1,6)]+[event(6)]
        self.store.ingest(page(rows,completed=True))
        self.store.db.execute('UPDATE views SET extracted=5 WHERE view_key=?',(KEY,))
        self.store.db.commit()
        self.store.ingest(page([],after=6,completed=True))
        model=Script([extraction('m6'),answer()]);runtime=Runtime(self.store,model,sleep=lambda _:None)
        for _ in range(10):
            if not runtime.step(KEY):break
        self.assertEqual(brief.read(self.store,KEY)['status'],'ready')
        self.assertEqual(self.store.row(KEY)['written'],0)
        self.assertEqual(len(model.calls),2)
        self.assertIn(budget.OMISSION,model.calls[0][1].content)


if __name__=='__main__':unittest.main()
