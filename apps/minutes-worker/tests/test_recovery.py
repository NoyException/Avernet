"""Durable retries preserve checkpoint atomicity, privacy, visibility and restartability."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from minutes_worker import brief, recovery, writer
from minutes_worker.errors import ModelRetryError
from minutes_worker.model import retry
from minutes_worker.prompts import Message
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store
from test_brief import answer
from test_online import KEY, Script, event, extraction, page, writing
from writer_helpers import RollingModel, evidence, seed


class Clock:
    def __init__(self): self.now = 1000.0
    def __call__(self): return self.now
    def advance(self, seconds): self.now += seconds


class RecoveryTests(unittest.TestCase):
    def make(self, replies):
        store = Store(':memory:'); self.addCleanup(store.db.close)
        model, clock = Script(replies), Clock()
        return store, Runtime(store, model, sleep=lambda _: None, clock=clock), model, clock

    def state(self, store):
        return dict(store.db.execute('SELECT * FROM retry_state WHERE view_key=?', (KEY,)).fetchone())

    def test_extraction_exhaustion_recovers_automatically_after_due_time(self):
        store, runtime, model, clock = self.make(['bad'] * 3 + [extraction(), writing('已恢复。')])
        store.ingest(page([event(1)], completed=True))
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            self.assertFalse(runtime.step(KEY))
        state = self.state(store)
        self.assertEqual((state['attempts'], state['next_retry_at'], state['error_code']), (1, 1005, 'model_protocol'))
        self.assertEqual(store.row(KEY)['extracted'], 0)
        self.assertFalse(runtime.step(KEY)); self.assertEqual(len(model.calls), 3)
        store.ingest(page([event(1)], completed=True))  # New polls cannot bypass the cooldown.
        self.assertFalse(runtime.step(KEY)); self.assertEqual(len(model.calls), 3)
        clock.advance(5)
        self.assertTrue(runtime.step(KEY)); self.assertTrue(runtime.step(KEY)); self.assertFalse(runtime.step(KEY))
        self.assertEqual(store.response(KEY)['status'], 'complete')
        self.assertEqual(store.response(KEY)['evidence_count'], 1)
        self.assertEqual(store.row(KEY)['extracted'], 1)
        self.assertEqual(store.db.execute('SELECT COUNT(*) FROM retry_state').fetchone()[0], 0)
        self.assertEqual(len(model.calls), 5)

    def test_retries_back_off_cap_without_a_terminal_attempt_limit(self):
        store, runtime, model, clock = self.make(['bad'] * 30 + [extraction()])
        store.ingest(page([event(1)]))
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            for attempts, delay in enumerate([5, 10, 20, 40, 80, 160, 300, 300, 300, 300], 1):
                self.assertFalse(runtime.step(KEY))
                self.assertEqual(self.state(store)['attempts'], attempts)
                self.assertEqual(self.state(store)['next_retry_at'], clock() + delay)
                self.assertFalse(runtime.step(KEY))
                clock.advance(delay)
        self.assertTrue(runtime.step(KEY))
        self.assertEqual(len(model.calls), 31)
        self.assertEqual(store.row(KEY)['extracted'], 1)

    def test_transport_errors_do_not_expose_provider_exception_text(self):
        error_text = 'sensitive-provider-body-and-key'
        store, runtime, _, _ = self.make([TimeoutError(error_text)] * 3)
        store.ingest(page([event(1)]))
        with self.assertLogs('minutes_worker.recovery', level='ERROR') as logs:
            self.assertFalse(runtime.step(KEY))
        self.assertNotIn(error_text, str(logs.records[0].__dict__))
        state = self.state(store)
        self.assertEqual((state['error_code'], state['error_type']), ('model_transport', 'TimeoutError'))
        self.assertNotIn(error_text, str(state))

    def test_deferred_writer_retains_document_and_does_not_reextract(self):
        store, runtime, model, clock = self.make([extraction(), writing('已有正文。'), extraction('m2')] + ['bad'] * 3 + [writing('已有正文。恢复后的新进展。', 1, 2)])
        store.ingest(page([event(1)])); self.assertTrue(runtime.step(KEY)); self.assertTrue(runtime.step(KEY))
        before = store.response(KEY)
        store.ingest(page([event(2)], after=1, completed=True)); self.assertTrue(runtime.step(KEY))
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            self.assertFalse(runtime.step(KEY))
        waiting = store.response(KEY)
        for field in ('fixed_markdown', 'editable_markdown', 'revision', 'rendered_through_seq'):
            self.assertEqual(waiting[field], before[field])
        self.assertEqual(self.state(store)['stage'], 'writer')
        clock.advance(5); self.assertTrue(runtime.step(KEY)); self.assertFalse(runtime.step(KEY))
        self.assertIn('恢复后的新进展', store.response(KEY)['fixed_markdown'])
        self.assertEqual(len(model.calls), 7)
        self.assertEqual(len(store.evidence(KEY)), 2)

    def test_retry_state_and_original_checkpoints_survive_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'state.sqlite')
            clock, store = Clock(), Store(path)
            store.ingest(page([event(1)]))
            with self.assertLogs('minutes_worker.recovery', level='ERROR'):
                Runtime(store, Script(['bad'] * 3), sleep=lambda _: None, clock=clock).step(KEY)
            before = self.state(store); store.db.close()
            store = Store(path); self.addCleanup(store.db.close)
            self.assertEqual(self.state(store), before)
            model = Script([extraction()]); runtime = Runtime(store, model, clock=clock)
            self.assertFalse(runtime.step(KEY)); self.assertEqual(len(model.calls), 0)
            clock.advance(5); self.assertTrue(runtime.step(KEY))
            self.assertEqual(store.row(KEY)['extracted'], 1)

    def test_extraction_write_failure_recovers_atomically_after_storage_is_fixed(self):
        store, runtime, model, clock = self.make([extraction(), extraction()])
        store.ingest(page([event(1)]))
        store.db.execute("CREATE TRIGGER fail_checkpoint BEFORE UPDATE OF extracted ON views BEGIN SELECT RAISE(ABORT,'synthetic write failure'); END")
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            self.assertFalse(runtime.step(KEY))
        self.assertEqual(store.row(KEY)['extracted'], 0)
        self.assertEqual(store.evidence(KEY), [])
        self.assertEqual(self.state(store)['error_code'], 'persistence')
        store.db.execute('DROP TRIGGER fail_checkpoint'); store.db.commit()
        clock.advance(5); self.assertTrue(runtime.step(KEY))
        self.assertEqual(len(store.evidence(KEY)), 1)
        self.assertEqual(len(model.calls), 2)

    def test_failure_to_clear_retry_metadata_rolls_back_the_successful_stage(self):
        store, runtime, model, clock = self.make(['bad'] * 3 + [extraction(), extraction()])
        store.ingest(page([event(1)]))
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            runtime.step(KEY)
        store.db.execute("CREATE TRIGGER fail_clear BEFORE DELETE ON retry_state BEGIN SELECT RAISE(ABORT,'synthetic metadata failure'); END")
        clock.advance(5)
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            self.assertFalse(runtime.step(KEY))
        self.assertEqual(store.evidence(KEY), [])
        self.assertEqual(store.row(KEY)['extracted'], 0)
        self.assertEqual(self.state(store)['attempts'], 2)
        store.db.execute('DROP TRIGGER fail_clear'); store.db.commit()
        clock.advance(10); self.assertTrue(runtime.step(KEY))
        self.assertEqual(len(store.evidence(KEY)), 1)

    def test_flush_write_failure_recovers_without_model_calls_or_duplicate_archive(self):
        store = Store(':memory:'); self.addCleanup(store.db.close)
        seed(store, [evidence(i) for i in range(1, 5)])
        model, clock = RollingModel(), Clock()
        runtime = Runtime(store, model, clock=clock)
        self.assertTrue(runtime.step(KEY)); self.assertTrue(runtime.step(KEY))
        store.ingest(page([], after=4, completed=True)); before = store.response(KEY)
        store.db.execute("CREATE TRIGGER fail_flush BEFORE INSERT ON fixed_sections BEGIN SELECT RAISE(ABORT,'synthetic flush failure'); END")
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            self.assertFalse(runtime.step(KEY))
        self.assertEqual(store.response(KEY)['editable_markdown'], before['editable_markdown'])
        store.db.execute('DROP TRIGGER fail_flush'); store.db.commit()
        clock.advance(5); self.assertFalse(runtime.step(KEY))
        final = store.response(KEY)
        self.assertEqual(final['status'], 'complete')
        self.assertEqual(final['fixed_markdown'], before['fixed_markdown'] + before['editable_markdown'])
        self.assertEqual(model.calls, 2)
        self.assertFalse(runtime.step(KEY)); self.assertEqual(store.response(KEY), final)

    def test_queue_ack_failure_rolls_back_final_flush_without_duplicating_fixed_text(self):
        store = Store(':memory:'); self.addCleanup(store.db.close)
        seed(store, [evidence(i) for i in range(1, 5)])
        model, clock = RollingModel(), Clock()
        runtime = Runtime(store, model, clock=clock)
        runtime.step(KEY); runtime.step(KEY)
        store.ingest(page([], after=4, completed=True)); before = store.response(KEY)
        store.db.execute("CREATE TRIGGER fail_ack BEFORE DELETE ON work_queue BEGIN SELECT RAISE(ABORT,'synthetic ack failure'); END")
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            self.assertFalse(runtime.step(KEY))
        waiting = store.response(KEY)
        for field in ('revision', 'fixed_markdown', 'editable_markdown'):
            self.assertEqual(waiting[field], before[field])
        self.assertEqual(store.db.execute('SELECT COUNT(*) FROM work_queue').fetchone()[0], 1)
        store.db.execute('DROP TRIGGER fail_ack'); store.db.commit(); clock.advance(5)
        self.assertFalse(runtime.step(KEY))
        self.assertEqual(store.response(KEY)['status'], 'complete')
        self.assertEqual(store.response(KEY)['fixed_markdown'], before['fixed_markdown'] + before['editable_markdown'])
        self.assertEqual(store.db.execute('SELECT COUNT(*) FROM work_queue').fetchone()[0], 0)
        self.assertEqual(model.calls, 2)

    def test_oversized_focus_is_blocked_without_repeated_model_calls(self):
        store, runtime, model, clock = self.make([])
        store.ingest(page([event(1, text='\x00' * 20000)]))
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            self.assertFalse(runtime.step(KEY))
        self.assertEqual(store.row(KEY)['status'], 'failed_input_capacity')
        self.assertEqual(self.state(store)['blocked'], 1)
        clock.advance(1000)
        self.assertFalse(runtime.step(KEY))
        self.assertEqual(len(model.calls), 0)
        self.assertEqual(store.row(KEY)['extracted'], 0)

    def test_brief_remains_pending_and_recovers_without_human_writer(self):
        store, runtime, model, clock = self.make([extraction()] + ['bad'] * 3 + [answer()])
        brief.prepare(store, dict(view_key=KEY, bot_id='reader', cutoff_seq=1))
        store.ingest(page([event(1)], completed=True)); self.assertTrue(runtime.step(KEY))
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            self.assertFalse(runtime.step(KEY))
        self.assertEqual(brief.read(store, KEY)['status'], 'pending')
        self.assertEqual(brief.read(store, KEY)['markdown'], '')
        clock.advance(5); self.assertFalse(runtime.step(KEY))
        self.assertEqual(brief.read(store, KEY)['status'], 'ready')
        self.assertEqual(store.row(KEY)['written'], 0)
        self.assertEqual(len(model.calls), 5)

    def test_capacity_blocks_identical_calls_but_explicit_retry_after_fix_can_resume(self):
        store = Store(':memory:'); self.addCleanup(store.db.close)
        seed(store, [evidence(1)])
        model, clock = RollingModel(), Clock()
        runtime = Runtime(store, model, clock=clock)
        with patch.object(writer, 'MESSAGE_BYTES', 100), self.assertLogs('minutes_worker.recovery', level='ERROR'):
            self.assertFalse(runtime.step(KEY))
        clock.advance(10000)
        self.assertFalse(runtime.step(KEY)); self.assertEqual(model.calls, 0)
        self.assertEqual(self.state(store)['blocked'], 1)
        recovery.resume(store, KEY)
        self.assertTrue(runtime.step(KEY)); self.assertEqual(model.calls, 1)

    def test_reopen_preserves_pending_sources_and_queue(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'state.sqlite')
            store = Store(path); store.ingest(page([event(1)]))
            before = store.row(KEY)
            store.db.close()
            store = Store(path); self.addCleanup(store.db.close)
            self.assertEqual(store.row(KEY), before)
            self.assertEqual(store.db.execute('SELECT COUNT(*) FROM sources').fetchone()[0], 1)
            self.assertEqual(store.db.execute('SELECT COUNT(*) FROM retry_state').fetchone()[0], 0)
            self.assertEqual(store.db.execute('SELECT COUNT(*) FROM work_queue').fetchone()[0], 1)
            self.assertTrue(Runtime(store, Script([extraction()])).step(KEY))

    def test_completed_snapshot_racing_new_ingestion_does_not_delete_durable_work(self):
        store, runtime, model, _ = self.make(['{"evidences":[]}', extraction('m2')])
        store.ingest(page([event(1)], completed=True))
        self.assertTrue(runtime.step(KEY)); self.assertFalse(runtime.step(KEY))
        original = store.row
        injected = []
        def racing(key):
            row = original(key)
            if not injected:
                injected.append(True)
                store.ingest(page([event(2)], after=1, completed=True))
            return row
        with patch.object(store, 'row', side_effect=racing):
            self.assertTrue(runtime.step(KEY))
        self.assertEqual(store.db.execute('SELECT COUNT(*) FROM work_queue').fetchone()[0], 1)
        self.assertTrue(runtime.step(KEY))
        self.assertEqual(store.row(KEY)['extracted'], 2)
        self.assertEqual(len(model.calls), 2)

    def test_retry_exhaustion_retains_only_safe_type_and_http_code(self):
        from urllib.error import HTTPError
        error_text = 'private-provider-endpoint-or-body'
        with self.assertRaises(ModelRetryError) as caught:
            retry(Script([HTTPError(error_text, 429, error_text, {}, None)] * 3), [Message('user', 'synthetic')], lambda x: x, sleep=lambda _: None)
        self.assertEqual((caught.exception.code, caught.exception.http_status), ('model_transport', 429))
        self.assertNotIn(error_text, str(caught.exception))


if __name__ == '__main__':
    unittest.main()
