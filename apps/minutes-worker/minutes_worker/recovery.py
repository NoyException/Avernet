"""Durable stage retry policy. No source text, provider bodies or transport dependencies."""
import logging
import sqlite3
from .errors import CapacityError, ModelRetryError

LOGGER = logging.getLogger(__name__)
BASE_DELAY = 5
MAX_DELAY = 300


def ready(store, key, status, now):
    if status == 'retry_wait' or status.startswith('failed'):
        with store.lock:
            state = store.db.execute('SELECT blocked,next_retry_at FROM retry_state WHERE view_key=?', (key,)).fetchone()
        if state:
            return not state['blocked'] and state['next_retry_at'] <= now
        return status == 'retry_wait'
    return True


def defer(store, key, stage, error, now):
    blocked = isinstance(error, CapacityError)
    code = ('capacity' if blocked else error.code if isinstance(error, ModelRetryError)
            else 'persistence' if isinstance(error, sqlite3.Error) else 'internal_or_input')
    http_status = error.http_status if isinstance(error, ModelRetryError) else 0
    kind = error.error_type if isinstance(error, ModelRetryError) else type(error).__name__
    try:
        with store.lock, store.db:
            old = store.db.execute('SELECT attempts FROM retry_state WHERE view_key=?', (key,)).fetchone()
            attempts = old['attempts'] + 1 if old else 1
            delay = min(MAX_DELAY, BASE_DELAY * 2 ** min(attempts - 1, 16))
            status = ('failed_writer_capacity' if stage in ('writer', 'flush') else 'failed_input_capacity') if blocked else 'retry_wait'
            store.db.execute('INSERT INTO retry_state(view_key,attempts,next_retry_at,blocked,stage,error_code,error_type,last_failed_at,http_status) '
                             'VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(view_key) DO UPDATE SET '
                             'attempts=excluded.attempts,next_retry_at=excluded.next_retry_at,blocked=excluded.blocked,'
                             'stage=excluded.stage,error_code=excluded.error_code,error_type=excluded.error_type,'
                             'last_failed_at=excluded.last_failed_at,http_status=excluded.http_status',
                             (key, attempts, 0 if blocked else now + delay, int(blocked), stage, code, kind, now,
                              http_status))
            store.db.execute('UPDATE views SET status=? WHERE view_key=?', (status, key))
            store.enqueue(key)
    except Exception:
        # Recording a failed write may itself fail (disk full/locked/read-only). Never claim success.
        LOGGER.error('minutes_recovery_persist_failed view=%s stage=%s error_code=%s error_type=%s',
                     key[:12], stage, code, kind)
        raise
    LOGGER.error('minutes_stage_deferred view=%s stage=%s error_code=%s error_type=%s http_status=%d attempts=%d delay=%d blocked=%s',
                 key[:12], stage, code, kind, http_status, attempts, 0 if blocked else delay, blocked)
    return False


def resume(store, key):
    """Explicit retry bypasses backoff/blocked state without touching sources, binding or checkpoints."""
    with store.lock, store.db:
        changed = store.db.execute("UPDATE views SET status='pending' WHERE view_key=? "
                                   "AND (status='retry_wait' OR status LIKE 'failed%')", (key,))
        if changed.rowcount:
            store.clear_recovery(key)
            store.enqueue(key)
