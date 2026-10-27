"""Constraint ledger conformance, visibility and write protocol; no network."""
from dataclasses import asdict, replace
import json
import unittest
from minutes_worker.constraints import Ledger, Revision, project, retrieve, validate
from minutes_worker.constraint_updates import payload, parse
from minutes_worker.retrieval_models import Snapshot, Source, Evidence
from minutes_worker.model import retry
from test_online import Script


def snapshot(texts):
    ss=tuple(Source('m'+str(i),i,'负责人',t,'') for i,t in enumerate(texts,1))
    es=tuple(Evidence('e'+str(i),s.text,'','decision_constraint',(s.event_id,)) for i,s in enumerate(ss,1))
    return Snapshot('session','view','grant',len(ss),len(ss),frozenset(s.event_id for s in ss),ss,es,(),())


def update(subject,text,basis,replaces=()):
    return dict(subject=subject,text=text,basis=list(basis),replaces=list(replaces))


def apply(g,s,new,updates=(),withdrawals=()):
    return parse(g,s,tuple(new),json.dumps(dict(updates=list(updates),withdrawals=list(withdrawals))))


class ConstraintsTest(unittest.TestCase):
    def setUp(self):
        self.s=snapshot(['采购上限800元，必须含税。','上限改为900元。','上限改为850元。','统一改为1000元。'])
        self.g=apply(Ledger('session',0),self.s,['e1'],[
            update('采购上限','采购上限800元',['e1']),update('税费','采购必须含税',['e1'])])

    def test_partial_update_preserves_other_constraint_and_original(self):
        g=apply(self.g,self.s,['e2'],[update('采购上限','采购上限900元',['e2'],['v1'])])
        self.assertEqual([v.text for v in project(g,self.s)[0]],['采购必须含税','采购上限900元'])
        self.assertEqual(len(self.g.versions),2);self.assertEqual(self.g.revisions,())

    def test_private_revision_not_global_active(self):
        g=apply(self.g,self.s,['e2'],[update('采购上限','采购上限900元',['e2'],['v1'])])
        public=replace(self.s,authorized_event_ids=frozenset({'m1'}))
        self.assertEqual([v.version_id for v in project(g,public)[0]],['v1','v2'])
        self.assertEqual(project(g,public)[2],())

    def test_branch_merge_public_bypasses_hidden_ancestor_without_leak(self):
        g=apply(self.g,self.s,['e2'],[update('采购上限','采购上限900元',['e2'],['v1'])])
        g=apply(g,self.s,['e3'],[update('采购上限','采购上限850元',['e3'],['v1'])])
        self.assertEqual({v.version_id for v in project(g,self.s)[0]},{'v2','v3','v4'})
        g=apply(g,self.s,['e4'],[update('采购上限','采购上限1000元',['e4'],['v1','v3','v4'])])
        public=replace(self.s,authorized_event_ids=frozenset({'m1','m4'}))
        active,_,edges=project(g,public)
        self.assertEqual({v.version_id for v in active},{'v2','v5'})
        self.assertEqual(edges[0].target_ids,('v1',))
        self.assertNotIn('v3',json.dumps([asdict(e) for e in edges]))

    def test_derived_private_premise_hides_new_version(self):
        es=(self.s.evidence[0],self.s.evidence[1],self.s.evidence[2],replace(self.s.evidence[3],context_event_ids=('m2',)))
        s=replace(self.s,evidence=es)
        g=apply(self.g,s,['e2','e3','e4'],[update('采购上限','采购上限1000元',['e2','e4'],['v1'])])
        public=replace(s,authorized_event_ids=frozenset({'m1','m4'}))
        self.assertEqual({v.version_id for v in project(g,public)[0]},{'v1','v2'})

    def test_past_cutoff_projects_future_graph(self):
        g=apply(self.g,self.s,['e2'],[update('采购上限','采购上限900元',['e2'],['v1'])])
        past=replace(self.s,cutoff_seq=1,processed_through_seq=1)
        self.assertEqual({v.version_id for v in project(g,past)[0]},{'v1','v2'})

    def test_explicit_withdrawal_and_hidden_withdrawal(self):
        g=apply(self.g,self.s,['e2'],withdrawals=[dict(targets=['v1'],basis=['e2'])])
        self.assertEqual({v.version_id for v in project(g,self.s)[0]},{'v2'})
        public=replace(self.s,authorized_event_ids=frozenset({'m1'}))
        self.assertEqual(len(project(g,public)[0]),2)

    def test_unknown_references_duplicate_targets_empty_basis_and_no_new_basis(self):
        invalid=[update('x','x',['missing']),update('x','x',['e1']),update('x','x',['e2'],['v999']),
                 update('x','x',[],['v1']),update('x','x',['e2'],['v1','v1'])]
        for u in invalid:
            with self.subTest(u=u),self.assertRaises(ValueError):apply(self.g,self.s,['e2'],[u])
        with self.assertRaises(ValueError):apply(self.g,self.s,['e2'],[
            update('x','x',['e2'],['v1']),update('x','y',['e2'],['v1'])])

    def test_noop_advances_batch_not_reactivating(self):
        g=apply(self.g,self.s,['e2'],[update('上限','采购上限900元',['e2'],['v1'])])
        end=apply(g,self.s,['e3'])
        self.assertEqual(end.versions,g.versions);self.assertEqual(end.through_seq,3)

    def test_skipped_batch_or_unsafe_new_rejected(self):
        with self.assertRaises(ValueError):payload(self.g,self.s,('e3',))
        with self.assertRaises(ValueError):payload(self.g,replace(self.s,authorized_event_ids=frozenset({'m1'})),('e2',))

    def test_foreign_scope_and_backward_edges_fail(self):
        with self.assertRaises(ValueError):project(replace(self.g,session_id='other'),self.s)
        bad=replace(self.g,revisions=(Revision('r1',('v1',),'',('e1',)),))
        with self.assertRaises(ValueError):validate(bad,self.s)

    def test_budget_no_silent_partial_requirement_and_coverage(self):
        r=retrieve(self.g,self.s,'采购',3000)
        self.assertEqual(r['status'],'incomplete') # graph only processed e1 of four sources
        self.assertIn('800',r['rendered_context'])
        r=retrieve(self.g,self.s,'采购',1)
        self.assertEqual(r['rendered_context'],'');self.assertEqual(r['versions'],())
        self.assertEqual(r['status'],'incomplete')

    def test_protocol_retry_only(self):
        fake=Script(['bad','{"updates":[],"withdrawals":[]}'])
        g=retry(fake,[],lambda t:parse(self.g,self.s,('e2',),t),sleep=lambda _:None)
        self.assertEqual(g.through_seq,2);self.assertEqual(len(fake.calls),2)


