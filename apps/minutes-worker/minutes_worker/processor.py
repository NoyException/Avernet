"""Bounded per-view processors and periodic durable-backlog recovery; no HTTP policy."""
from concurrent.futures import ThreadPoolExecutor
import logging
import threading
import time
from . import recovery
from .runtime import Runtime

LOGGER = logging.getLogger(__name__)
POLL_SECONDS = 1
MAX_RUNNING = 16
MAX_STEPS = 32


class Worker:
    def __init__(self, store, model, clock=time.time):
        self.store, self.clock = store, clock
        self.runtime = Runtime(store, model, clock=clock)
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='minutes')
        self.lock, self.running, self.dirty = threading.Lock(), set(), set()
        self.fallback_until, self.fallback_attempts = {}, {}
        self.stopping = threading.Event()
        self.thread = None

    def wake(self, key):
        with self.lock:
            if self.stopping.is_set():
                return False
            if key in self.running:
                self.dirty.add(key)
                return True
            if len(self.running) >= MAX_RUNNING or self.fallback_until.get(key, 0) > self.clock():
                return False  # Already committed input remains queued durably, not a bad source page.
            self.running.add(key)
        try:
            self.pool.submit(self._work, key)
        except BaseException:
            with self.lock:
                self.running.discard(key)
                self.dirty.discard(key)
            raise
        return True

    def _work(self, key):
        try:
            with self.store.lock, self.store.db:
                # Rotate to the end of an indexed queue before doing network work.
                self.store.db.execute('UPDATE work_queue SET dispatch_order='
                                      '(SELECT COALESCE(MAX(dispatch_order),0)+1 FROM work_queue) WHERE view_key=?', (key,))
            steps = 0
            while not self.stopping.is_set() and steps < MAX_STEPS:
                progress = self.runtime.step(key)
                steps += 1
                if progress:
                    continue
                with self.lock:
                    if key in self.dirty and not self.stopping.is_set() and steps < MAX_STEPS:
                        self.dirty.discard(key)
                        continue
                    self.running.discard(key)
                    self.dirty.discard(key)
                    self.fallback_attempts.pop(key, None)
                    return
            with self.lock:
                self.running.discard(key)
                self.dirty.discard(key)
                self.fallback_attempts.pop(key, None)
        except BaseException as error:
            with self.lock:
                # Even failure to persist retry state must not strand the original durable backlog.
                attempts = self.fallback_attempts.get(key, 0) + 1
                self.fallback_attempts[key] = attempts
                delay = min(recovery.MAX_DELAY, recovery.BASE_DELAY * 2 ** min(attempts - 1, 16))
                self.fallback_until[key] = self.clock() + delay
                self.running.discard(key)
                self.dirty.discard(key)
            LOGGER.error('minutes_processor_failed view=%s error_type=%s', key[:12], type(error).__name__)
            if not isinstance(error, Exception):
                raise

    def retry(self, key):
        recovery.resume(self.store, key)
        with self.lock:
            self.fallback_until.pop(key, None)
            self.fallback_attempts.pop(key, None)
        self.wake(key)

    def recover(self):
        now = self.clock()
        with self.lock:
            self.fallback_until = {k: t for k, t in self.fallback_until.items() if t > now}
            excluded = self.running | self.fallback_until.keys()
            slots = MAX_RUNNING - len(self.running)
        if slots <= 0 or self.stopping.is_set():
            return
        marks = ','.join('?' for _ in excluded)
        exclusion = f'AND v.view_key NOT IN ({marks})' if excluded else ''
        with self.store.lock:
            keys = [r[0] for r in self.store.db.execute(f"""
                SELECT q.view_key FROM work_queue q JOIN views v ON v.view_key=q.view_key
                LEFT JOIN retry_state r ON r.view_key=q.view_key
                WHERE v.status NOT LIKE 'failed%'
                  AND (r.view_key IS NULL OR (r.blocked=0 AND r.next_retry_at<=?))
                  {exclusion} ORDER BY q.dispatch_order,q.view_key LIMIT ?""", (now, *excluded, slots))]
        for key in keys:
            self.wake(key)

    def start(self):
        """Composition root starts one recovery loop, independent of new ingestion or GETs."""
        with self.lock:
            if self.thread is not None:
                return
            self.thread = threading.Thread(target=self._recover_loop, name='minutes-recovery', daemon=True)
            self.thread.start()

    def _recover_loop(self):
        delay = POLL_SECONDS
        while not self.stopping.is_set():
            try:
                self.recover()
                delay = POLL_SECONDS
            except Exception as error:
                LOGGER.error('minutes_recovery_scan_failed error_type=%s', type(error).__name__)
                delay = min(recovery.MAX_DELAY, max(recovery.BASE_DELAY, delay * 2))
            self.stopping.wait(delay)

    def close(self):
        self.stopping.set()
        if self.thread is not None:
            self.thread.join()
        self.pool.shutdown(wait=True)
