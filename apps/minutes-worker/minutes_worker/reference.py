"""Latest ten safe references, supplemented to five same-lane sources."""
import json
from datetime import datetime, timezone
from pathlib import Path
from . import reference_budget as budget
from .prompts import Message

SYSTEM = Path(__file__).with_name('extract_source_complete.txt').read_text().strip()


def select(store, key, focus):
    lane, first = focus[0]['lane'], focus[0]['seq']
    with store.lock:
        # Two indexed bounded same-lane/newest queries, plus a bounded scan of
        # potential cross-lane context. Do not scan an unbounded meeting history.
        same = [json.loads(r[0]) for r in store.db.execute(
            'SELECT data FROM sources WHERE view_key=? AND lane=? AND seq<? ORDER BY seq DESC LIMIT 10',
            (key, lane, first))]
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
    return sorted(refs, key=lambda e: e['seq'])


def messages(key, focus, refs, audit=''):
    def block(events):
        def row(e):
            time = datetime.fromtimestamp(e['occurred_at']/1000, timezone.utc).isoformat()
            return f"[event_id={e['event_id']}|seq={e['seq']}|speaker={e['speaker']}|time={time}]\n{e['text']}"
        return '\n'.join(row(e) for e in events)
    body = f'scope_id={key}\n'
    if refs:
        body += '=== HISTORY: supporting context, not extraction targets ===\n' + block(refs) + '\n\n'
    if audit:
        body += '=== REFERENCE WINDOW: program selection metadata ===\n' + audit + '\n\n'
    body += '=== NEW: extract speaker acts from these messages ===\n' + block(focus) + '\n\nReturn Evidence JSON.'
    return [Message('system', SYSTEM), Message('user', body)]


def focus_batch(key, rows):
    """Use smaller whole-message batches if Focus alone would exceed the input budget."""
    selected, size = [], 0
    for e in rows:
        cost = len(e['text'].encode())
        if selected and (size + cost > 49152 or
                         budget.message_bytes(messages(key, selected + [e], [])) > budget.MESSAGE_BYTES - 1024):
            break
        if budget.message_bytes(messages(key, [e], [])) > budget.MESSAGE_BYTES - 1024:
            raise ValueError('Single Focus message exceeds serialized extraction budget')
        selected.append(e)
        size += cost
    return selected


def prepare(key, focus, candidates):
    """Return exact provided references alongside the bounded extraction messages."""
    full = messages(key, focus, candidates)
    if (sum(len(e['text'].encode()) for e in candidates) <= budget.REFERENCE_BYTES
            and budget.message_bytes(full) <= budget.MESSAGE_BYTES):
        return full, candidates
    if budget.message_bytes(messages(key, focus, [])) > budget.MESSAGE_BYTES:
        raise ValueError('Focus exceeds serialized extraction budget')
    capacity = budget.REFERENCE_BYTES
    while capacity >= 0:
        refs, audit = budget.pack(candidates, focus[0]['lane'], capacity)
        audit['provided_bytes'] = sum(len(e['text'].encode()) for e in refs)
        packed = messages(key, focus, refs, json.dumps(audit, ensure_ascii=False))
        size = budget.message_bytes(packed)
        if size <= budget.MESSAGE_BYTES:
            return packed, refs
        if not refs:
            # All history is explicitly excluded by this program-generated notice.
            notice = 'All Reference messages omitted for input budget; use NEW only.'
            packed = messages(key, focus, [], notice)
            if budget.message_bytes(packed) <= budget.MESSAGE_BYTES:
                return packed, []
            raise ValueError('Focus leaves no room for Reference budget notice')
        capacity -= max(1024, size - budget.MESSAGE_BYTES)
        capacity = max(0, capacity)
    raise AssertionError('Reference budget did not converge')
