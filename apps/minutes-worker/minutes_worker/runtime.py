"""Source-gated online Focus5 extraction and stateless full-tail writing."""
import hashlib
import json
from collections import defaultdict
from pathlib import Path
from types import SimpleNamespace
from .prompts import Message
from . import reference
from .model import retry
from .store import encode
from .markdown_units import structural_plan

WRITER_SYSTEM = Path(__file__).with_name('writer_system.txt').read_text()
TYPES = {'decision_constraint', 'state', 'proposal', 'judgment'}


def parse_evidence(content, focus, references):
    content = content.strip()
    if content.startswith('```') and content.endswith('```'):
        content = content.split('\n',1)[1].rsplit('```',1)[0]
    value = json.loads(content)
    if not isinstance(value,dict) or set(value) != {'evidences'} or not isinstance(value['evidences'],list):
        raise ValueError('Invalid extraction protocol')
    known = {e['event_id']:e for e in references + focus}
    fresh = {e['event_id'] for e in focus}
    valid = []
    for item in value['evidences']:
        if not isinstance(item,dict) or set(item) != {'statement','statement_type','detail','source_event_ids'}:
            continue
        ids = item['source_event_ids']
        if (not isinstance(ids,list) or not ids or any(not isinstance(i,str) for i in ids)
                or len(set(ids)) != len(ids) or not set(ids) <= known.keys() or not set(ids) & fresh):
            continue
        if (not isinstance(item['statement'],str) or not item['statement'].strip()
                or len(item['statement']) > 500 or not isinstance(item['statement_type'],str) or item['statement_type'] not in TYPES
                or not (item['detail'] is None or isinstance(item['detail'],str) and len(item['detail']) <= 4000)):
            continue
        valid.append(dict(item, source_seq=max(known[i]['seq'] for i in ids),
                          context_event_ids=[e['event_id'] for e in references], lane=focus[0]['lane']))
    if value['evidences'] and not valid:
        raise ValueError('All extraction candidates failed source validation')
    return valid


def writer_input(key, row, doc, updates, active):
    body = doc['body']
    return dict(SNAPSHOT=dict(report_id=key,turn=doc['turn']+1,processed_count=row['written']),
                PROGRAM_ACK=dict(last_accepted_turn=doc['turn'],fixed_sections=len(doc['fixed']),
                                 fixed_characters=sum(len(s['text']) for s in doc['fixed'])),
                FIXED_SECTIONS=[s['text'] for s in doc['fixed']], VISIBLE_TAIL=body+'\n' if body else '',
                EDITABLE_LINES=[dict(line=i,text=line) for i,line in enumerate((body.split('\n') if body else [])+[''],1)],
                NEW_UPDATES=updates, TAIL_SUPPORT=active,
                SHARED_WITH_FIXED=[i for i in doc['active'] if any(i in s['support'] for s in doc['fixed'])],
                REFERENCE_ONLY=[], active_evidence_ids=doc['active'])


