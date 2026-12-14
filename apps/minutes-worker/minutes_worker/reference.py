"""Latest ten safe references, supplemented to five same-lane sources."""
import json
from datetime import datetime, timezone
from pathlib import Path
from . import reference_budget as budget
from .prompts import Message
from .errors import CapacityError

SYSTEM = Path(__file__).with_name('extract_source_complete.txt').read_text().strip()


def select(store, key, focus):
    lane, first = focus[0]['lane'], focus[0]['seq']
    target = set(focus[0].get('reference_readers', []))
    if any(set(e.get('reference_readers', [])) != target for e in focus):
        raise ValueError('Mixed host Reference readers in Focus lane')
    with store.lock:
        if target:
            # Filter in SQLite BEFORE LIMIT: invisible messages consume neither
            # recent nor same-lane slots. Only <=15 candidate bodies enter Python.
            # The indexed range may scan older history to find eligible rows.
            safe_query = """SELECT s.data FROM sources s WHERE s.view_key=? AND s.seq<?
                AND NOT EXISTS (
                    SELECT 1 FROM json_each(?) AS target
                    WHERE NOT EXISTS (
                        SELECT 1 FROM json_each(s.data, '$.reference_readers') AS reader
                        WHERE reader.value=target.value))"""
            params = (key, first, json.dumps(sorted(target)))
            recent = [json.loads(r[0]) for r in store.db.execute(
                safe_query + ' ORDER BY s.seq DESC LIMIT 10', params)]
            same = [json.loads(r[0]) for r in store.db.execute(
                safe_query + ' AND s.lane=? ORDER BY s.seq DESC LIMIT 5', (*params, lane))]
        else:
            # No trusted audience: never infer cross-lane access from lane names.
            same = [json.loads(r[0]) for r in store.db.execute(
                'SELECT data FROM sources WHERE view_key=? AND lane=? AND seq<? ORDER BY seq DESC LIMIT 10',
                (key, lane, first))]
            recent = same
    refs = list(recent)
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
            raise CapacityError('Single Focus message exceeds serialized extraction budget')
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
        raise CapacityError('Focus exceeds serialized extraction budget')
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
            raise CapacityError('Focus leaves no room for Reference budget notice')
        capacity -= max(1024, size - budget.MESSAGE_BYTES)
        capacity = max(0, capacity)
    raise AssertionError('Reference budget did not converge')
