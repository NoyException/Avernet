"""Conformance for the local retrieval-snapshot-v1 and two caller entry points."""
from dataclasses import replace
import json
import unittest
from minutes_worker.retrieval import retrieve, RetrievalTurn
from minutes_worker.retrieval_models import Snapshot, Source, Evidence, Fact, Relation, Budget
from minutes_worker.retrieval_io import decode, encode
from minutes_worker.retrieval_text import terms


def fixture(texts=('legacy_v1采购上限40元，必须含税。','负责人明确修订采购为60元，含税要求不变。'), edges=(('supersedes',2,1,2),)):
    sources=tuple(Source(f'm{i}',i,'负责人',t,f'2026-10-26T09:{i:02d}:00+08:00') for i,t in enumerate(texts,1))
    evs=tuple(Evidence(f'e{i}',s.text,'','decision_constraint',(s.event_id,)) for i,s in enumerate(sources,1))
    facts=tuple(Fact(f'f{i}',(f'e{i}',)) for i in range(1,len(texts)+1))
    rels=tuple(Relation(f'r{i}',kind,f'f{a}',f'f{b}',(f'e{basis}',)) for i,(kind,a,b,basis) in enumerate(edges,1))
    return Snapshot('test','bot-A','acl-v1',len(texts),len(texts),frozenset(s.event_id for s in sources),sources,evs,facts,rels)


