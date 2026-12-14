"""A malformed Evidence invalidates its whole reply and prevents partial commits."""
import json
import unittest
from minutes_worker import brief
from minutes_worker.runtime import Runtime, parse_evidence
from minutes_worker.store import Store
from test_brief import answer
from test_online import KEY, Script, event, extraction, page, writing


def candidate(message='m1', **fields):
    return dict(statement='采购上限为800元。', statement_type='decision_constraint',
                detail=None, source_event_ids=[message]) | fields


def reply(*items):
    return json.dumps(dict(evidences=list(items)), ensure_ascii=False)


class ExtractionProtocolTests(unittest.TestCase):
    def test_mixed_reply_rejects_every_invalid_candidate_in_either_order(self):
        invalid = [
            None, [], 'not an object', {},
            {k: v for k, v in candidate().items() if k != 'detail'},
            candidate(unexpected='field'),
            candidate(subject='采购', relation='上限', value='800元'),
            candidate(subject=None, relation=None, value=None),
            candidate(source_event_ids=None), candidate(source_event_ids='m1'),
            candidate(source_event_ids=[]), candidate(source_event_ids=[1]),
            candidate(source_event_ids=[['m1']]),
            candidate(source_event_ids=['m1', 'm1']),
            candidate(source_event_ids=['unknown']),
            candidate(source_event_ids=['m0', 'unknown']),
            candidate(statement=None), candidate(statement=' '),
            candidate(statement='字' * 501),
            candidate(statement_type=None), candidate(statement_type='unknown'),
            candidate(detail=42), candidate(detail='字' * 4001),
        ]
        for index, bad in enumerate(invalid):
            for items in ((candidate(), bad), (bad, candidate())):
                with self.subTest(case=index, invalid_first=items[0] is bad):
                    with self.assertRaises(ValueError):
                        parse_evidence(reply(*items), [event(1)], [event(0)])

    def test_valid_candidates_are_all_retained_with_sources_and_context(self):
        items = [candidate(statement='字' * 500, detail='字' * 4000,
                           source_event_ids=['m0', 'm1']), candidate('m2')]
        result = parse_evidence(reply(*items), [event(1), event(2)], [event(0)])
        self.assertEqual(len(result), 2)
        for item, parsed in zip(items, result):
            self.assertEqual({k: parsed[k] for k in item}, item)
            self.assertEqual(parsed['context_event_ids'], ['m0'])
            self.assertEqual(parsed['lane'], 'public')
        self.assertEqual([e['source_seq'] for e in result], [1, 2])

    def test_legitimate_empty_reply_is_accepted(self):
        self.assertEqual(parse_evidence(reply(), [event(1)], []), [])


class ExtractionAtomicityTests(unittest.TestCase):
    def make(self, replies):
        store = Store(':memory:')
        self.addCleanup(store.db.close)
        model = Script(replies)
        return store, Runtime(store, model, sleep=lambda _: None), model

    def test_mixed_reply_retries_whole_reply_before_committing(self):
        mixed = reply(candidate(), candidate('m2', subject='采购', relation='上限', value='800元'))
        corrected = reply(candidate(), candidate('m2'))
        store, runtime, model = self.make([mixed, corrected])
        store.ingest(page([event(1), event(2)]))
        checkpoints = []
        runtime.retry_args = {'sleep': lambda _: checkpoints.append(store.response(KEY))}
        self.assertTrue(runtime.step(KEY))
        self.assertEqual(len(checkpoints), 1)
        self.assertEqual(checkpoints[0]['extracted_through_seq'], 0)
        self.assertEqual(checkpoints[0]['evidence_count'], 0)
        self.assertEqual(model.calls[0], model.calls[1])
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(store.row(KEY)['extracted'], 2)
        self.assertEqual([e['source_event_ids'] for e in store.evidence(KEY)], [['m1'], ['m2']])

    def test_exhaustion_preserves_previous_evidence_document_and_checkpoints(self):
        mixed = reply(candidate('m2'), candidate('unknown'))
        store, runtime, model = self.make([extraction(), writing('已有纪要。')] + [mixed] * 3)
        store.ingest(page([event(1)]))
        self.assertTrue(runtime.step(KEY))
        self.assertTrue(runtime.step(KEY))
        before = store.row(KEY)
        evidence = store.evidence(KEY)
        later = page([event(2), event(3)], after=1)
        store.ingest(later)
        self.assertFalse(runtime.step(KEY))
        after = store.row(KEY)
        self.assertEqual(after['status'], 'retry_wait')
        self.assertEqual(after['observed'], 3)
        for field in ('extracted', 'rendered', 'written', 'revision', 'document'):
            self.assertEqual(after[field], before[field], field)
        self.assertEqual(store.evidence(KEY), evidence)
        self.assertEqual(len(model.calls), 5)
        store.ingest(later)
        self.assertFalse(runtime.step(KEY))
        self.assertEqual(len(model.calls), 5, 'Ordinary ingestion must not bypass retry backoff')

    def test_failure_in_later_lane_does_not_commit_earlier_lane(self):
        mixed = reply(candidate('m2'), candidate('unknown'))
        store, runtime, model = self.make([extraction()] + [mixed] * 3)
        store.ingest(page([event(1), event(2, lane='private')]))
        self.assertFalse(runtime.step(KEY))
        self.assertEqual(len(model.calls), 4)
        self.assertEqual(store.evidence(KEY), [])
        row = store.row(KEY)
        self.assertEqual((row['extracted'], row['rendered'], row['written']), (0, 0, 0))
        self.assertEqual(row['status'], 'retry_wait')

    def test_brief_extraction_retries_mixed_reply_without_publishing_partial(self):
        mixed = reply(candidate(), candidate('unknown'))
        corrected = reply(candidate(), candidate('m2'))
        store, runtime, model = self.make([mixed, corrected, answer()])
        brief.prepare(store, dict(view_key=KEY, bot_id='new-bot', cutoff_seq=2))
        store.ingest(page([event(1), event(2)], completed=True))
        self.assertTrue(runtime.step(KEY))
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(brief.read(store, KEY)['status'], 'pending')
        self.assertEqual(len(store.evidence(KEY)), 2)
        self.assertFalse(runtime.step(KEY))
        result = brief.read(store, KEY)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['evidence_count'], 2)
        self.assertEqual(result['references'], {'S1': ['m1'], 'S2': ['m2']})
        self.assertEqual(store.row(KEY)['written'], 0)
        self.assertEqual(len(model.calls), 3)

    def test_brief_extraction_exhaustion_does_not_publish_or_advance(self):
        mixed = reply(candidate(), candidate('unknown'))
        store, runtime, model = self.make([mixed] * 3)
        brief.prepare(store, dict(view_key=KEY, bot_id='new-bot', cutoff_seq=2))
        store.ingest(page([event(1), event(2)], completed=True))
        self.assertFalse(runtime.step(KEY))
        self.assertEqual(len(model.calls), 3)
        self.assertEqual(store.evidence(KEY), [])
        self.assertEqual(store.row(KEY)['extracted'], 0)
        result = brief.read(store, KEY)
        self.assertEqual(result['status'], 'pending')
        self.assertEqual(store.row(KEY)['status'], 'retry_wait')
        self.assertEqual(result['matters'], [])
        self.assertEqual(result['markdown'], '')


if __name__ == '__main__':
    unittest.main()
