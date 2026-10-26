"""Direct-pair conformance and experiment capture. No network."""
from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from compare_evidence_pairs_real import call, prepare
from compare_retrieval_real import synthetic
from minutes_worker.evidence_relations import messages, payload, parse
from minutes_worker.model import retry
from minutes_worker.retrieval_io import encode
from test_online import Script


class DirectPairsTest(unittest.TestCase):
    def setUp(self):
        self.s = replace(synthetic()[2][2], facts=(), relations=())

    def test_all_outcomes_and_no_fact_dependency(self):
        for obj in ({'type':'none'},{'type':'duplicates'},{'type':'supersedes','scope':'仅数量'},
                    {'type':'conflicts_with','scope':'数量'}):
            r=parse(self.s,'e2','e1',json.dumps(obj))
            self.assertEqual((r.a_evidence_id,r.b_evidence_id),('e1','e2'))
            self.assertEqual(r.relation_type,obj['type'])
        self.assertNotIn('facts',payload(self.s,'e1','e2'))
        self.assertNotIn('f1',messages(self.s,'e1','e2')[1].content)

    def test_invalid_protocol_and_scope(self):
        for obj in ([],{'type':[]},{'type':'merge'},{'type':'none','scope':'x'}, {'type':'supersedes'},
                    {'type':'supersedes','scope':[]},{'type':'supersedes','scope':' '},
                    {'type':'conflicts_with','scope':'x'*301},{'type':'duplicates','id':'e1'}):
            with self.subTest(obj=obj),self.assertRaises(ValueError):
                parse(self.s,'e1','e2',json.dumps(obj))
        with self.assertRaises(ValueError):parse(self.s,'e1','e2','not JSON')

    def test_endpoint_unknown_self(self):
        for a,b in [('missing','e2'),('e1','e1')]:
            with self.assertRaises(ValueError):payload(self.s,a,b)

    def test_visibility_and_future_fail_closed(self):
        variants=[replace(self.s,authorized_event_ids=frozenset({'m1'})),
                  replace(self.s,processed_through_seq=1),replace(self.s,cutoff_seq=1,processed_through_seq=1)]
        for s in variants:
            with self.assertRaises(ValueError):payload(s,'e1','e2')
        extra=synthetic()[0][2].sources[2]
        es=(replace(self.s.evidence[0],context_event_ids=('m3',)),self.s.evidence[1])
        with self.assertRaises(ValueError):payload(replace(self.s,sources=(*self.s.sources,extra),evidence=es),'e1','e2')

    def test_chronology_uses_source_not_reference_and_ties(self):
        third=synthetic()[0][2].sources[2]
        s=replace(self.s,sources=(*self.s.sources,third),cutoff_seq=3,processed_through_seq=3,
                  authorized_event_ids=frozenset({'m1','m2','m3'}),
                  evidence=(replace(self.s.evidence[0],context_event_ids=('m3',)),self.s.evidence[1]))
        p=payload(s,'e2','e1');self.assertEqual(p['pair']['A']['source_seq'],1)
        self.assertEqual([r['seq'] for r in p['timeline']],[1,2,3])
        tie=replace(s,evidence=(s.evidence[0],replace(s.evidence[1],source_event_ids=('m1',))))
        with self.assertRaises(ValueError):parse(tie,'e1','e2','{"type":"supersedes","scope":"x"}')
        self.assertEqual(parse(tie,'e1','e2','{"type":"duplicates"}').relation_type,'duplicates')

    def test_protocol_retry_not_semantic_retry(self):
        model=Script(['broken','{"type":"none"}'])
        r=retry(model,messages(self.s,'e1','e2'),lambda t:parse(self.s,'e1','e2',t),sleep=lambda _:None)
        self.assertEqual(r.relation_type,'none');self.assertEqual(len(model.calls),2)

    def test_capture_resume_failure_and_wire(self):
        pair=dict(id='p',evidence_ids=['e1','e2'])
        before=json.dumps(encode(self.s),sort_keys=True)
        with tempfile.TemporaryDirectory() as t:
            path=Path(t)/'p.json'
            model=Script(['broken','{"type":"supersedes","scope":"仅数量"}'])
            with patch('compare_evidence_pairs_real.Model',return_value=model):
                r=call(pair,self.s,('unused','unused','fake'),path,{'v':1})
            self.assertEqual(len(r['calls']),2)
            with patch('compare_evidence_pairs_real.Model',side_effect=AssertionError('must resume')):
                self.assertEqual(call(pair,self.s,('unused','unused','fake'),path,{'v':1}),r)
            with self.assertRaises(ValueError):call(pair,self.s,('unused','unused','fake'),path,{'v':2})
            with patch('compare_evidence_pairs_real.Model',return_value=Script(['bad']*3)):
                bad=call(pair,self.s,('unused','unused','fake'),Path(t)/'bad.json',{})
            self.assertIsNone(bad['result']);self.assertEqual(bad['status'],'failed_model_or_protocol')
            self.assertEqual(len(bad['calls']),3)
        self.assertEqual(json.dumps(encode(self.s),sort_keys=True),before)

    def test_preflight_fresh_resume_hashes(self):
        import hashlib
        with tempfile.TemporaryDirectory() as t:
            root=Path(t);(root/'inputs').mkdir()
            wire=json.dumps(encode(self.s)).encode();(root/'inputs'/'s.json').write_bytes(wire)
            ref=dict(input_sha256={'s':hashlib.sha256(wire).hexdigest()},pairs=[dict(id='p',snapshot='s',evidence_ids=['e1','e2'])])
            raw=json.dumps(ref).encode();(root/'reference.json').write_bytes(raw)
            (root/'reference.sha256').write_text(hashlib.sha256(raw).hexdigest())
            a=prepare(root,'fake');b=prepare(root,'fake')
            self.assertEqual(a,b)
            with self.assertRaises(ValueError):prepare(root,'different-model')
            (root/'inputs'/'s.json').write_text('{}')
            with self.assertRaises(ValueError):prepare(root,'fake')


    def test_pair_payload_ignores_legacy_fact_membership(self):
        old=synthetic()[2][2]
        self.assertEqual(payload(old,'e1','e2'),payload(self.s,'e1','e2'))

    def test_metrics_do_not_claim_precision_with_no_predictions(self):
        from report_evidence_pairs import metrics
        ps=[dict(id='p',expected='supersedes'),dict(id='q',expected='duplicates')]
        rs={'p':dict(status='complete',result={'relation_type':'none'}),
            'q':dict(status='failed_model_or_protocol',result=None)}
        m=metrics(ps,rs)
        self.assertEqual(m['failed'],1)
        self.assertIsNone(m['per_class']['supersedes']['precision'])
        self.assertEqual(m['per_class']['supersedes']['recall'],0)
        self.assertIsNone(m['per_class']['conflicts_with']['recall'])
        self.assertEqual(m['accuracy'],0)


if __name__=='__main__':unittest.main()
