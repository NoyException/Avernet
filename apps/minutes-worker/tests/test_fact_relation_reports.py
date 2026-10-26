"""Semantic reporting never fills unreviewed predictions with pass."""
import unittest
import json

from minutes_worker.fact_relations import encode_candidate, parse_merges
from report_fact_relations import validate_reviews, summarize, pre
from test_fact_relations import base


def fixture():
    s=base();m=parse_merges(s,'{"equivalent_sets":[["e1","e2"]]}')
    run=dict(name='fixture-atomic',merge=dict(status='complete',result=encode_candidate(m,()),calls=[{}]),
             relation_single=dict(status='complete',result=encode_candidate(s,()),calls=[{}]),
             relation_merged=dict(status='complete',result=encode_candidate(m,()),calls=[{}]))
    review=dict(streams={'fixture-atomic':dict(merge_pairs=[dict(evidence_ids=['e1','e2'],grade='pass',note='Both complete members equal')],
                                                  relation_single=[],relation_merged=[])})
    return json.loads(json.dumps(run)),review


class FoundationReportTests(unittest.TestCase):
    def test_all_predicted_pairs_require_explicit_review(self):
        run,review=fixture();validate_reviews([run],review)
        review['streams'][run['name']]['merge_pairs']=[]
        with self.assertRaisesRegex(ValueError,'Missing predicted'):validate_reviews([run],review)

    def test_unknown_grade_and_missing_edge_review_rejected(self):
        run,review=fixture();review['streams'][run['name']]['merge_pairs'][0]['grade']='looks_safe'
        with self.assertRaises(ValueError):validate_reviews([run],review)
        run,review=fixture();review['streams'][run['name']]['relation_single']=[dict(index=0,grade='pass',note='invented')]
        with self.assertRaisesRegex(ValueError,'Missing/duplicate'):validate_reviews([run],review)

    def test_selected_anchor_recall_does_not_turn_wrong_merge_into_hit(self):
        run,review=fixture();ref=dict(items=[dict(case='fixture',grain='atomic',pairs=[dict(evidence_ids=['e1','e2'],expected='equivalent')],relation_anchors=[])])
        result=summarize(ref,[run],review)['groups']['atomic']
        self.assertEqual(result['anchor_positive_hit'],1)
        self.assertEqual(result['facts_before'],3);self.assertEqual(result['facts_after'],2)
        review['streams'][run['name']]['merge_pairs'][0]['grade']='wrong'
        result=summarize(ref,[run],review)['groups']['atomic']
        self.assertEqual(result['anchor_positive_hit'],0)

    def test_html_escapes_original_and_model_content(self):
        self.assertNotIn('<script>',pre('<script>danger</script>'))
        self.assertIn('&lt;script&gt;',pre('<script>danger</script>'))
