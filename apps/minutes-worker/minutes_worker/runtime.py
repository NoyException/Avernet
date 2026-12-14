"""Source-gated online Focus5 extraction and stateless full-tail writing."""
import hashlib
import json
import logging
import time
from . import reference, recovery
from .model import retry
from .store import encode
from . import writer

WRITER_SYSTEM = writer.SYSTEM
TYPES = {'decision_constraint', 'state', 'proposal', 'judgment'}
LOGGER = logging.getLogger(__name__)


def parse_evidence(content, focus, references):
    """Validate the whole reply; only well-formed HISTORY-only candidates are discardable."""
    content = content.strip()
    if content.startswith('```') and content.endswith('```'):
        content = content.split('\n',1)[1].rsplit('```',1)[0]
    value = json.loads(content)
    if not isinstance(value,dict) or set(value) != {'evidences'} or not isinstance(value['evidences'],list):
        raise ValueError('Invalid extraction protocol')
    known = {e['event_id']:e for e in references + focus}
    fresh = {e['event_id'] for e in focus}
    valid, discarded = [], 0
    for item in value['evidences']:
        required = {'statement','statement_type','detail','source_event_ids'}
        if not isinstance(item,dict) or item.keys() != required:
            raise ValueError('Invalid Evidence fields')
        ids = item['source_event_ids']
        if (not isinstance(ids,list) or not ids or any(not isinstance(i,str) for i in ids)
                or len(set(ids)) != len(ids) or not set(ids) <= known.keys()):
            raise ValueError('Invalid Evidence source references')
        if (not isinstance(item['statement'],str) or not item['statement'].strip()
                or len(item['statement']) > 500 or not isinstance(item['statement_type'],str) or item['statement_type'] not in TYPES
                or not (item['detail'] is None or isinstance(item['detail'],str) and len(item['detail']) <= 4000)):
            raise ValueError('Invalid Evidence content')
        if not set(ids) & fresh:
            discarded += 1
            continue
        valid.append(dict(item, source_seq=max(known[i]['seq'] for i in ids),
                          context_event_ids=[e['event_id'] for e in references], lane=focus[0]['lane']))
    if discarded:
        # Emit only after the entire reply validates; never log source IDs or conversation text.
        LOGGER.warning('extraction_history_only_discarded discarded=%d retained=%d', discarded, len(valid),
                       extra=dict(event='extraction_history_only_discarded',
                                  discarded_count=discarded, retained_count=len(valid)))
    return valid


class Runtime:
    def __init__(self, store, model, sleep=None, clock=time.time):
        self.store, self.model, self.clock = store, model, clock
        self.retry_args = {} if sleep is None else {'sleep':sleep}

    def step(self, key):
        stage = 'load'
        try:
            row = self.store.row(key)
            if not row or not recovery.ready(self.store, key, row['status'], self.clock()):
                return False
            with self.store.lock:
                job = self.store.db.execute('SELECT * FROM brief_jobs WHERE view_key=?', (key,)).fetchone()
            if job:
                from .brief import step
                stage = 'brief'
                return step(self, key, dict(job))
            if row['status'] == 'complete' and row['extracted'] == row['observed'] == row['rendered']:
                with self.store.lock, self.store.db:
                    fresh = self.store.row(key)
                    if fresh['status'] == 'complete' and fresh['extracted'] == fresh['observed'] == fresh['rendered']:
                        self.store.dequeue(key)
                        return False
                return True  # Ingestion raced with the completed snapshot; do not lose its queue entry.
            # Drain already extracted Evidence before reading any newer sources.
            stage = 'writer'
            updates = self.store.evidence(key,row['written'],2)
            if updates:
                writer.write(self.store,self.model,key,row,updates,self.retry_args)
                return True
            stage = 'extract'
            with self.store.lock:
                rows = self.store.db.execute('SELECT data FROM sources WHERE view_key=? AND seq>? ORDER BY seq LIMIT 5',
                                             (key,row['extracted'])).fetchall()
            events = reference.focus_batch(key, [json.loads(r[0]) for r in rows])
            if events:
                self._extract(key,row,events)
                return True
            stage = 'flush'
            return self.store.settle(key)
        except Exception as error:
            # No success or checkpoint advancement on failure; retry without requiring a new source page.
            return recovery.defer(self.store, key, stage, error, self.clock())

    def _extract(self,key,row,events):
        groups = []
        previous = None
        for e in events:
            group = (e['lane'], tuple(e.get('reference_readers', [])))
            if group != previous:
                groups.append([])
            groups[-1].append(e)
            previous = group
        evidences = []
        for focus in groups:
            candidates = reference.select(self.store, key, focus)
            messages, refs = reference.prepare(key, focus, candidates)
            evidences.extend(retry(self.model,messages,lambda text:parse_evidence(text,focus,refs),**self.retry_args))
        evidences.sort(key=lambda e:e['source_seq'])  # stable order within a source
        with self.store.lock,self.store.db:
            count = self.store.db.execute('SELECT COALESCE(MAX(ordinal),0) FROM evidence WHERE view_key=?',(key,)).fetchone()[0]
            for i,e in enumerate(evidences, count+1):
                e.update(evidence_id='ev_'+hashlib.sha256(f'{key}:{i}'.encode()).hexdigest()[:20],
                         within_message_index=i,seq_no=i)
                data = encode(e)
                self.store.db.execute('INSERT INTO evidence VALUES(?,?,?,?,?,?)',
                                      (key,i,e['evidence_id'],e['source_seq'],data,len(data.encode())))
            self.store.db.execute("UPDATE views SET extracted=?,status='writing' WHERE view_key=?",(events[-1]['seq'],key))
            self.store.clear_recovery(key)
