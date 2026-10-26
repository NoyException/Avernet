import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from compare_matter_extraction_real import replay
from test_online import Script, event, extraction


class MatterExperimentTests(unittest.TestCase):
    def test_paired_replay_changes_only_system_prompt_and_preserves_flush(self):
        item = dict(name='fixture', session_id='fixture', head=1,
                    origin='unit fixture, not semantic quality evidence', sources=[event(1)])
        saved = []
        with tempfile.TemporaryDirectory() as output:
            for arm, system in [('baseline','old extraction'),('candidate','new extraction')]:
                model = Script([extraction('m1'), 'BODY:\n## 进展\n预算为5元'])
                with patch('compare_matter_extraction_real.Model', return_value=model):
                    row = replay(item, arm, system, ('unused','unused','unused'), output)
                self.assertEqual(row['metrics']['status'], 'complete')
                run = json.loads((Path(output)/arm/'fixture.json').read_text())
                self.assertEqual(run['final']['editable_markdown'], '')
                self.assertEqual(model.calls[0][0].content, system)
                self.assertTrue(row['metrics']['fixed_prefix_monotonic'])
                self.assertTrue(row['metrics']['source_order_monotonic'])
                saved.append((model.calls,run))
            self.assertEqual(saved[0][0][0][1],saved[1][0][0][1])
            self.assertEqual(saved[0][0][1],saved[1][0][1])
            self.assertEqual(saved[0][1]['evidence'],saved[1][1]['evidence'])
            with self.assertRaisesRegex(ValueError,'another experiment'):
                replay(item,'candidate','changed prompt',('unused','unused','unused'),output)

    def test_candidate_is_bounded_and_retains_unchanged_output_fields(self):
        text = Path(__file__).parents[1].joinpath('minutes_worker/extract_source_complete.txt').read_text()
        self.assertLess(len(text), 3000)
        for field in ('statement:', 'detail:', 'statement_type:', 'source_event_ids:'):
            self.assertIn(field, text)
        for word in ('decision_constraint','state','proposal','judgment'):
            self.assertIn(word,text)
        for case_word in ('星河','山海','S型','世界杯','BCS-'):
            self.assertNotIn(case_word,text)

    def test_offline_lanes_follow_visibility_not_speaker_and_do_not_invent_readers(self):
        from prepare_matter_inputs import normalize
        common=dict(text='事项',occurred_at='2026-10-26T10:00:00+08:00')
        events=[dict(common,event_id='a',seq=1,speaker='Alice',visibility={'kind':'public'}),
                dict(common,event_id='b',seq=2,speaker='Bob',visibility={'kind':'public'}),
                dict(common,event_id='c',seq=3,speaker='Alice',visibility={'kind':'named','to':['Bob']})]
        result=normalize('fixture','fixture',events,'fixture')
        self.assertEqual(result['sources'][0]['lane'],result['sources'][1]['lane'])
        self.assertNotEqual(result['sources'][0]['lane'],result['sources'][2]['lane'])
        self.assertNotIn('reference_readers',result['sources'][0])
        self.assertEqual(json.loads(result['sources'][2]['lane'])[2]['to'],['Alice','Bob'])

    def test_report_excludes_failed_stream_from_ne_but_keeps_execution_and_cost(self):
        from report_matter_extraction import aggregate
        base=dict(calls=2,extraction_calls=1,writer_calls=1,evidence=1,
                  final_characters=100,evidence_content_characters=10,
                  parser_discarded_candidates=0,invalid_extraction_attempts=0,
                  response_errors=0,input_message_bytes=50,erasure_characters=10)
        rows=[dict(name='bcs-01',arm='baseline',metrics=dict(base,status='complete')),
              dict(name='bcs-03',arm='baseline',metrics=dict(base,status='failed_model_or_protocol',
                   erasure_characters=900))]
        result=aggregate(rows)[0]
        self.assertEqual((result['streams'],result['complete']),(2,1))
        self.assertEqual(result['calls'],4)
        self.assertEqual(result['complete_only']['calls'],2)
        self.assertEqual(result['micro_NE_char'],0.1)

    def test_writer_variant_uses_production_runtime_and_is_bound_to_resume(self):
        item=dict(name='writer-fixture',session_id='fixture',head=1,
                  origin='unit fixture',sources=[event(1)])
        with tempfile.TemporaryDirectory() as output:
            model=Script([extraction('m1'),'BODY:\n## 进展\n已汇报预算5元'])
            with patch('compare_matter_extraction_real.Model',return_value=model):
                row=replay(item,'candidate','extract',('unused','unused','unused'),
                           output,writer_system='writer variant')
            self.assertEqual(model.calls[1][0].content,'writer variant')
            self.assertEqual(row['metrics']['writer_calls'],1)
            self.assertEqual(row['metrics']['final_characters'],len('## 进展\n已汇报预算5元'))
            with self.assertRaisesRegex(ValueError,'another experiment'):
                replay(item,'candidate','extract',('unused','unused','unused'),
                       output,writer_system='other writer')

    def test_refinement_keeps_generic_example_and_bounded_prompts(self):
        root=Path(__file__).parents[1]/'minutes_worker'
        extract=(root/'extract_source_complete.txt').read_text()
        writer=(root/'writer_system.txt').read_text()
        self.assertLess(len(extract),3000)
        self.assertLess(len(writer),3350)
        self.assertIn('示例输入：',writer)
        self.assertIn('示例输出：\nBODY:',writer)
        self.assertIn('约束',writer)
        self.assertNotIn('BCS-',writer)

    def test_frozen_writer_preserves_evidence_and_makes_no_extraction_call(self):
        from compare_frozen_writer_real import replay_frozen
        ev=dict(statement='已汇报预算5元',detail=None,statement_type='state',
                source_event_ids=['m1'],source_seq=1,evidence_id='ev1',
                within_message_index=1,seq_no=1,lane='public',context_event_ids=[])
        source=dict(name='frozen-fixture',sources=[event(1)],evidence=[ev],
                    final=dict(status='complete'))
        with tempfile.TemporaryDirectory() as output:
            model=Script(['BODY:\n## 进展\n已汇报预算5元'])
            with patch('compare_frozen_writer_real.Model',return_value=model):
                row=replay_frozen(source,'candidate','writer',('unused','unused','unused'),output)
            self.assertEqual(len(model.calls),1)
            self.assertEqual(row['metrics']['extraction_calls'],0)
            result=json.loads((Path(output)/'candidate/frozen-fixture.json').read_text())
            self.assertEqual(result['evidence'],[ev])
            self.assertEqual(result['final']['editable_markdown'],'')
            self.assertEqual(json.loads(model.calls[0][1].content)['NEW_UPDATES'],[ev])
            with self.assertRaisesRegex(ValueError,'incomplete'):
                replay_frozen(dict(source,final=dict(status='failed')), 'baseline','writer',
                              ('unused','unused','unused'),output)

    def test_semantic_summary_uses_paired_complete_denominator(self):
        from report_matter_extraction import semantic_summary
        point=dict(priority='core',baseline=dict(evidence='pass',minutes='pass'),
                   candidate=dict(evidence='missing',minutes='missing'))
        metrics=dict(status='complete',calls=1,extraction_calls=1,writer_calls=0,
                     evidence=1,final_characters=10,input_message_bytes=20,erasure_characters=2)
        rows=[dict(name=n,arm=a,metrics=dict(metrics,status=status)) for n,a,status in (
            ('bcs-01','baseline','complete'),('bcs-01','candidate','complete'),
            ('bcs-02','baseline','complete'),('bcs-02','candidate','failed'))]
        result=semantic_summary(rows,dict(cases={'bcs-01':[point],'bcs-02':[point]}))
        self.assertEqual(result['common_complete_bcs'],['bcs-01'])
        self.assertEqual(result['semantic']['bcs_core']['points'],1)
        self.assertEqual(result['semantic']['bcs_core']['candidate']['evidence'],{'missing':1})
        self.assertEqual(result['common_bcs_mechanical']['baseline']['NE_char'],0.2)
