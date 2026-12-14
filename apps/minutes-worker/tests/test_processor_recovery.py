"""Autonomous scheduling recovers more than one startup page, crashed tasks and disk outages."""
import sqlite3
import threading
import time
import unittest
from unittest.mock import patch

from minutes_worker import processor, recovery
from minutes_worker.processor import Worker
from minutes_worker.store import Store
from test_online import KEY, Script, event, extraction, page, writing
from test_recovery import Clock


class EmptyModel:
    def complete(self, messages): return '{"evidences":[]}'


class ProcessorRecoveryTests(unittest.TestCase):
    def make(self, model=None):
        store = Store(':memory:'); self.addCleanup(store.db.close)
        clock = Clock()
        worker = Worker(store, EmptyModel() if model is None else model, clock=clock)
        worker.runtime.retry_args = {'sleep': lambda _: None}
        self.addCleanup(worker.close)
        return worker, clock

    def wait(self, condition):
        until = time.monotonic() + 3
        while time.monotonic() < until:
            if condition(): return
            threading.Event().wait(.005)
        self.fail('Background work did not reach expected state')

    def idle(self, worker):
        def check():
            with worker.lock: return not worker.running
        self.wait(check)

    def test_periodic_loop_recovers_after_exhaustion_without_ingest_read_or_manual_retry(self):
        model = Script(['bad'] * 3 + [extraction(), writing('自动恢复的正文。')])
        worker, clock = self.make(model)
        worker.store.ingest(page([event(1)], completed=True))
        with patch.object(processor, 'POLL_SECONDS', .005), self.assertLogs('minutes_worker.recovery', level='ERROR'):
            worker.start()
            self.wait(lambda: worker.store.row(KEY)['status'] == 'retry_wait')
            self.idle(worker)
            self.assertEqual(len(model.calls), 3)
            self.assertEqual(worker.store.row(KEY)['extracted'], 0)
            clock.advance(5)
            self.wait(lambda: worker.store.row(KEY)['status'] == 'complete')
            worker.close()
        self.assertIn('自动恢复', worker.store.response(KEY)['fixed_markdown'])
        self.assertEqual(len(model.calls), 5)

    def test_periodic_scan_drains_more_than_sixteen_views_without_new_wakes(self):
        worker, _ = self.make()
        keys = [f'{i:064x}' for i in range(1, 25)]
        for key in keys:
            worker.store.ingest(page([], through=3) | dict(view_key=key))
        with patch.object(processor, 'POLL_SECONDS', .005):
            worker.start()
            self.wait(lambda: all(worker.store.row(k)['rendered'] == 3 for k in keys))
            worker.close()
        self.assertTrue(all(worker.store.row(k)['status'] == 'live' for k in keys))

    def test_empty_extraction_interrupted_before_settle_is_not_stranded(self):
        worker, _ = self.make()
        worker.store.ingest(page([event(1)]))
        self.assertTrue(worker.runtime.step(KEY))
        row = worker.store.row(KEY)
        self.assertEqual((row['extracted'], row['rendered']), (1, 0))
        worker.recover(); self.idle(worker)
        self.assertEqual(worker.store.row(KEY)['rendered'], 1)
        self.assertEqual(worker.store.row(KEY)['status'], 'live')

    def test_one_processor_yields_after_bounded_steps_and_durable_backlog_is_rescanned(self):
        worker, _ = self.make()
        worker.store.ingest(page([event(1)]))
        calls = []
        class Busy:
            def step(self, key): calls.append(key); return True
        worker.runtime = Busy()
        with patch.object(processor, 'MAX_STEPS', 2):
            worker.wake(KEY); self.idle(worker)
            self.assertEqual(calls, [KEY] * 2)
            worker.recover(); self.idle(worker)
            self.assertEqual(calls, [KEY] * 4)

    def test_failure_to_persist_retry_is_logged_and_backlog_is_retried_after_storage_fix(self):
        error_text = 'private-sql-error-body'
        model = Script(['bad'] * 3 + [extraction(), writing('恢复。')])
        worker, clock = self.make(model)
        store = worker.store; store.ingest(page([event(1)], completed=True))
        store.db.execute(f"CREATE TRIGGER fail_retry BEFORE INSERT ON retry_state BEGIN SELECT RAISE(ABORT,'{error_text}'); END")
        with self.assertLogs('minutes_worker', level='ERROR') as logs:
            worker.wake(KEY); self.idle(worker)
        self.assertIn('minutes_processor_failed', '\n'.join(logs.output))
        self.assertIn('minutes_recovery_persist_failed', '\n'.join(logs.output))
        self.assertNotIn(error_text, str([r.__dict__ for r in logs.records]))
        self.assertEqual(store.row(KEY)['extracted'], 0)
        self.assertEqual(store.db.execute('SELECT COUNT(*) FROM retry_state').fetchone()[0], 0)
        store.db.execute('DROP TRIGGER fail_retry'); store.db.commit()
        worker.recover(); self.idle(worker); self.assertEqual(len(model.calls), 3)
        clock.advance(5); worker.recover(); self.idle(worker)
        self.assertEqual(store.response(KEY)['status'], 'complete')
        self.assertEqual(len(model.calls), 5)

    def test_scan_failure_does_not_kill_recovery_loop(self):
        worker, _ = self.make(); worker.store.ingest(page([], through=2))
        real_recover, calls = worker.recover, []
        def flaky():
            calls.append(1)
            if len(calls) == 1: raise sqlite3.OperationalError('private-storage-error')
            real_recover()
        with patch.object(worker, 'recover', side_effect=flaky), patch.object(processor, 'POLL_SECONDS', .005), \
                patch.object(recovery, 'BASE_DELAY', .005), self.assertLogs('minutes_worker.processor', level='ERROR') as logs:
            worker.start()
            self.wait(lambda: worker.store.row(KEY)['rendered'] == 2)
            worker.close()
        self.assertGreaterEqual(len(calls), 2)
        self.assertNotIn('private-storage-error', '\n'.join(logs.output))

    def test_saturated_wake_keeps_committed_input_queued_instead_of_rejecting_it(self):
        worker, _ = self.make()
        worker.store.ingest(page([], through=1))
        with patch.object(processor, 'MAX_RUNNING', 0):
            self.assertFalse(worker.wake(KEY))
        worker.recover(); self.idle(worker)
        self.assertEqual(worker.store.row(KEY)['rendered'], 1)

    def test_queue_rotation_prevents_hot_views_from_starving_the_next_page(self):
        worker, _ = self.make()
        keys = [f'{i:064x}' for i in range(1, 25)]
        for key in keys:
            worker.store.ingest(page([event(1)]) | dict(view_key=key))
        calls = []
        class Busy:
            def step(self, key): calls.append(key); return True
        worker.runtime = Busy()
        with patch.object(processor, 'MAX_STEPS', 2), patch.object(processor, 'MAX_RUNNING', 2):
            for _ in range(12):
                worker.recover(); self.idle(worker)
        self.assertEqual(set(calls), set(keys))
        self.assertTrue(all(calls.count(k) == 2 for k in keys))

    def test_recovery_scan_uses_indexed_queue_not_all_completed_views_or_history(self):
        worker, _ = self.make()
        with worker.store.db:
            worker.store.db.executemany("INSERT INTO views(view_key,session_id,status) VALUES(?,'idle','complete')",
                                       ((f'{i:064x}',) for i in range(1, 10001)))
        worker.store.ingest(page([], through=1))
        queries = []; worker.store.db.set_trace_callback(queries.append)
        worker.recover(); self.idle(worker); worker.store.db.set_trace_callback(None)
        scan = next(q for q in queries if 'SELECT q.view_key FROM work_queue' in q)
        plans = [r['detail'] for r in worker.store.db.execute('EXPLAIN QUERY PLAN ' + scan)]
        self.assertTrue(any('work_queue_order' in p for p in plans))
        self.assertFalse(any('SCAN v' in p or 'SCAN e' in p for p in plans))
        self.assertNotIn('FROM evidence', scan)
        self.assertEqual(worker.store.db.execute('SELECT COUNT(*) FROM work_queue').fetchone()[0], 0)

    def test_failed_processor_fallback_also_backs_off_when_error_state_cannot_be_written(self):
        worker, clock = self.make(); worker.store.ingest(page([event(1)]))
        class Broken:
            def step(self, key): raise sqlite3.OperationalError('synthetic storage failure')
        worker.runtime = Broken()
        with self.assertLogs('minutes_worker.processor', level='ERROR'):
            for delay in [5, 10, 20, 40, 80, 160, 300, 300]:
                worker.recover(); self.idle(worker)
                self.assertEqual(worker.fallback_until[KEY], clock() + delay)
                clock.advance(delay)

    def test_manual_retry_bypasses_due_time_and_clears_fallback(self):
        model = Script(['bad'] * 3 + [extraction(), writing('恢复后的纪要。')])
        worker, clock = self.make(model); worker.store.ingest(page([event(1)]))
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            worker.wake(KEY); self.idle(worker)
        with worker.lock: worker.fallback_until[KEY] = clock() + 300
        worker.retry(KEY); self.idle(worker)
        self.assertEqual(worker.store.row(KEY)['extracted'], 1)
        self.assertEqual(len(model.calls), 5)
        self.assertEqual(worker.store.db.execute('SELECT COUNT(*) FROM retry_state').fetchone()[0], 0)


if __name__ == '__main__':
    unittest.main()
