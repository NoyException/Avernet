"""Synthetic writer fixtures, no model/provider or retained meeting data."""
import json
from minutes_worker.store import encode
from test_online import KEY, page


def evidence(index, **fields):
    return dict(evidence_id=f'e{index}', statement=f'事项{index}已确认。', detail=None,
                statement_type='state', source_event_ids=[f'm{index}'], context_event_ids=[],
                source_seq=index, seq_no=index, within_message_index=index, lane='public') | fields


def seed(store, items, written=0):
    store.ingest(page([], through=max(e['source_seq'] for e in items)))
    with store.lock, store.db:
        for item in items:
            data = encode(item)
            store.db.execute('INSERT INTO evidence VALUES(?,?,?,?,?,?)',
                             (KEY,item['seq_no'],item['evidence_id'],item['source_seq'],data,len(data.encode())))
        store.db.execute('UPDATE views SET written=?,extracted=observed,rendered=? WHERE view_key=?',
                         (written,written,KEY))


def block(text, *ids):
    return dict(markdown=text, evidence_ids=list(ids))


def reply(*blocks):
    return json.dumps(dict(tail_blocks=list(blocks)), ensure_ascii=False)


class RollingModel:
    def __init__(self):
        self.calls = 0
        self.max_request_bytes = 0

    def complete(self, messages):
        from minutes_worker.writer import message_bytes
        self.calls += 1
        self.max_request_bytes = max(self.max_request_bytes, message_bytes(messages))
        payload = json.loads(messages[1].content)
        blocks = list(payload['TAIL_BLOCKS'])
        blocks.extend(block(f"## 事项{e['seq_no']}\n\n{e['statement']}\n\n", e['evidence_id'])
                      for e in payload['NEW_UPDATES'])
        return reply(*blocks)
