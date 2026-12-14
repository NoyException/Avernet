"""The existing HTTP contract preserves old text and supports explicit durable recovery."""
from http.server import ThreadingHTTPServer
import json
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

from minutes_worker import processor, recovery
from minutes_worker.server import Worker, handler
from minutes_worker.store import Store
from test_online import KEY, Script, event, extraction, page, writing
from test_recovery import Clock


class RecoveryHttpTests(unittest.TestCase):
    def make(self, replies):
        store = Store(':memory:'); self.addCleanup(store.db.close)
        clock, model = Clock(), Script(replies)
        worker = Worker(store, model, clock=clock)
        worker.runtime.retry_args = {'sleep': lambda _: None}
        self.addCleanup(worker.close)
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(worker, 'synthetic-auth'))
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        self.addCleanup(lambda: (server.shutdown(), server.server_close(), thread.join()))
        self.base = f'http://127.0.0.1:{server.server_port}'
        return worker, model, clock

    def request(self, path, value=None, authorized=True):
        headers = {'Authorization': 'Bearer ' + ('synthetic-auth' if authorized else 'invalid'), 'Content-Type': 'application/json'}
        body = json.dumps(value).encode() if value is not None else None
        with urllib.request.urlopen(urllib.request.Request(self.base + path, body, headers), timeout=3) as response:
            return response.status, json.load(response)

    def wait(self, condition):
        until = time.monotonic() + 3
        while time.monotonic() < until:
            if condition(): return
            threading.Event().wait(.005)
        self.fail('Worker did not reach expected state')

    def test_old_markdown_stays_readable_and_authorized_retry_bypasses_backoff(self):
        worker, model, _ = self.make([extraction(), writing('已有纪要。'), extraction('m2')] + ['bad'] * 3 + [writing('已有纪要。新进展。', 1, 2)])
        store = worker.store; store.ingest(page([event(1)]))
        worker.runtime.step(KEY); worker.runtime.step(KEY); before = store.response(KEY)
        store.ingest(page([event(2)], after=1, completed=True)); worker.runtime.step(KEY)
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            worker.runtime.step(KEY)
        status, waiting = self.request('/views/' + KEY)
        self.assertEqual(status, 200)
        self.assertEqual(set(waiting), set(before))
        self.assertEqual(waiting['editable_markdown'], before['editable_markdown'])
        self.assertEqual(waiting['status'], 'retry_wait')
        with self.assertRaises(urllib.error.HTTPError) as denied:
            self.request('/retry', dict(view_key=KEY), authorized=False)
        self.assertEqual(denied.exception.code, 401)
        self.assertEqual(store.row(KEY)['status'], 'retry_wait')
        self.assertEqual(self.request('/retry', dict(view_key=KEY)), (202, dict(accepted=True)))
        self.wait(lambda: store.row(KEY)['status'] == 'complete')
        self.assertEqual(len(model.calls), 7)
        self.assertIn('新进展', self.request('/views/' + KEY)[1]['fixed_markdown'])

    def test_saturated_ingestion_returns_accepted_and_is_later_drained(self):
        worker, model, _ = self.make([])
        with patch.object(processor, 'MAX_RUNNING', 0):
            self.assertEqual(self.request('/ingest', page([], through=2, completed=True))[0], 202)
        self.assertEqual(worker.store.row(KEY)['observed'], 2)
        worker.start()
        self.wait(lambda: worker.store.row(KEY)['status'] == 'complete')
        self.assertEqual(worker.store.row(KEY)['rendered'], 2)
        self.assertEqual(len(model.calls), 0)

    def test_read_storage_failure_returns_safe_500_without_raw_exception_or_traceback(self):
        worker, _, _ = self.make([])
        error_text = 'private-database-error'
        with patch.object(worker.store, 'response', side_effect=RuntimeError(error_text)), \
                self.assertLogs('minutes_worker.server', level='ERROR') as logs:
            with self.assertRaises(urllib.error.HTTPError) as caught:
                self.request('/views/' + KEY)
        self.assertEqual(caught.exception.code, 500)
        self.assertEqual(json.load(caught.exception), dict(error='persistence_or_worker_failed'))
        self.assertNotIn(error_text, str([r.__dict__ for r in logs.records]))
        self.assertTrue(all(r.exc_info is None for r in logs.records))

    def test_queue_enqueue_failure_rolls_back_ingestion_and_returns_500_not_202(self):
        worker, model, _ = self.make([])
        store = worker.store
        store.db.execute("CREATE TRIGGER fail_enqueue BEFORE INSERT ON work_queue BEGIN SELECT RAISE(ABORT,'synthetic enqueue failure'); END")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request('/ingest', page([], through=2, completed=True))
        self.assertEqual(caught.exception.code, 500)
        self.assertIsNone(store.row(KEY))
        store.db.execute('DROP TRIGGER fail_enqueue'); store.db.commit()
        self.assertEqual(self.request('/ingest', page([], through=2, completed=True))[0], 202)
        self.wait(lambda: store.row(KEY)['status'] == 'complete')
        self.assertEqual(len(model.calls), 0)

    def test_retry_metadata_write_failure_returns_500_and_does_not_clear_failure_or_deadline(self):
        worker, _, clock = self.make([])
        store = worker.store; store.ingest(page([event(1)]))
        with self.assertLogs('minutes_worker.recovery', level='ERROR'):
            recovery.defer(store, KEY, 'extract', RuntimeError('synthetic'), clock())
        before = dict(store.db.execute('SELECT * FROM retry_state').fetchone())
        store.db.execute("CREATE TRIGGER fail_resume BEFORE DELETE ON retry_state BEGIN SELECT RAISE(ABORT,'private-error'); END")
        with self.assertRaises(urllib.error.HTTPError) as caught:
            self.request('/retry', dict(view_key=KEY))
        self.assertEqual(caught.exception.code, 500)
        self.assertEqual(json.load(caught.exception), dict(error='persistence_or_worker_failed'))
        self.assertEqual(store.row(KEY)['status'], 'retry_wait')
        self.assertEqual(dict(store.db.execute('SELECT * FROM retry_state').fetchone()), before)


if __name__ == '__main__':
    unittest.main()
