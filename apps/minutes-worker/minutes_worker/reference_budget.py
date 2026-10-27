"""Deterministic whole/heads-and-tails Reference packing; never edits Focus."""
import json

REFERENCE_BYTES = 32768
MESSAGE_BYTES = 98304  # Serialized messages; leaves room in the 128 KiB model envelope.
MIN_REFERENCE_BYTES = 1024
OMISSION = '\n……【因参考窗口预算限制，此处省略原文中段】……\n'


def message_bytes(messages):
    return len(json.dumps([dict(role=m.role, content=m.content) for m in messages],
                          ensure_ascii=False).encode())


def excerpt(event, budget):
    """Offsets are Python Unicode character positions, end-exclusive."""
    text = event['text']
    raw = text.encode()
    if len(raw) <= budget:
        return dict(event), dict(event_id=event['event_id'], original_bytes=len(raw),
                                 ranges=[[0, len(text)]], excerpt=False)
    available = budget - len(OMISSION.encode())
    head = raw[:available // 2].decode('utf-8', errors='ignore')
    tail = raw[-(available - available // 2):].decode('utf-8', errors='ignore')
    # Prefer a nearby line boundary without throwing away most of either end.
    boundary = head.rfind('\n')
    if boundary >= len(head) * 0.75:
        head = head[:boundary + 1]
    boundary = tail.find('\n')
    if 0 <= boundary < len(tail) * 0.25:
        tail = tail[boundary + 1:]
    if not head or not tail:
        raise ValueError('Reference excerpt budget too small')
    return dict(event, text=head + OMISSION + tail), dict(
        event_id=event['event_id'], original_bytes=len(raw),
        ranges=[[0, len(head)], [len(text) - len(tail), len(text)]], excerpt=True)


def pack(candidates, lane, budget):
    """Keep all candidates when possible; reserve useful ends before dropping any."""
    newest = sorted(candidates, key=lambda e: e['seq'], reverse=True)
    preferred = [e for e in newest if e['lane'] == lane][:5]
    preferred_ids = {e['event_id'] for e in preferred}
    order = preferred + [e for e in newest if e['event_id'] not in preferred_ids]
    kept, dropped, allocations = [], [], {}
    remaining = budget
    for e in order:
        minimum = min(len(e['text'].encode()), MIN_REFERENCE_BYTES)
        if minimum <= remaining:
            kept.append(e)
            allocations[e['event_id']] = minimum
            remaining -= minimum
        else:
            dropped.append(e['event_id'])
    # Water-fill unused space: short references stay whole, long ones share capacity.
    pending = list(kept)
    while remaining and pending:
        share = max(1, remaining // len(pending))
        for e in pending:
            i = e['event_id']
            added = min(share, remaining, len(e['text'].encode()) - allocations[i])
            allocations[i] += added
            remaining -= added
        pending = [e for e in pending if allocations[e['event_id']] < len(e['text'].encode())]
    refs, audit = [], []
    for e in sorted(kept, key=lambda e: e['seq']):
        selected, trace = excerpt(e, allocations[e['event_id']])
        refs.append(selected)
        audit.append(trace)
    return refs, dict(references=audit, omitted_event_ids=dropped,
                      same_lane_target_met=sum(e['lane'] == lane for e in refs) >= 5)