class Runtime:
    def __init__(self, store, model, sleep=None, extraction_policy=reference.LEGACY):
        self.store, self.model = store, model
        self.extraction_policy = extraction_policy
        self.retry_args = {} if sleep is None else {'sleep':sleep}

    def step(self, key):
        row = self.store.row(key)
        if not row or row['status'].startswith('failed'):
            return False
        reference.bind(self.store, key, self.extraction_policy)
        row = self.store.row(key)
        with self.store.lock:
            job = self.store.db.execute('SELECT * FROM brief_jobs WHERE view_key=?', (key,)).fetchone()
        if job:
            from .brief import step
            return step(self, key, dict(job))
        if row['status'] == 'complete' and row['extracted'] == row['observed'] == row['rendered']:
            return False
        try:
            # Drain already extracted Evidence before reading any newer sources.
            updates = self.store.evidence(key,row['written'],2)
            if updates:
                self._write(key,row,updates)
                return True
            with self.store.lock:
                rows = self.store.db.execute('SELECT data FROM sources WHERE view_key=? AND seq>? ORDER BY seq LIMIT 5',
                                             (key,row['extracted'])).fetchall()
            events = []
            size = 0
            for r in rows:
                e = json.loads(r[0])
                cost = len(e['text'].encode())
                if events and size + cost > 49152:
                    break
                events.append(e)
                size += cost
            if events:
                self._extract(key,row,events)
                return True
            with self.store.lock, self.store.db:
                # Hidden/skipped source positions are accounted for by the canonical scan.
                self.store.db.execute('UPDATE views SET extracted=?,rendered=?,status=? WHERE view_key=?',
                                      (row['observed'],row['observed'],'live',key))
                if row['completed'] and row['observed'] == row['head']:
                    doc = json.loads(row['document'])
                    if doc['body']:
                        doc['fixed'].append(dict(text=doc['body'],support=doc['active']))
                        doc['body'],doc['active'] = '',[]
                    self.store.db.execute("UPDATE views SET document=?,revision=revision+1,status='complete' WHERE view_key=? AND status!='complete'",
                                          (encode(doc),key))
            return False
        except Exception:
            # A failed stage never advances extraction/writing checkpoints.
            with self.store.lock, self.store.db:
                self.store.db.execute("UPDATE views SET status='failed_model_or_protocol' WHERE view_key=?",(key,))
            return False

    def _extract(self,key,row,events):
        # Continuous runs let a later run see every earlier authorized source,
        # including sources inside this bounded batch. V2/legacy stay reproducible.
        groups = []
        if row['extraction_policy'] == reference.CONTIGUOUS:
            previous = None
            for e in events:
                group = (e['lane'], tuple(e.get('reference_readers', [])))
                if group != previous:
                    groups.append([])
                groups[-1].append(e)
                previous = group
        else:
            lanes = defaultdict(list)
            for e in events:
                group = (e['lane'],tuple(e.get('reference_readers', []))) if row['extraction_policy'] == reference.CANDIDATE else e['lane']
                lanes[group].append(e)
            groups = list(lanes.values())
        evidences = []
        for focus in groups:
            refs = reference.select(self.store, key, focus, row['extraction_policy'])
            def event(e):
                return SimpleNamespace(event_id=e['event_id'],seq=e['seq'],speaker=e['speaker'],
                                       text=e['text'],occurred_at=__import__('datetime').datetime.fromtimestamp(e['occurred_at']/1000,__import__('datetime').timezone.utc).isoformat())
            messages = reference.messages(key,[event(e) for e in focus],[event(e) for e in refs],row['extraction_policy'])
            evidences.extend(retry(self.model,messages,lambda text:parse_evidence(text,focus,refs),**self.retry_args))
        evidences.sort(key=lambda e:e['source_seq'])  # stable order within a source
        with self.store.lock,self.store.db:
            count = self.store.db.execute('SELECT COALESCE(MAX(ordinal),0) FROM evidence WHERE view_key=?',(key,)).fetchone()[0]
            for i,e in enumerate(evidences, count+1):
                e.update(evidence_id='ev_'+hashlib.sha256(f'{key}:{i}'.encode()).hexdigest()[:20],
                         within_message_index=i,seq_no=i)
                self.store.db.execute('INSERT INTO evidence VALUES(?,?,?,?)',(key,i,e['source_seq'],encode(e)))
            self.store.db.execute("UPDATE views SET extracted=?,status='writing' WHERE view_key=?",(events[-1]['seq'],key))

    def _write(self,key,row,updates):
        doc = json.loads(row['document'])
        # One indexed bounded query; do not fetch full Event bodies or entire Fact graphs.
        with self.store.lock:
            active = [json.loads(r[0]) for r in self.store.db.execute(
                'SELECT data FROM evidence WHERE view_key=? AND ordinal<=? ORDER BY ordinal DESC LIMIT 1001',
                (key,row['written'])) if json.loads(r[0])['evidence_id'] in doc['active']]
        if len(doc['active']) > 1000 or len(active) != len(doc['active']):
            raise ValueError('Active tail support exceeds request capacity')
        active.reverse()
        payload = writer_input(key,row,doc,updates,active)
        messages = [Message('system',WRITER_SYSTEM),Message('user',json.dumps(payload,ensure_ascii=False,indent=2))]
        def decode(text):
            if not text.startswith('BODY:\n') or '\r' in text or not text[6:].strip():
                raise ValueError('Expected complete BODY tail')
            return text[6:].strip('\n')
        body = retry(self.model,messages,decode,**self.retry_args)
        doc['active'] += [e['evidence_id'] for e in updates]
        doc['body'],doc['turn'] = body,doc['turn']+1
        plan = structural_plan(body,lines=12)
        if plan['prefix_end']:
            # Conservative support overlaps both sides, as in the selected experiment.
            doc['fixed'].append(dict(text=body[:plan['suffix_start']],support=list(doc['active'])))
            doc['body'] = body[plan['suffix_start']:]
        with self.store.lock,self.store.db:
            self.store.db.execute("UPDATE views SET document=?,written=written+?,rendered=?,revision=revision+1,status='live' WHERE view_key=?",
                                  (encode(doc),len(updates),updates[-1]['source_seq'],key))