class ConstraintRunnerTest(unittest.TestCase):
    def test_real_runner_capture_resume_and_json_round_trip(self):
        from compare_constraints_real import job, load_ledger
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        s=snapshot(['采购上限800元。'])
        item=dict(name='fixture',dataset='synthetic',views=[dict(name='all',allowed=['m1'],expected=['800元'])])
        reply=json.dumps(dict(updates=[update('采购上限','采购上限800元',['e1'])],withdrawals=[]))
        with TemporaryDirectory() as folder:
            with patch('compare_constraints_real.Model',return_value=Script([reply])):
                a=job(item,s,('unused','unused','fake'),Path(folder),{'v':1})
            with patch('compare_constraints_real.Model',side_effect=AssertionError('must resume')):
                b=job(item,s,('unused','unused','fake'),Path(folder),{'v':1})
            self.assertEqual(a,b)
            raw=json.loads(json.dumps(a['steps'][0]['ledger']))
            self.assertEqual(load_ledger(raw).versions[0].text,'采购上限800元')
            with self.assertRaises(ValueError):job(item,s,('unused','unused','fake'),Path(folder),{'v':2})

    def test_model_failure_stops_stream_not_noop(self):
        from compare_constraints_real import job
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        s=snapshot(['采购上限800元。','采购上限改900元。'])
        item=dict(name='failure',dataset='synthetic',views=[])
        with TemporaryDirectory() as folder,patch('compare_constraints_real.Model',return_value=Script(['bad']*3)):
            r=job(item,s,('unused','unused','fake'),Path(folder),{})
        self.assertEqual(r['status'],'failed_model_or_protocol')
        self.assertEqual(len(r['steps']),1);self.assertEqual(r['views'],[])
        self.assertEqual(len(r['steps'][0]['calls']),3)


class FutureDependencyTest(unittest.TestCase):
    def test_future_context_cannot_enter_earlier_write_batch(self):
        s=snapshot(['采购上限800元。','将来补充含税。'])
        s=replace(s,evidence=(replace(s.evidence[0],context_event_ids=('m2',)),s.evidence[1]))
        with self.assertRaises(ValueError):payload(Ledger(s.session_id,0),s,('e1',))


if __name__=='__main__':unittest.main()
