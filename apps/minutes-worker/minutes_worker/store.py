"""Single-process SQLite checkpoints. Network I/O never holds a DB lock."""
import json
import sqlite3
import threading
from .errors import CapacityError

STATE_SCHEMA = 4


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        if version == STATE_SCHEMA:
            return
        populated = self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' LIMIT 1").fetchone()
        if version != 0 or populated:
            self.db.close()
            raise ValueError(f'Minutes schema{STATE_SCHEMA} requires a new state database')
        self.db.executescript(f"""
            PRAGMA journal_mode=WAL;
            BEGIN;
            CREATE TABLE IF NOT EXISTS views (
                view_key TEXT PRIMARY KEY, session_id TEXT NOT NULL,
                observed INTEGER NOT NULL DEFAULT 0, head INTEGER NOT NULL DEFAULT 0,
                completed INTEGER NOT NULL DEFAULT 0, extracted INTEGER NOT NULL DEFAULT 0,
                rendered INTEGER NOT NULL DEFAULT 0, written INTEGER NOT NULL DEFAULT 0,
                revision INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending',
                document TEXT NOT NULL DEFAULT '{{"tail_blocks":[],"active":[],"turn":0,"fixed_count":0,"fixed_bytes":0}}');
            CREATE TABLE IF NOT EXISTS sources (
                view_key TEXT NOT NULL, seq INTEGER NOT NULL, event_id TEXT NOT NULL,
                lane TEXT NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(view_key,seq), UNIQUE(view_key,event_id));
            CREATE INDEX IF NOT EXISTS sources_lane ON sources(view_key,lane,seq);
            CREATE TABLE IF NOT EXISTS evidence (
                view_key TEXT NOT NULL, ordinal INTEGER NOT NULL,
                evidence_id TEXT NOT NULL, source_seq INTEGER NOT NULL, data TEXT NOT NULL,
                data_bytes INTEGER NOT NULL,
                PRIMARY KEY(view_key,ordinal), UNIQUE(view_key,evidence_id));
            CREATE TABLE IF NOT EXISTS fixed_sections (
                view_key TEXT NOT NULL, ordinal INTEGER NOT NULL,
                markdown TEXT NOT NULL, evidence_ids TEXT NOT NULL,
                utf8_bytes INTEGER NOT NULL, basis_bytes INTEGER NOT NULL,
                PRIMARY KEY(view_key,ordinal));
            CREATE TABLE IF NOT EXISTS brief_jobs (
                view_key TEXT PRIMARY KEY, bot_id TEXT NOT NULL,
                cutoff_seq INTEGER NOT NULL, protocol TEXT NOT NULL CHECK(protocol='matter-handover-v1'),
                result TEXT NOT NULL DEFAULT '');
            CREATE TABLE IF NOT EXISTS retry_state (
                view_key TEXT PRIMARY KEY, attempts INTEGER NOT NULL,
                next_retry_at REAL NOT NULL, blocked INTEGER NOT NULL,
                stage TEXT NOT NULL, error_code TEXT NOT NULL, error_type TEXT NOT NULL,
                last_failed_at REAL NOT NULL, http_status INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS work_queue (
                view_key TEXT PRIMARY KEY, dispatch_order INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS work_queue_order ON work_queue(dispatch_order,view_key);
            PRAGMA user_version={STATE_SCHEMA};
            COMMIT;
        """)

    def row(self, key):
        with self.lock:
            row = self.db.execute('SELECT * FROM views WHERE view_key=?', (key,)).fetchone()
            return dict(row) if row else None

    def clear_recovery(self, key):
        # Caller owns the checkpoint transaction, including this DELETE.
        self.db.execute('DELETE FROM retry_state WHERE view_key=?', (key,))

    def enqueue(self, key):
        self.db.execute('INSERT OR IGNORE INTO work_queue(view_key) VALUES(?)', (key,))

    def dequeue(self, key):
        self.db.execute('DELETE FROM work_queue WHERE view_key=?', (key,))

    def evidence(self, key, after=0, limit=100):
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute(
                'SELECT data FROM evidence WHERE view_key=? AND ordinal>? ORDER BY ordinal LIMIT ?',
                (key, after, limit))]

    def ingest(self, page):
        key = page['view_key']
        if len(key) != 64 or any(c not in '0123456789abcdef' for c in key):
            raise ValueError('Invalid view key')
        after, scanned, head = (page[k] for k in ('after_seq', 'scanned_through_seq', 'head_seq'))
        if any(type(n) is not int for n in (after, scanned, head)) or not 0 <= after <= scanned <= head:
            raise ValueError('Invalid scan range')
        if type(page['completed']) is not bool or not isinstance(page['session_id'],str) or not page['session_id']:
            raise ValueError('Invalid page metadata')
        events = page['events']
        if not isinstance(events, list) or len(events) > 20:
            raise ValueError('Invalid source batch')
        previous = after
        for e in events:
            if type(e['seq']) is not int or not previous < e['seq'] <= scanned:
                raise ValueError('Invalid source order')
            if any(not isinstance(e[k], str) or not e[k] for k in ('event_id','speaker','text','lane')):
                raise ValueError('Invalid source')
            readers = e.get('reference_readers', [])
            if (not isinstance(readers, list) or any(not isinstance(i, str) or not i for i in readers)
                    or len(set(readers)) != len(readers)):
                raise ValueError('Invalid trusted Reference readers')
            if len(e['text'].encode()) > 32768:
                raise ValueError('Source exceeds limit')
            previous = e['seq']
        with self.lock, self.db:
            self.db.execute('INSERT OR IGNORE INTO views(view_key,session_id) VALUES(?,?)',
                            (key, page['session_id']))
            job = self.db.execute('SELECT cutoff_seq FROM brief_jobs WHERE view_key=?', (key,)).fetchone()
            if job and (head != job['cutoff_seq'] or page['completed'] != (scanned == head)):
                raise ValueError('Invalid fixed brief cutoff')
            current = self.row(key)
            if current['session_id'] != page['session_id']:
                raise ValueError('View binding mismatch')
            if after > current['observed']:
                raise ValueError('Source page has a gap')
            # Replayed/overlapping pages must carry identical canonical sources.
            for e in events:
                identity = self.db.execute('SELECT seq FROM sources WHERE view_key=? AND event_id=?',(key,e['event_id'])).fetchone()
                if identity and identity[0] != e['seq']:
                    raise ValueError('Source ID moved to another sequence')
                old = self.db.execute('SELECT data FROM sources WHERE view_key=? AND seq=?', (key,e['seq'])).fetchone()
                if old and old[0] != encode(e):
                    raise ValueError('Canonical source changed')
                self.db.execute('INSERT OR IGNORE INTO sources VALUES(?,?,?,?,?)',
                                (key,e['seq'],e['event_id'],e['lane'],encode(e)))
            if scanned >= current['observed']:
                self.db.execute('UPDATE views SET observed=?,head=?,completed=? WHERE view_key=?',
                                (scanned,head,int(page['completed']),key))
                if (scanned > current['extracted'] or scanned > current['rendered']
                        or page['completed'] and current['status'] != 'complete'):
                    self.enqueue(key)

    def response(self, key):
        with self.lock:
            return self._response(key)

    def _response(self, key):
        row = self.row(key)
        if not row:
            return dict(revision=0, observed_through_seq=0, extracted_through_seq=0,
                        rendered_through_seq=0, fixed_markdown='', editable_markdown='',
                        evidence_count=0, status='not_started')
        doc = json.loads(row['document'])
        with self.lock:
            count = self.db.execute('SELECT COALESCE(MAX(ordinal),0) FROM evidence WHERE view_key=?',(key,)).fetchone()[0]
        return dict(revision=row['revision'], observed_through_seq=row['observed'],
                    extracted_through_seq=row['extracted'], rendered_through_seq=row['rendered'],
                    fixed_markdown=''.join(r[0] for r in self.db.execute(
                        'SELECT markdown FROM fixed_sections WHERE view_key=? ORDER BY ordinal',(key,))),
                    editable_markdown=''.join(b['markdown'] for b in doc['tail_blocks']),
                    evidence_count=count, status=row['status'])


    def evidence_by_ids(self, key, ids, through, max_bytes):
        """Two bounded phases: exact indexed metadata, then budgeted complete bodies."""
        if not ids:
            return []
        if len(set(ids)) != len(ids):
            raise ValueError('Duplicate support IDs')
        with self.lock:
            metadata, total_bytes = [], 0
            for start in range(0, len(ids), 128):
                part = ids[start:start+128]
                marks = ','.join('?' for _ in part)
                chunk = self.db.execute(
                    f'SELECT ordinal,data_bytes FROM evidence WHERE view_key=? AND evidence_id IN ({marks})',
                    (key, *part)).fetchall()
                # Do not put ordinal<=through into this SQL: SQLite may choose a
                # growing history range scan instead of the exact-ID index.
                if any(r['ordinal'] > through for r in chunk):
                    raise ValueError('Missing or future support Evidence')
                metadata.extend(chunk)
                total_bytes += sum(r['data_bytes'] for r in chunk)
                if total_bytes > max_bytes:
                    raise CapacityError('Complete support Evidence exceeds capacity')
            if len(metadata) != len(ids):
                raise ValueError('Missing or future support Evidence')
            result = []
            for start in range(0, len(ids), 128):
                part = ids[start:start+128]
                marks = ','.join('?' for _ in part)
                result.extend(json.loads(r[0]) for r in self.db.execute(
                    f'SELECT data FROM evidence WHERE view_key=? AND evidence_id IN ({marks})',
                    (key, *part)))
            return sorted(result, key=lambda e: e['seq_no'])

    def fixed_candidates(self, key, limit):
        with self.lock:
            return [dict(r) for r in self.db.execute(
                'SELECT ordinal,utf8_bytes,basis_bytes FROM fixed_sections WHERE view_key=? ORDER BY ordinal DESC LIMIT ?',
                (key, limit))]

    def fixed_blocks(self, key, ordinals):
        if not ordinals:
            return []
        with self.lock:
            marks = ','.join('?' for _ in ordinals)
            rows = self.db.execute(
                f'SELECT markdown,evidence_ids FROM fixed_sections WHERE view_key=? AND ordinal IN ({marks}) ORDER BY ordinal',
                (key,*ordinals)).fetchall()
            if len(rows) != len(ordinals):
                raise ValueError('Missing fixed blocks')
            return [dict(markdown=r['markdown'],evidence_ids=json.loads(r['evidence_ids'])) for r in rows]

    def _archive(self, key, doc, blocks, sizes):
        # Caller owns the transaction; even a later checkpoint failure rolls this back.
        for block in blocks:
            count = len(block['markdown'].encode())
            doc['fixed_count'] += 1
            doc['fixed_bytes'] += count
            self.db.execute('INSERT INTO fixed_sections VALUES(?,?,?,?,?,?)',
                            (key, doc['fixed_count'], block['markdown'], encode(block['evidence_ids']),
                             count, sum(sizes[i] for i in block['evidence_ids'])))

    def commit_writer(self, key, row, doc, fixed, tail, updates, provided):
        with self.lock, self.db:
            self._archive(key, doc, fixed, {e['evidence_id']:len(encode(e).encode()) for e in provided})
            doc.update(tail_blocks=tail, active=list(dict.fromkeys(i for b in tail for i in b['evidence_ids'])),
                       turn=doc['turn']+1)
            changed = self.db.execute(
                "UPDATE views SET document=?,written=written+?,rendered=?,revision=revision+1,status='live' "
                'WHERE view_key=? AND written=? AND revision=?',
                (encode(doc),len(updates),updates[-1]['source_seq'],key,row['written'],row['revision']))
            if changed.rowcount != 1:
                raise ValueError('Writer checkpoint changed')
            self.clear_recovery(key)

    def settle(self, key):
        with self.lock, self.db:
            row = self.row(key)
            if self.db.execute('SELECT 1 FROM sources WHERE view_key=? AND seq>? LIMIT 1',
                               (key,row['extracted'])).fetchone() or self.db.execute(
                                   'SELECT 1 FROM evidence WHERE view_key=? AND ordinal>? LIMIT 1',
                                   (key,row['written'])).fetchone():
                return True
            if row['completed'] and row['observed'] == row['head']:
                if row['status'] == 'complete':
                    self.clear_recovery(key)
                    self.dequeue(key)
                    return False
                doc = json.loads(row['document'])
                active = self.evidence_by_ids(key, doc['active'], row['written'], 98304)
                self._archive(key, doc, doc['tail_blocks'],
                              {e['evidence_id']:len(encode(e).encode()) for e in active})
                doc.update(tail_blocks=[],active=[])
                self.db.execute("UPDATE views SET document=?,extracted=observed,rendered=observed,revision=revision+1,status='complete' WHERE view_key=?",
                                (encode(doc),key))
            else:
                self.db.execute("UPDATE views SET extracted=observed,rendered=observed,status='live' WHERE view_key=?",(key,))
            self.clear_recovery(key)
            self.dequeue(key)
            return False
