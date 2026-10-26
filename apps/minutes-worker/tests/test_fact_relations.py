"""Candidate-only protocol conformance and visibility/source-order safety checks."""
from dataclasses import replace
import json
import unittest
from minutes_worker.fact_relations import (visible_snapshot, payload, messages, parse_merges,
    parse_relations, encode_candidate)
from test_retrieval import fixture


def base():
    return visible_snapshot(fixture(('预算800元，含税', '预算800元，含税', '额度改为900元，含税不变'), ()))


def relation(s, **changes):
    r = dict(relation_type='supersedes', source_fact_id='f3', target_fact_id='f1',
             scope='仅预算额度', basis_evidence_ids=['e1','e3'])
    r.update(changes)
    return json.dumps(dict(relations=[r]), ensure_ascii=False)


class FoundationTests(unittest.TestCase):
    def test_empty_merge_preserves_every_evidence(self):
        s = base(); result = parse_merges(s, '{"equivalent_sets":[]}')
        self.assertEqual(result.evidence, s.evidence)
        self.assertEqual([f.evidence_ids for f in result.facts], [('e1',),('e2',),('e3',)])

    def test_merge_preserves_members_order_and_singletons(self):
        s = base(); result = parse_merges(s, '{"equivalent_sets":[["e2","e1"]]}')
        self.assertEqual([f.evidence_ids for f in result.facts], [('e1','e2'),('e3',)])
        self.assertEqual(result.evidence, s.evidence)
        self.assertEqual(result.authorized_event_ids, s.authorized_event_ids)

    def test_malformed_unknown_overlapping_merge_rejected(self):
        for groups in ([['e1']], [['e1','e1']], [['e1','foreign']], [['e1','e2'],['e2','e3']]):
            with self.assertRaises(ValueError):
                parse_merges(base(), json.dumps(dict(equivalent_sets=groups)))
        with self.assertRaises(ValueError):
            parse_merges(base(), '{"equivalent_sets":[],"summary":"made up"}')

    def test_different_natures_rejected_without_semantic_repair(self):
        s = base(); e = replace(s.evidence[1], statement_type='proposal')
        s = replace(s, evidence=(s.evidence[0],e,s.evidence[2]))
        with self.assertRaisesRegex(ValueError, 'types'):
            parse_merges(s, '{"equivalent_sets":[["e1","e2"]]}')

    def test_safe_projection_dissolves_global_clusters(self):
        s = base(); s = parse_merges(s, '{"equivalent_sets":[["e1","e2"]]}')
        s = replace(s, authorized_event_ids=frozenset({'m1','m3'}))
        safe = visible_snapshot(s)
        self.assertEqual([f.evidence_ids for f in safe.facts], [('e1',),('e3',)])
        self.assertNotIn('m2', {x.event_id for x in safe.sources})
        with self.assertRaises(ValueError):
            payload(s)

    def test_cutoff_processing_and_reference_dependencies_respected(self):
        s = replace(base(), processed_through_seq=2)
        self.assertNotIn('e3', str(payload(visible_snapshot(s))))
        s = base(); e = replace(s.evidence[0], context_event_ids=('m3',))
        s = replace(s, evidence=(e,)+s.evidence[1:], processed_through_seq=2)
        self.assertEqual([e.evidence_id for e in visible_snapshot(s).evidence], ['e2'])

    def test_originals_and_explicit_clock_present_and_immutable(self):
        s = base(); p = payload(s)
        self.assertEqual([t['source_seq'] for t in p['timeline']], [1,2,3])
        self.assertEqual(p['timeline'][0]['original'], s.sources[0].text)
        self.assertEqual(p['timeline'][0]['evidence'][0]['detail'], s.evidence[0].detail)
        self.assertEqual(messages(s,'merge')[0].role, 'system')

    def test_relation_scope_is_required_and_both_sides_must_support(self):
        s = base(); rs = parse_relations(s, relation(s))
        self.assertEqual(rs[0].scope, '仅预算额度')
        for change in (dict(scope=''), dict(basis_evidence_ids=['e3']), dict(basis_evidence_ids=['foreign'])):
            with self.assertRaises(ValueError):
                parse_relations(s, relation(s, **change))

    def test_backwards_revision_and_unknown_endpoints_rejected(self):
        for change in (dict(source_fact_id='f1',target_fact_id='f3'),dict(source_fact_id='foreign'),
                       dict(source_fact_id='f1'),dict(relation_type='same_topic')):
            with self.assertRaises(ValueError):
                parse_relations(base(), relation(base(), **change))

    def test_duplicate_pair_rejected_even_with_different_type(self):
        raw = json.loads(relation(base())); other = dict(raw['relations'][0], relation_type='conflicts_with')
        raw['relations'].append(other)
        with self.assertRaises(ValueError):
            parse_relations(base(), json.dumps(raw))

    def test_conflict_does_not_require_authority_or_later_source(self):
        s = base(); result = parse_relations(s, relation(s, relation_type='conflicts_with',
                                                         source_fact_id='f1',target_fact_id='f3'))
        self.assertEqual(result[0].relation_type,'conflicts_with')

    def test_scoped_schema_is_not_legacy_snapshot(self):
        from minutes_worker.retrieval_io import decode
        s=base(); encoded=encode_candidate(s,parse_relations(s,relation(s)))
        self.assertEqual(encoded['schema'], 'fact-relation-candidate-v1')
        self.assertEqual(encoded['scoped_relations'][0]['scope'], '仅预算额度')
        with self.assertRaises(ValueError):decode(encoded)

    def test_candidate_round_trip_rejects_scope_loss(self):
        from minutes_worker.fact_relations import decode_candidate
        s=base(); rs=parse_relations(s,relation(s)); raw=encode_candidate(s,rs)
        restored, edges=decode_candidate(json.loads(json.dumps(raw)))
        self.assertEqual(restored,s);self.assertEqual(edges,rs)
        del raw['scoped_relations'][0]['scope']
        with self.assertRaises(ValueError):decode_candidate(raw)

    def test_model_protocol_retry_keeps_every_attempt(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from compare_fact_relations_real import call
        from test_online import Script
        model=Script(['bad JSON','{"equivalent_sets":[["e1","e1"]]}','{"equivalent_sets":[]}'])
        with tempfile.TemporaryDirectory() as directory:
            with patch('compare_fact_relations_real.Model',return_value=model), patch('minutes_worker.model.time.sleep'):
                value=call('merge',base(),('x','secret','flash'),Path(directory)/'run.json',{'code':'frozen'})
            self.assertEqual(value['status'],'complete');self.assertEqual(len(value['calls']),3)
            with self.assertRaisesRegex(ValueError,'different inputs'):
                call('merge',base(),('x','secret','flash'),Path(directory)/'run.json',{'code':'changed'})

    def test_failed_call_stays_failed_not_empty_success(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from compare_fact_relations_real import call
        from test_online import Script
        with tempfile.TemporaryDirectory() as directory:
            with patch('compare_fact_relations_real.Model',return_value=Script(['bad']*3)),patch('minutes_worker.model.time.sleep'):
                value=call('relation_single',base(),('x','secret','flash'),Path(directory)/'run.json',{})
            self.assertEqual(value['status'],'failed_model_or_protocol');self.assertIsNone(value['result'])
            self.assertEqual(len(value['calls']),3)

    def test_full_fresh_job_and_resume_cross_json_boundary(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from compare_fact_relations_real import job
        from test_online import Script
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'inputs').mkdir()
            model=Script(['{"equivalent_sets":[["e1","e2"]]}','{"relations":[]}','{"relations":[]}'])
            with patch('compare_fact_relations_real.Model',return_value=model):
                value=job('fixture',base(),('x','secret','flash'),root,{'code':'frozen'})
            self.assertEqual(value['relation_merged']['status'],'complete')
            self.assertEqual(len(value['relation_merged']['result']['snapshot']['facts']),2)
            with patch('compare_fact_relations_real.Model',side_effect=AssertionError('unexpected rerun')):
                cached=job('fixture',base(),('x','secret','flash'),root,{'code':'frozen'})
            self.assertEqual(cached['relation_merged']['input_sha256'],value['relation_merged']['input_sha256'])

    def test_inline_layout_preserves_prompt_originals_and_memberships(self):
        from compare_fact_relation_layout_real import inline_messages
        s=parse_merges(base(),'{"equivalent_sets":[["e1","e2"]]}')
        before=messages(s,'relation');after=inline_messages(s)
        self.assertEqual(before[0],after[0])
        left=json.loads(before[1].content);right=json.loads(after[1].content)
        expected={e:f['fact_id']for f in left.pop('facts')for e in f['evidence_ids']}
        found={}
        for turn in right['timeline']:
            for e in turn['evidence']:found[e['evidence_id']]=e.pop('fact_id')
        self.assertEqual(found,expected);self.assertEqual(left,right)
