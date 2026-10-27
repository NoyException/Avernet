"""Item-version conformance: no graph or global-active mutations."""
from dataclasses import replace, asdict
import json
import unittest
from minutes_worker.constraint_items import ItemLedger, ItemVersion, Claim, project, visible_versions, retrieve, validate
from minutes_worker.constraint_item_updates import payload, parse, messages
from minutes_worker.model import retry
from helpers import snapshot
from test_online import Script


def version(item,subject,basis,claims):
    return dict(item_id=item,subject=subject,basis=list(basis),claims=[dict(text=t,basis=list(ids)) for t,ids in claims])


def apply(g,s,new,updates=()):
    return parse(g,s,tuple(new),json.dumps(dict(versions=list(updates))))


class ItemVersionTest(unittest.TestCase):
    def setUp(self):
        self.s=snapshot(['采购上限800元，必须含税。','私下上限改为900元。','公开上限统一1000元。'])
        self.g=apply(ItemLedger(self.s.session_id,0),self.s,['e1'],[
            version('new','采购上限',['e1'],[('采购上限800元',['e1'])]),
            version('new','含税要求',['e1'],[('采购必须含税',['e1'])])])

    def test_partial_item_update_and_immutability(self):
        g=apply(self.g,self.s,['e2'],[version('c1','采购上限',['e2'],[('采购上限900元',['e2'])])])
        self.assertEqual({v.claims[0].text for v in project(g,self.s)},{'采购上限900元','采购必须含税'})
        self.assertEqual(len(self.g.versions),2)
        self.assertNotIn('replaces',json.dumps(asdict(g)))

    def test_public_latest_needs_no_private_ancestor_or_root_visibility(self):
        g=apply(self.g,self.s,['e2'],[version('c1','采购上限',['e2'],[('采购上限900元',['e2'])])])
        g=apply(g,self.s,['e3'],[version('c1','采购上限',['e3'],[('采购上限1000元',['e3'])])])
        public=replace(self.s,authorized_event_ids=frozenset({'m1','m3'}))
        self.assertEqual(project(g,public)[0].claims[0].text,'采购上限1000元')
        child_only=replace(self.s,authorized_event_ids=frozenset({'m3'}))
        self.assertEqual([v.claims[0].text for v in project(g,child_only)],['采购上限1000元'])
        self.assertNotIn('900',json.dumps([asdict(v) for v in visible_versions(g,public)],ensure_ascii=False))

    def test_private_update_invisible_and_historical_cutoff(self):
        g=apply(self.g,self.s,['e2'],[version('c1','采购上限',['e2'],[('采购上限900元',['e2'])])])
        public=replace(self.s,authorized_event_ids=frozenset({'m1'}))
        past=replace(self.s,cutoff_seq=1,processed_through_seq=1)
        self.assertEqual(project(g,public)[0].claims[0].text,'采购上限800元')
        self.assertEqual(project(g,past)[0].claims[0].text,'采购上限800元')

    def test_conflict_filters_each_claim_without_leaking_other_side(self):
        g=apply(self.g,self.s,['e2'],[version('c1','采购上限',['e2'],[
            ('甲要求800元',['e1']),('乙要求900元',['e2'])])])
        full=retrieve(g,self.s,'采购',3000)
        self.assertIn('尚未统一',full['rendered_context']);self.assertIn('800',full['rendered_context']);self.assertIn('900',full['rendered_context'])
        side=replace(self.s,authorized_event_ids=frozenset({'m2'}))
        one=retrieve(g,side,'采购',3000)
        self.assertIn('900',one['rendered_context']);self.assertNotIn('800',one['rendered_context'])
        self.assertNotIn('尚未统一',one['rendered_context'])

    def test_visible_old_claim_does_not_hide_new_public_claim(self):
        # e2 private; e3 public creates a conflict version whose claims are independently sourced.
        g=apply(self.g,self.s,['e2'],[version('c1','采购上限',['e2'],[('甲要求900元',['e2'])])])
        g=apply(g,self.s,['e3'],[version('c1','采购上限',['e3'],[
            ('甲要求900元',['e2']),('乙要求1000元',['e3'])])])
        public=replace(self.s,authorized_event_ids=frozenset({'m1','m3'}))
        self.assertEqual([c.text for c in project(g,public)[0].claims],['乙要求1000元'])

    def test_explicit_resolution_is_new_complete_state(self):
        g=apply(self.g,self.s,['e2'],[version('c1','采购上限',['e2'],[('甲800',['e1']),('乙900',['e2'])])])
        g=apply(g,self.s,['e3'],[version('c1','采购上限',['e3'],[('统一1000',['e3'])])])
        self.assertEqual([c.text for c in project(g,self.s)[0].claims],['统一1000'])

    def test_visible_withdrawal_does_not_fall_back(self):
        g=apply(self.g,self.s,['e2'],[version('c1','采购上限',['e2'],[])])
        self.assertEqual(project(g,self.s)[0].claims,())
        self.assertNotIn('800',retrieve(g,self.s,'采购')['rendered_context'])
        public=replace(self.s,authorized_event_ids=frozenset({'m1'}))
        self.assertEqual(project(g,public)[0].claims[0].text,'采购上限800元')

    def test_hidden_positive_is_not_a_withdrawal(self):
        g=apply(self.g,self.s,['e2','e3'],[version('c1','采购上限',['e3'],[('秘密推导1000',['e2','e3'])])])
        public=replace(self.s,authorized_event_ids=frozenset({'m1','m3'}))
        self.assertEqual(project(g,public)[0].claims[0].text,'采购上限800元')

    def test_private_context_and_future_dependencies(self):
        es=(*self.s.evidence[:2],replace(self.s.evidence[2],context_event_ids=('m2',)))
        s=replace(self.s,evidence=es)
        g=apply(self.g,s,['e2','e3'],[version('c1','采购上限',['e3'],[('1000元',['e3'])])])
        self.assertEqual(project(g,replace(s,authorized_event_ids=frozenset({'m1','m3'})))[0].claims[0].text,'采购上限800元')
        future=replace(self.s,evidence=(replace(self.s.evidence[0],context_event_ids=('m2',)),*self.s.evidence[1:]))
        with self.assertRaises(ValueError):payload(ItemLedger(self.s.session_id,0),future,('e1',))

    def test_batch_scope_unknown_duplicate_and_empty_protocol(self):
        with self.assertRaises(ValueError):payload(self.g,self.s,('e3',))
        with self.assertRaises(ValueError):payload(replace(self.g,session_id='foreign'),self.s,('e2',))
        bad=[version('missing','x',['e2'],[('x',['e2'])]),version('c1','x',['e1'],[('x',['e1'])]),
             version('c1','x',['e2'],[('x',['missing'])]),version('new','x',['e2'],[])]
        for v in bad:
            with self.subTest(v=v),self.assertRaises(ValueError):apply(self.g,self.s,['e2'],[v])
        v=version('c1','x',['e2'],[('x',['e2'])])
        with self.assertRaises(ValueError):apply(self.g,self.s,['e2'],[v,v])
        with self.assertRaises(ValueError):parse(self.g,self.s,('e2',),'{}')

    def test_same_source_ties_rejected_not_arbitrarily_ranked(self):
        duplicate=replace(self.g.versions[0],version_id='other')
        with self.assertRaises(ValueError):validate(replace(self.g,versions=(*self.g.versions,duplicate)),self.s)

    def test_conflict_is_whole_budget_unit(self):
        g=apply(self.g,self.s,['e2','e3'],[version('c1','采购上限',['e3'],[
            ('甲要求800元'+'甲'*50,['e1']),('乙要求900元'+'乙'*50,['e2'])])])
        r=retrieve(g,self.s,'采购',120)
        self.assertEqual(r['status'],'incomplete');self.assertNotIn('c1',[v.item_id for v in r['versions']])
        self.assertNotIn('800',r['rendered_context']);self.assertNotIn('900',r['rendered_context'])
        self.assertEqual(retrieve(g,self.s,'采购',1)['rendered_context'],'')

    def test_noop_and_finite_protocol_retry(self):
        fake=Script(['bad','{"versions":[]}'])
        g=retry(fake,messages(self.g,self.s,('e2',)),lambda t:parse(self.g,self.s,('e2',),t),sleep=lambda _:None)
        self.assertEqual(g.versions,self.g.versions);self.assertEqual(g.through_seq,2)
        self.assertEqual(len(fake.calls),2)


if __name__=='__main__':unittest.main()
