"""Trusted host reader containment; legacy data stays same-lane-only."""
import json
from pathlib import Path
from .prompts import Message, build_extract_messages

LEGACY = 'same-lane-v1'
CANDIDATE = 'balanced-source-v2'
CONTIGUOUS = 'balanced-contiguous-v3'
SYSTEM = Path(__file__).with_name('extract_source_complete.txt').read_text().strip()


def select(store, key, focus, policy):
    lane, first = focus[0]['lane'], focus[0]['seq']
    with store.lock:
        # Two indexed bounded same-lane/newest queries, plus a bounded scan of
        # potential cross-lane context. Do not scan an unbounded meeting history.
        same = [json.loads(r[0]) for r in store.db.execute(
            'SELECT data FROM sources WHERE view_key=? AND lane=? AND seq<? ORDER BY seq DESC LIMIT 10',
            (key, lane, first))]
        if policy == LEGACY:
            refs, size = [], 0
            for e in same:
                size += len(e['text'].encode())
                if size > 32768:
                    break
                refs.append(e)
            return refs[::-1]
        if policy not in (CANDIDATE, CONTIGUOUS):
            raise ValueError('Unknown extraction policy')
        recent = same if not focus[0].get('reference_readers') else [json.loads(r[0]) for r in store.db.execute(
            'SELECT data FROM sources WHERE view_key=? AND seq<? ORDER BY seq DESC LIMIT 201', (key, first))]
    target = set(focus[0].get('reference_readers', []))
    if any(set(e.get('reference_readers', [])) != target for e in focus):
        raise ValueError('Mixed host Reference readers in Focus lane')
    def allowed(e):
        return (target <= set(e.get('reference_readers', []))) if target else e['lane'] == lane
    overflow = len(recent) > 200
    safe = [e for e in recent[:200] if allowed(e)]
    if overflow and len(safe) < 10:
        raise ValueError('Reference search horizon exhausted; no silent loss of promised coverage')
    same = [e for e in same if allowed(e)]
    refs = safe[:10]
    selected = {e['event_id'] for e in refs}
    count = sum(e['lane'] == lane for e in refs)
    for e in same:
        if count >= 5:
            break
        if e['event_id'] not in selected:
            refs.append(e)
            selected.add(e['event_id'])
            count += 1
    if sum(len(e['text'].encode()) for e in refs) > 32768:
        raise ValueError('Reference coverage exceeds 32 KiB; no silent truncation')
    return sorted(refs, key=lambda e: e['seq'])


def messages(key, focus, refs, policy):
    if policy == LEGACY:
        return build_extract_messages(key, focus, refs)
    def block(events):
        return '\n'.join(f'[event_id={e.event_id}|seq={e.seq}|speaker={e.speaker}|time={e.occurred_at or ""}]\n{e.text}' for e in events)
    body = f'scope_id={key}\n'
    if refs:
        body += '=== HISTORY: supporting context, not extraction targets ===\n' + block(refs) + '\n\n'
    body += '=== NEW: extract speaker acts from these messages ===\n' + block(focus) + '\n\nReturn Evidence JSON.'
    return [Message('system', SYSTEM), Message('user', body)]


def bind(store, key, requested):
    if requested not in (LEGACY, CANDIDATE, CONTIGUOUS):
        raise ValueError('Unknown extraction policy')
    with store.lock, store.db:
        store.db.execute("UPDATE views SET extraction_policy=? WHERE view_key=? AND extraction_policy=''",
                         (requested, key))
        return store.row(key)['extraction_policy']
