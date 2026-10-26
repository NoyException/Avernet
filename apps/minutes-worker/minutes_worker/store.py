"""Single-process SQLite checkpoints. Network I/O never holds a DB lock."""
import json
import sqlite3
import threading


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


class Store:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS views (
                view_key TEXT PRIMARY KEY, session_id TEXT NOT NULL,
                observed INTEGER NOT NULL DEFAULT 0, head INTEGER NOT NULL DEFAULT 0,
                completed INTEGER NOT NULL DEFAULT 0, extracted INTEGER NOT NULL DEFAULT 0,
                rendered INTEGER NOT NULL DEFAULT 0, written INTEGER NOT NULL DEFAULT 0,
                revision INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending',
                document TEXT NOT NULL DEFAULT '{"fixed":[],"body":"","active":[],"turn":0}');
            CREATE TABLE IF NOT EXISTS sources (
                view_key TEXT NOT NULL, seq INTEGER NOT NULL, event_id TEXT NOT NULL,
                lane TEXT NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(view_key,seq), UNIQUE(view_key,event_id));
            CREATE INDEX IF NOT EXISTS sources_lane ON sources(view_key,lane,seq);
            CREATE TABLE IF NOT EXISTS evidence (
                view_key TEXT NOT NULL, ordinal INTEGER NOT NULL,
                source_seq INTEGER NOT NULL, data TEXT NOT NULL,
                PRIMARY KEY(view_key,ordinal));
        """)

        # Additive policy binding: never relabel already extracted Evidence.
        columns = {r[1] for r in self.db.execute('PRAGMA table_info(views)')}
        with self.db:
            if 'extraction_policy' not in columns:
                self.db.execute("ALTER TABLE views ADD COLUMN extraction_policy TEXT NOT NULL DEFAULT ''")
                self.db.execute("UPDATE views SET extraction_policy='same-lane-v1' WHERE extracted>0")
        self.init_briefs()

    def init_briefs(self):
        with self.lock, self.db:
            self.db.execute("""CREATE TABLE IF NOT EXISTS brief_jobs (
                view_key TEXT PRIMARY KEY, bot_id TEXT NOT NULL,
                cutoff_seq INTEGER NOT NULL, result TEXT NOT NULL DEFAULT '')""")
            # Additive upgrade: committed brief_jobs DDL above remains unchanged.
            columns = {r[1] for r in self.db.execute('PRAGMA table_info(brief_jobs)')}
            if 'protocol' not in columns:
                self.db.execute("ALTER TABLE brief_jobs ADD COLUMN protocol TEXT NOT NULL DEFAULT 'handover-v1'")

    def row(self, key):
        with self.lock:
            row = self.db.execute('SELECT * FROM views WHERE view_key=?', (key,)).fetchone()
            return dict(row) if row else None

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

    def response(self, key):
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
                    fixed_markdown=''.join(s['text'] for s in doc['fixed']), editable_markdown=doc['body'],
                    evidence_count=count, status=row['status'])