class RetrievalContractTests(unittest.TestCase):
    def test_old_wording_routes_to_new_and_renders_chronologically(self):
        r=retrieve(fixture(),'legacy_v1')
        self.assertEqual(r.status,'ok');self.assertEqual(len(r.groups),1)
        self.assertEqual(set(r.groups[0]['fact_ids']),{'f1','f2'})
        self.assertLess(r.rendered_context.index('40元'),r.rendered_context.index('60元'))
        self.assertIn('含税',r.rendered_context)
        for internal in ('f1','f2','e1','r1','source_seq'):self.assertNotIn(internal,r.rendered_context)

    def test_detail_is_searchable_and_not_dropped(self):
        s=fixture(('规则说明',),())
        s=replace(s,evidence=(replace(s.evidence[0],detail='当供货晚于周五时，改用备用通道，不得降低品质。'),))
        r=retrieve(s,'备用通道')
        self.assertEqual(r.status,'ok');self.assertIn('不得降低品质',r.rendered_context)

    def test_all_conflicts_and_long_chain_are_expanded(self):
        s=fixture(('legacy_v1旧方案','另一个方案','再次修订','其他分歧','再修订'),
                  (('conflicts_with',2,1,2),('supersedes',3,2,3),('conflicts_with',4,1,4),('supersedes',5,3,5)))
        r=retrieve(s,'legacy_v1');self.assertEqual(len(r.groups[0]['fact_ids']),5)
        self.assertEqual(len(r.groups[0]['relations']),4)
        self.assertIn('不自动按新旧裁决',r.rendered_context)

    def test_component_budget_never_leaves_old_side_alone(self):
        r=retrieve(fixture(),'legacy_v1',Budget(max_chars=120))
        self.assertEqual(r.status,'incomplete');self.assertFalse(r.groups)
        self.assertLessEqual(len(r.rendered_context),120);self.assertNotIn('40元',r.rendered_context)

    def test_character_budget_includes_details_relations_and_header(self):
        s=fixture();full=retrieve(s,'legacy_v1')
        r=retrieve(s,'legacy_v1',Budget(max_chars=len(full.rendered_context)-1))
        self.assertEqual(r.status,'incomplete');self.assertFalse(r.groups)
        self.assertNotIn('40元',r.rendered_context)

    def test_relation_node_edge_cycle_limits_fail_closed(self):
        for budget in (Budget(max_nodes=1),):
            r=retrieve(fixture(),'legacy_v1',budget)
            self.assertIn('relation_limit',r.limits);self.assertFalse(r.groups)
        s=fixture(('legacy_v1','update','next'),(('supersedes',2,1,2),('supersedes',3,2,3)))
        self.assertFalse(retrieve(s,'legacy_v1',Budget(max_edges=1)).groups)
        cyc=fixture(edges=(('supersedes',2,1,2),('supersedes',1,2,1)))
        r=retrieve(cyc,'legacy_v1');self.assertIn('relation_cycle',r.limits);self.assertFalse(r.groups)

    def test_permission_projection_precedes_scoring_and_expansion(self):
        s=fixture();s=replace(s,authorized_event_ids=frozenset({'m1'}))
        a=retrieve(s,'legacy_v1')
        b=retrieve(replace(s,evidence=(s.evidence[0],replace(s.evidence[1],statement='SECRET 不得透露'))),'legacy_v1')
        self.assertEqual(a,b);self.assertNotIn('60元',a.rendered_context)
        self.assertNotIn('SECRET',a.rendered_context)

    def test_independent_relation_basis_must_be_authorized(self):
        s=fixture(('legacy_v1旧要求','公开冲突要求','SECRET依据'),(('conflicts_with',2,1,3),))
        s=replace(s,authorized_event_ids=frozenset({'m1','m2'}))
        r=retrieve(s,'legacy_v1')
        self.assertEqual(r.groups[0]['fact_ids'],['f1']);self.assertNotIn('SECRET',r.rendered_context)
        self.assertFalse(r.groups[0]['relations'])

    def test_future_information_and_future_basis_do_not_enter(self):
        s=replace(fixture(),cutoff_seq=1,processed_through_seq=1)
        r=retrieve(s,'legacy_v1');self.assertNotIn('60元',r.rendered_context)
        self.assertEqual(r.groups[0]['fact_ids'],['f1'])

    def test_hidden_context_dependency_filters_resolved_text(self):
        s=fixture();e=replace(s.evidence[0],context_event_ids=('m2',))
        s=replace(s,evidence=(e,s.evidence[1]),authorized_event_ids=frozenset({'m1'}))
        self.assertEqual(retrieve(s,'legacy_v1').status,'empty')

    def test_mixed_fact_uses_visible_member_not_hidden_representative(self):
        s=fixture(('public_rule 40元','SECRET 900元'),())
        s=replace(s,facts=(Fact('same',('e1','e2')),),authorized_event_ids=frozenset({'m1'}))
        r=retrieve(s,'public_rule');self.assertIn('40元',r.rendered_context)
        self.assertNotIn('900元',r.rendered_context)

    def test_equal_fact_members_do_not_repeat(self):
        s=fixture(('legacy_v1','legacy_v1'),())
        s=replace(s,facts=(Fact('same',('e1','e2')),))
        self.assertEqual(retrieve(s,'legacy_v1').rendered_context.count('legacy_v1'),1)

    def test_proposal_not_upgraded_and_partial_change_does_not_erase_old(self):
        s=fixture(edges=(('conflicts_with',2,1,2),))
        s=replace(s,evidence=(s.evidence[0],replace(s.evidence[1],statement_type='proposal')))
        r=retrieve(s,'legacy_v1')
        self.assertIn('请求/提议',r.rendered_context);self.assertIn('40元',r.rendered_context)
        self.assertIn('不自动按新旧裁决',r.rendered_context)

    def test_new_relation_not_suppressed_by_seen_evidence(self):
        s=replace(fixture(),context_evidence_ids=frozenset({'e1','e2'}))
        self.assertEqual(retrieve(s,'legacy_v1').status,'ok')
        s=replace(s,context_relation_ids=frozenset({'r1'}))
        self.assertEqual(retrieve(s,'legacy_v1').status,'empty')

    def test_current_context_dedup_is_not_persistent_delivery_history(self):
        s=fixture();turn=RetrievalTurn(s)
        self.assertEqual(turn.automatic('legacy_v1'),turn.search_history('legacy_v1'))
        self.assertEqual(turn.automatic('legacy_v1'),turn.automatic('legacy_v1'))

    def test_lagging_index_always_reports_incomplete_coverage(self):
        s=replace(fixture(),processed_through_seq=1)
        r=retrieve(s,'legacy_v1');self.assertIn('coverage_incomplete',r.limits)
        self.assertNotIn('60元',r.rendered_context);self.assertIn('不能据单项',r.rendered_context)

    def test_empty_query_and_missing_host_binding_fail(self):
        for query in ('', '  '):
            with self.assertRaises(ValueError):retrieve(fixture(),query)
        with self.assertRaises(ValueError):retrieve(replace(fixture(),permission_version=''),'预算')
        with self.assertRaises(ValueError):retrieve(fixture(),'预算',Budget(max_chars=0))
        self.assertEqual(retrieve(fixture(),'nothing_found_xyz').status,'empty')

    def test_legacy_unproven_relation_and_unknown_references_fail(self):
        s=fixture()
        with self.assertRaises(ValueError):retrieve(replace(s,relations=(replace(s.relations[0],basis_evidence_ids=()),)),'预算')
        with self.assertRaises(ValueError):retrieve(replace(s,facts=(Fact('f',('unknown',)),)),'预算')

    def test_snapshot_roundtrip_and_unknown_fields_rejected(self):
        s=fixture();self.assertEqual(decode(json.loads(json.dumps(encode(s)))),s)
        obj=encode(s);obj['unexpected']='secret'
        with self.assertRaises(ValueError):decode(obj)
        obj=encode(s);obj.pop('authorized_event_ids')
        with self.assertRaises(ValueError):decode(obj)

    def test_negation_units_and_identifiers_survive_tokenization(self):
        tokens=terms('不得发布 sku-01 40元 不含税')
        for token in ('不得','发布','sku-01','40','含税'):self.assertIn(token,tokens)

    def test_same_source_keeps_input_evidence_order_not_random_ids(self):
        s=fixture(('legacy_v1 first second',),())
        s=replace(s,evidence=(Evidence('z-first','legacy_v1 first','','state',('m1',)),
                              Evidence('a-second','legacy_v1 second','','state',('m1',))),
                    facts=(Fact('first',('z-first',)),Fact('second',('a-second',))))
        r=retrieve(s,'legacy_v1')
        self.assertLess(r.rendered_context.index('legacy_v1 first'),r.rendered_context.index('legacy_v1 second'))

    def test_timeout_is_not_an_empty_success(self):
        from unittest.mock import patch
        with patch('minutes_worker.retrieval.time.monotonic',side_effect=[0,3]):
            r=retrieve(fixture(),'legacy_v1')
        self.assertEqual(r.status,'incomplete');self.assertIn('timeout',r.limits)

    def test_group_limit_and_total_real_characters(self):
        s=fixture(('legacy_v1 record1','legacy_v1 record2','legacy_v1 record3'),())
        r=retrieve(s,'legacy_v1',Budget(max_groups=1,max_chars=800))
        self.assertEqual(len(r.groups),1);self.assertIn('group_limit',r.limits)
        self.assertLessEqual(len(r.rendered_context),800)

    def test_record_fields_rejected_at_json_boundary(self):
        obj=encode(fixture());obj['sources'][0]['extra']='unsupported'
        with self.assertRaises(ValueError):decode(obj)

    def test_cli_success_and_failure_are_explicit(self):
        import os
        from pathlib import Path
        import subprocess
        import sys
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'snapshot.json';path.write_text(json.dumps(encode(fixture())))
            env=dict(os.environ,PYTHONPATH=str(Path(__file__).parents[1]))
            base=[sys.executable,'-m','minutes_worker.retrieval_cli','--snapshot',str(path),'--query','legacy_v1']
            a=subprocess.run(base+['--mode','automatic'],capture_output=True,text=True,env=env,check=True)
            b=subprocess.run(base+['--mode','tool'],capture_output=True,text=True,env=env,check=True)
            self.assertEqual(json.loads(a.stdout),json.loads(b.stdout))
            path.write_text('{"secret":"do_not_echo"}')
            bad=subprocess.run(base,capture_output=True,text=True,env=env)
            self.assertEqual(bad.returncode,1);self.assertEqual(json.loads(bad.stdout)['status'],'failed')
            self.assertNotIn('do_not_echo',bad.stdout)

    def test_character_only_budget_does_not_have_an_implicit_count_cap(self):
        s=fixture(tuple(f'legacy_v1 record{i}' for i in range(8)),())
        capped=retrieve(s,'legacy_v1',Budget(max_chars=3000))
        uncapped=retrieve(s,'legacy_v1',Budget(max_chars=3000,max_groups=None))
        self.assertEqual(len(capped.groups),5);self.assertIn('group_limit',capped.limits)
        self.assertEqual(len(uncapped.groups),8);self.assertNotIn('group_limit',uncapped.limits)
        self.assertLessEqual(len(uncapped.rendered_context),3000)
        short=retrieve(s,'legacy_v1',Budget(max_chars=300,max_groups=None))
        self.assertIn('character_limit',short.limits)
        self.assertLessEqual(len(short.rendered_context),300)

    def test_no_group_limit_keeps_relation_and_safety_constraints(self):
        r=retrieve(fixture(),'legacy_v1',Budget(max_groups=None,max_chars=120))
        self.assertEqual(r.status,'incomplete');self.assertNotIn('40元',r.rendered_context)
        for invalid in (0,-1,51,False,1.5,'none'):
            with self.assertRaises(ValueError):Budget(max_groups=invalid).validate()
