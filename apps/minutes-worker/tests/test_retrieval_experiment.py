"""Adapter checks: bind replay inputs, never fabricate relations or clock times."""
import unittest
from compare_retrieval_real import synthetic, frozen_snapshot, infer_relations
from compare_retrieval_tool_real import decision
from minutes_worker.retrieval import RetrievalTurn
from test_online import Script


class RetrievalExperimentTests(unittest.TestCase):
    def test_synthetic_snapshots_are_explicit_and_valid(self):
        for name,query,s in synthetic():
            s.validate();self.assertTrue(name.startswith('synthetic-'))
            self.assertEqual(s.relations,())
            self.assertIn(RetrievalTurn(s).automatic(query).status,{'ok','incomplete'})

    def test_normalized_logical_clock_does_not_become_calendar_date(self):
        run=dict(name='fixture',sources=[dict(event_id='m1',seq=1,speaker='A',text='budget',occurred_at=1)],
                 evidence=[dict(evidence_id='e1',statement='budget',detail=None,statement_type='state',
                                source_event_ids=['m1'],context_event_ids=[])])
        s=frozen_snapshot(run);s.validate();self.assertEqual(s.sources[0].occurred_at,'')

    def test_relation_builder_requires_actual_supplied_basis_and_retries(self):
        _,_,s=synthetic()[1]
        model=Script(['{"relations":[{"relation_type":"conflicts_with","source_fact_id":"f2",'
                      '"target_fact_id":"f1","basis_evidence_ids":["e1","e2"]}]}'])
        linked=infer_relations(s,model)
        self.assertEqual(len(linked.relations),1)
        self.assertEqual(linked.relations[0].basis_evidence_ids,('e1','e2'))

    def test_tool_arguments_cannot_override_target_or_permissions(self):
        self.assertEqual(decision('{"action":"search_history","query":"预算"}')['query'],'预算')
        for raw in ('{"action":"search_history","query":"预算","bot_id":"other"}',
                    '{"action":"execute","query":"发布"}', '{"action":"answer","answer":""}'):
            with self.assertRaises(ValueError):decision(raw)

    def test_relation_model_sees_only_authorized_projection(self):
        from dataclasses import replace
        from unittest.mock import patch
        _,_,s=synthetic()[1]
        s=replace(s,authorized_event_ids=frozenset({'m1'}))
        model=Script(['{"relations":[]}'])
        linked=infer_relations(s,model)
        self.assertNotIn('免安全评审直接发布的建议',model.calls[0][1].content)
        self.assertEqual(linked.relations,())
        invalid='{"relations":[{"relation_type":"conflicts_with","source_fact_id":"f2","target_fact_id":"f1","basis_evidence_ids":["e2"]}]}'
        model=Script([invalid]*3)
        with patch('minutes_worker.model.time.sleep'):
            with self.assertRaises(RuntimeError):infer_relations(s,model)
        self.assertEqual(len(model.calls),3)

    def test_budget_runner_binds_policy_and_keeps_prompt_and_sources(self):
        import json
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from compare_retrieval_budget_real import replay
        from test_retrieval import fixture
        s=fixture(tuple('legacy_v1 '+str(i) for i in range(8)),())
        records=[]
        with tempfile.TemporaryDirectory() as folder:
            for policy in ('five','chars'):
                model=Script(['预算报告'])
                with patch('compare_retrieval_budget_real.Model',return_value=model):
                    r=replay('fixture','atomic',policy,'legacy_v1',s,('x','y','z'),Path(folder),{'code':'frozen'})
                self.assertEqual(r['status'],'complete');records.append((r,model.calls))
            self.assertEqual(records[0][0]['snapshot_sha256'],records[1][0]['snapshot_sha256'])
            self.assertEqual(records[0][1][0][0],records[1][1][0][0])
            self.assertEqual(len(records[0][0]['memory']['groups']),5)
            self.assertEqual(len(records[1][0]['memory']['groups']),8)
            with self.assertRaisesRegex(ValueError,'another experiment'):
                replay('fixture','atomic','five','legacy_v1',s,('x','y','z'),Path(folder),{'code':'changed'})
