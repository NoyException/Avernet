"""Well-formed HISTORY-only candidates warn; all other reply/commit failures stay fatal."""
import logging
import unittest

from minutes_worker import brief
from minutes_worker.runtime import Runtime, parse_evidence
from minutes_worker.store import Store
from test_extraction_atomicity import candidate, reply
from test_online import KEY, Script, event, extraction, page, writing

LOGGER = 'minutes_worker.runtime'


class HistoryOnlyProtocolTests(unittest.TestCase):
    def test_mixed_reply_discards_history_only_and_preserves_new_candidates_in_order(self):
        items = [candidate('m2'), candidate('m0'), candidate(source_event_ids=['m0', 'm1']), candidate('m0')]
        with self.assertLogs(LOGGER, level='WARNING') as logs:
            parsed = parse_evidence(reply(*items), [event(1), event(2)], [event(0)])
        self.assertEqual([e['source_event_ids'] for e in parsed], [['m2'], ['m0', 'm1']])
        self.assertEqual([e['source_seq'] for e in parsed], [2, 1])
        self.assertTrue(all(e['context_event_ids'] == ['m0'] for e in parsed))
        self.assertEqual(len(logs.records), 1, 'Aggregate warnings per validated reply')
        record = logs.records[0]
        self.assertEqual(record.levelno, logging.WARNING)
        self.assertEqual(record.event, 'extraction_history_only_discarded')
        self.assertEqual((record.discarded_count, record.retained_count), (2, 2))

    def test_all_history_candidates_return_empty_with_warning_without_logging_content_or_ids(self):
        history = event(0) | dict(event_id='sensitive-source-id')
        item = candidate('sensitive-source-id', statement='private-statement', detail='private-detail')
        with self.assertLogs(LOGGER, level='WARNING') as logs:
            self.assertEqual(parse_evidence(reply(item, item), [event(1)], [history]), [])
        self.assertEqual(len(logs.records), 1)
        record = logs.records[0]
        self.assertEqual((record.discarded_count, record.retained_count), (2, 0))
        for sensitive in (item['statement'], item['detail'], history['event_id']):
            self.assertNotIn(sensitive, str(record.__dict__))

    def test_malformed_history_only_candidates_still_reject_whole_reply_without_warning(self):
        invalid = [
            candidate('m0', unexpected=True),
            {k: v for k, v in candidate('m0').items() if k != 'detail'},
            candidate(source_event_ids=['m0', 'm0']),
            candidate(source_event_ids=['m0', 'unknown']),
            candidate(source_event_ids=['m0', 1]),
            candidate('m0', statement=None), candidate('m0', statement=' '),
            candidate('m0', statement='字' * 501),
            candidate('m0', statement_type='unknown'), candidate('m0', statement_type=None),
            candidate('m0', detail=42), candidate('m0', detail='字' * 4001),
        ]
        for bad in invalid:
            for items in ((candidate('m0'), candidate(), bad), (bad, candidate('m0'), candidate())):
                with self.subTest(bad=bad, invalid_first=items[0] is bad):
                    with self.assertNoLogs(LOGGER, level='WARNING'), self.assertRaises(ValueError):
                        parse_evidence(reply(*items), [event(1)], [event(0)])

    def test_unprovided_history_is_fatal_not_discardable(self):
        with self.assertNoLogs(LOGGER, level='WARNING'), self.assertRaises(ValueError):
            parse_evidence(reply(candidate('m0')), [event(1)], [])

    def test_normal_and_explicit_empty_replies_do_not_warn(self):
        with self.assertNoLogs(LOGGER, level='WARNING'):
            self.assertEqual(parse_evidence(reply(), [event(1)], [event(0)]), [])
            self.assertEqual(len(parse_evidence(reply(candidate()), [event(1)], [event(0)])), 1)


