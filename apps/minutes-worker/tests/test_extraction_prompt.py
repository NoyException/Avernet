"""The sole generic example obeys the strict Evidence contract."""
import json
import unittest

from minutes_worker import reference
from minutes_worker.runtime import parse_evidence


class ExtractionPromptTests(unittest.TestCase):
    def example(self):
        text = reference.SYSTEM.split('Example input:',1)[1]
        source, output = text.split('Example output:',1)
        source = json.loads(source)
        # Production validation needs only identity, order and the trusted lane.
        events = {}
        for seq,item in enumerate(source['HISTORY']+source['NEW'],1):
            events[item['event_id']] = dict(item,seq=seq,lane='public')
        result = json.loads(output.split('End example.',1)[0])
        return source,events,result

    def test_generic_example_is_accepted_by_the_strict_parser(self):
        source,events,result = self.example()
        focus = [events[e['event_id']] for e in source['NEW']]
        refs = [events[e['event_id']] for e in source['HISTORY']]
        parsed = parse_evidence(json.dumps(result),focus,refs)
        self.assertEqual(len(parsed),5)
        self.assertEqual([e['source_event_ids'] for e in parsed],[['n1','h1'],['n1','h1'],['n2','h1'],['n2','h1'],['n2','h1']])
        self.assertEqual([e['statement_type'] for e in parsed],['decision_constraint','decision_constraint','state','state','state'])
        self.assertEqual([e['source_seq'] for e in parsed],[3,3,4,4,4])

    def test_example_distinguishes_new_acts_from_context_and_preserves_pending_acceptance(self):
        _,_,result = self.example()
        items = result['evidences']
        self.assertIn('批准',items[0]['statement'])
        self.assertTrue(all(set(e) == {'statement', 'detail', 'statement_type', 'source_event_ids'} for e in items))
        self.assertIn('8套',items[0]['statement'])
        self.assertIn('周四前',items[1]['statement'])
        self.assertIn('负责蓝色方案交付',items[2]['statement'])
        self.assertIn('尚未验收',items[4]['statement'])
        self.assertIn('丙报告蓝色方案8套已交付',items[3]['statement'])
        self.assertFalse(any('h2' in e['source_event_ids'] for e in items))
        self.assertTrue(all(set(e['source_event_ids']) & {'n1','n2'} for e in items))


if __name__ == '__main__':
    unittest.main()
