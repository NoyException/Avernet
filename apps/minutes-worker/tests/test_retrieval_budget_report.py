"""Reporting must not silently improve or fill in semantic evaluation."""
from copy import deepcopy
import unittest

from report_retrieval_budget import counts, pre, validate_reviews


def fixture():
    gold = {'cases': {'case': {'points': [{'id': 'p1'}]}}}
    snapshots = {('case', grain): {'evidence': [{'evidence_id': 'e1'}]}
                 for grain in ('atomic', 'matter')}
    reviews = {'entries': []}
    for grain in ('atomic', 'matter'):
        cell = {'grade': 'unassessed', 'note': 'Not reviewed'}
        reviews['entries'].append(dict(case='case', grain=grain, point_id='p1',
            corpus_evidence_ids=['e1'], evidence=deepcopy(cell),
            policies={p: {layer: deepcopy(cell) for layer in ('memory', 'answer')}
                      for p in ('five', 'chars')}))
    return gold, reviews, snapshots


class BudgetReportTests(unittest.TestCase):
    def test_unassessed_and_partial_never_become_pass(self):
        result = counts(['pass', 'partial', 'unassessed'])
        self.assertEqual(result['pass'], 1)
        self.assertEqual(result['unassessed'], 1)
        with self.assertRaises(ValueError):
            counts(['looks_good'])

    def test_missing_and_duplicate_manual_rows_rejected(self):
        gold, reviews, snapshots = fixture()
        self.assertEqual(len(validate_reviews(gold, reviews, snapshots)), 2)
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            validate_reviews(gold, {'entries': reviews['entries'] * 2}, snapshots)
        with self.assertRaisesRegex(ValueError, 'Missing manual'):
            validate_reviews(gold, {'entries': reviews['entries'][:1]}, snapshots)

    def test_missing_layer_and_foreign_pointer_rejected(self):
        gold, reviews, snapshots = fixture()
        del reviews['entries'][0]['policies']['chars']['answer']
        with self.assertRaisesRegex(ValueError, 'Missing layer'):
            validate_reviews(gold, reviews, snapshots)
        gold, reviews, snapshots = fixture()
        reviews['entries'][0]['corpus_evidence_ids'] = ['secret-other-session']
        with self.assertRaisesRegex(ValueError, 'outside corpus'):
            validate_reviews(gold, reviews, snapshots)

    def test_html_escapes_raw_messages_and_model_answers(self):
        text = pre('<script>alert("injected")</script>')
        self.assertNotIn('<script>', text)
        self.assertIn('&lt;script&gt;', text)