class HistoryOnlyRuntimeTests(unittest.TestCase):
    def make(self, replies):
        store = Store(':memory:')
        self.addCleanup(store.db.close)
        model = Script(replies)
        return store, Runtime(store, model, sleep=lambda _: None), model

    def test_human_minutes_continue_without_retry_and_keep_previous_document(self):
        mixed = reply(candidate('m1'), candidate('m2'))
        store, runtime, model = self.make([extraction(), writing('已有纪要。'), mixed, writing('已有纪要。新增进展。', 1, 2)])
        store.ingest(page([event(1)]))
        self.assertTrue(runtime.step(KEY)); self.assertTrue(runtime.step(KEY))
        before = store.response(KEY)
        store.ingest(page([event(2), event(3)], after=1, completed=True))
        with self.assertLogs(LOGGER, level='WARNING'):
            self.assertTrue(runtime.step(KEY))
        self.assertEqual(len(model.calls), 3, 'No extraction retry for discardable candidates')
        self.assertEqual(store.row(KEY)['extracted'], 3)
        self.assertEqual(store.row(KEY)['status'], 'writing')
        self.assertEqual(store.response(KEY)['editable_markdown'], before['editable_markdown'])
        self.assertEqual([e['source_event_ids'] for e in store.evidence(KEY)], [['m1'], ['m2']])
        self.assertTrue(runtime.step(KEY))
        self.assertFalse(runtime.step(KEY))
        result = store.response(KEY)
        self.assertEqual(result['status'], 'complete')
        self.assertEqual((result['extracted_through_seq'], result['rendered_through_seq']), (3, 3))
        self.assertIn('新增进展', result['fixed_markdown'])
        self.assertEqual(len(model.calls), 4, 'Completion does not call the model')

    def test_third_attempt_can_discard_history_and_commit_after_two_protocol_failures(self):
        mixed = reply(candidate('m1'), candidate('m2'))
        store, runtime, model = self.make([reply(), 'not JSON', 'not JSON', mixed])
        store.ingest(page([event(1)])); self.assertTrue(runtime.step(KEY))
        store.ingest(page([event(2)], after=1))
        checkpoints = []
        runtime.retry_args = {'sleep': lambda _: checkpoints.append(store.row(KEY)['extracted'])}
        with self.assertLogs(LOGGER, level='WARNING') as logs:
            self.assertTrue(runtime.step(KEY))
        self.assertEqual(checkpoints, [1, 1], 'Failed attempts must not advance the checkpoint')
        self.assertEqual(len(logs.records), 1)
        self.assertEqual(len(model.calls), 4)
        self.assertEqual(store.row(KEY)['extracted'], 2)
        self.assertEqual(store.row(KEY)['status'], 'writing')
        self.assertEqual([e['source_event_ids'] for e in store.evidence(KEY)], [['m2']])

    def test_all_history_reply_advances_and_completes_without_writer_call(self):
        store, runtime, model = self.make([reply(), reply(candidate('m1'))])
        store.ingest(page([event(1)])); self.assertTrue(runtime.step(KEY))
        store.ingest(page([event(2)], after=1, completed=True))
        with self.assertLogs(LOGGER, level='WARNING') as logs:
            self.assertTrue(runtime.step(KEY))
        self.assertEqual(logs.records[0].retained_count, 0)
        self.assertEqual(store.row(KEY)['extracted'], 2)
        self.assertFalse(runtime.step(KEY))
        result = store.response(KEY)
        self.assertEqual(result['status'], 'complete')
        self.assertEqual((result['extracted_through_seq'], result['rendered_through_seq']), (2, 2))
        self.assertEqual(result['evidence_count'], 0)
        self.assertEqual(len(model.calls), 2)

    def test_fatal_candidate_still_prevents_commit_after_discardable_candidate(self):
        mixed = reply(candidate('m1'), candidate('m2'), candidate('unknown'))
        store, runtime, model = self.make([reply()] + [mixed] * 3)
        store.ingest(page([event(1)])); self.assertTrue(runtime.step(KEY))
        store.ingest(page([event(2)], after=1))
        with self.assertNoLogs(LOGGER, level='WARNING'):
            self.assertFalse(runtime.step(KEY))
        self.assertEqual(store.evidence(KEY), [])
        self.assertEqual(store.row(KEY)['extracted'], 1)
        self.assertEqual(store.row(KEY)['status'], 'retry_wait')
        self.assertEqual(len(model.calls), 4)

    def test_discardable_candidate_does_not_mask_atomic_persistence_failure(self):
        mixed = reply(candidate('m1'), candidate('m2'), candidate('m3'))
        store, runtime, model = self.make([reply(), mixed])
        store.ingest(page([event(1)])); self.assertTrue(runtime.step(KEY))
        store.ingest(page([event(2), event(3)], after=1))
        store.db.execute("CREATE TRIGGER fail_evidence BEFORE INSERT ON evidence WHEN NEW.ordinal=2 "
                         "BEGIN SELECT RAISE(ABORT,'synthetic write failure'); END")
        with self.assertLogs(LOGGER, level='WARNING'):
            self.assertFalse(runtime.step(KEY))
        self.assertEqual(store.evidence(KEY), [], 'First insert must roll back with the second')
        self.assertEqual(store.row(KEY)['extracted'], 1)
        self.assertEqual(store.row(KEY)['status'], 'retry_wait')
        self.assertEqual(len(model.calls), 2, 'Database failures must not cause model retries')

    def test_brief_uses_same_tolerance_and_keeps_only_new_supported_sources(self):
        from test_brief import answer
        mixed = reply(candidate('m1'), candidate('m2'))
        store, runtime, model = self.make([reply(), mixed, answer()])
        brief.prepare(store, dict(view_key=KEY, bot_id='new-bot', cutoff_seq=3))
        first = page([event(1)]); first['head_seq'] = 3
        store.ingest(first); self.assertTrue(runtime.step(KEY))
        store.ingest(page([event(2), event(3)], after=1, completed=True))
        with self.assertLogs(LOGGER, level='WARNING'):
            self.assertTrue(runtime.step(KEY))
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(store.row(KEY)['extracted'], 3)
        self.assertEqual(brief.read(store, KEY)['status'], 'pending')
        self.assertFalse(runtime.step(KEY))
        result = brief.read(store, KEY)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['evidence_count'], 1)
        self.assertEqual(result['references'], {'S1': ['m2']})
        self.assertEqual(len(model.calls), 3)
        self.assertEqual(store.row(KEY)['written'], 0, 'No human writer for Bot summaries')


if __name__ == '__main__':
    unittest.main()
