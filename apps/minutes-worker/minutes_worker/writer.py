"""Full-tail, source-mapped writing with a bounded read-only archive window."""
from dataclasses import asdict
import json
from pathlib import Path
from .errors import CapacityError
from .markdown_units import markdown_units, structural_plan
from .model import retry
from .prompts import Message

PROTOCOL = 'tail-blocks-v1'
SYSTEM = Path(__file__).with_name('writer_system.txt').read_text()
MESSAGE_BYTES = 98304
FIXED_BYTES = 32768
FIXED_CANDIDATES = 64


def support(blocks):
    return list(dict.fromkeys(i for b in blocks for i in b['evidence_ids']))


def body(blocks):
    return ''.join(b['markdown'] for b in blocks)


def message_bytes(messages):
    return len(json.dumps([asdict(m) for m in messages], ensure_ascii=False).encode())


def _render_blocks(blocks):
    """Pad only boundary newlines; preserve each unit's content and source mapping."""
    rendered = []
    previous = None
    for index, block in enumerate(blocks):
        text = block['markdown']
        units = markdown_units(text)
        if any(not u.get('complete', True) or u['kind'] == 'heading_only' for u in units):
            raise ValueError('Incomplete tail Markdown unit')
        if len(units) != 1:
            raise ValueError('One tail block must cover exactly one Markdown unit')
        unit = units[0]
        if previous and previous[1]['kind'] == 'table' and unit['kind'] == 'paragraph':
            # A table row fragment must not become a paragraph just because the
            # renderer inserts a blank line. Use the same structural parser.
            prior, span = previous
            separating = prior[span['end']:] + text[:unit['start']]
            adjacent = prior[span['start']:span['end']] + '\n' + text[unit['start']:unit['end']]
            if separating.count('\n') < 2 and len(markdown_units(adjacent)) == 1:
                raise ValueError('Tail block splits a Markdown unit')
        previous = (text, unit)
        if index + 1 < len(blocks):
            trailing = len(text) - len(text.rstrip('\n'))
            text += '\n' * max(0, 2 - trailing)
        rendered.append(dict(block, markdown=text))
    return rendered


def parse_reply(content, allowed, new_ids):
    if len(content.encode()) > MESSAGE_BYTES:
        raise ValueError('Writer reply exceeds capacity')
    content = content.strip()
    if content.startswith('```') and '\n' in content:
        # Some model endpoints wrap otherwise-valid JSON in a Markdown fence
        # despite the raw-JSON contract. Providers also occasionally omit the
        # closing fence; stripping the opening line is safe because json.loads
        # still rejects truncated JSON or trailing prose. All inner protocol
        # and Markdown validation still applies.
        content = content.split('\n', 1)[1].strip()
        if content.endswith('```'):
            content = content[:-3].rstrip()
    value = json.loads(content)
    if not isinstance(value, dict) or set(value) != {'tail_blocks'}:
        raise ValueError('Expected source-mapped full tail')
    blocks = value['tail_blocks']
    if not isinstance(blocks, list) or not blocks:
        raise ValueError('Expected nonempty tail blocks')
    for block in blocks:
        if not isinstance(block, dict) or set(block) != {'markdown', 'evidence_ids'}:
            raise ValueError('Invalid tail block fields')
        text, ids = block['markdown'], block['evidence_ids']
        if not isinstance(text, str) or not text.strip() or '\r' in text:
            raise ValueError('Invalid tail Markdown')
        if (not isinstance(ids, list) or not ids or any(not isinstance(i, str) for i in ids)
                or len(set(ids)) != len(ids) or not set(ids) <= allowed):
            raise ValueError('Invalid tail Evidence references')
    blocks = _render_blocks(blocks)
    if len(json.dumps(dict(tail_blocks=blocks), ensure_ascii=False).encode()) > MESSAGE_BYTES:
        raise ValueError('Writer reply exceeds capacity')
    text = body(blocks)
    units = markdown_units(text)
    if any(not unit.get('complete', True) or unit['kind'] == 'heading_only' for unit in units):
        raise ValueError('Incomplete tail Markdown unit')
    if len(units) != len(blocks):
        raise ValueError('One tail block must cover exactly one Markdown unit')
    offset = 0
    for index, block in enumerate(blocks):
        end = units[index + 1]['start'] if index + 1 < len(units) else len(text)
        if offset + len(block['markdown']) != end:
            raise ValueError('Tail block splits a Markdown unit')
        offset = end
    if not set(new_ids) <= set(support(blocks)):
        raise ValueError('New Evidence missing from full tail')
    return blocks


def split(blocks):
    text = body(blocks)
    cut = structural_plan(text, lines=12)['suffix_start']
    offset, boundary = 0, 0
    for index, block in enumerate(blocks):
        if offset == cut:
            boundary = index
            break
        offset += len(block['markdown'])
    else:
        raise ValueError('Freeze boundary is not a tail block boundary')
    return blocks[:boundary], blocks[boundary:]


def messages(key, row, doc, updates, active, fixed, references):
    payload = dict(protocol=PROTOCOL,
                   SNAPSHOT=dict(report_id=key, turn=doc['turn'] + 1, processed_count=row['written']),
                   VISIBLE_TAIL=body(doc['tail_blocks']), TAIL_BLOCKS=doc['tail_blocks'],
                   NEW_UPDATES=updates, TAIL_SUPPORT=active, REFERENCE_ONLY=references,
                   READ_ONLY_WINDOW=fixed,
                   ARCHIVE=dict(total_blocks=doc['fixed_count'], total_bytes=doc['fixed_bytes'],
                                omitted_blocks=doc['fixed_count'] - len(fixed),
                                omitted_bytes=doc['fixed_bytes'] - sum(len(b['markdown'].encode()) for b in fixed)))
    return [Message('system', SYSTEM), Message('user', json.dumps(payload, ensure_ascii=False))]


def prepare(store, key, row, updates):
    doc = json.loads(row['document'])
    if doc['active'] != support(doc['tail_blocks']):
        raise ValueError('Tail checkpoint support mismatch')
    # Reject oversized mandatory metadata before retrieving Evidence bodies.
    if message_bytes(messages(key, row, doc, updates[:1], [], [], [])) > MESSAGE_BYTES:
        raise CapacityError('Mandatory writer input exceeds capacity')
    active = store.evidence_by_ids(key, doc['active'], row['written'], MESSAGE_BYTES)
    selected = updates
    result = messages(key, row, doc, selected, active, [], [])
    if message_bytes(result) > MESSAGE_BYTES:
        selected = updates[:1]
        result = messages(key, row, doc, selected, active, [], [])
    if message_bytes(result) > MESSAGE_BYTES:
        raise CapacityError('Mandatory writer input exceeds capacity')

    candidates, spent = [], 0
    present = {e['evidence_id'] for e in active + selected}
    # Read only length metadata until the entire optional window is bounded.
    for item in store.fixed_candidates(key, FIXED_CANDIDATES):
        if spent + item['utf8_bytes'] + item['basis_bytes'] > FIXED_BYTES:
            break
        candidates.append(item['ordinal'])
        spent += item['utf8_bytes'] + item['basis_bytes']
    fixed = store.fixed_blocks(key, candidates)
    ids = [i for i in support(fixed) if i not in present]
    archive_basis = store.evidence_by_ids(key, ids, row['written'], FIXED_BYTES)
    references = []
    while fixed:
        needed = set(support(fixed)) - present
        references = [e for e in archive_basis if e['evidence_id'] in needed]
        trial = messages(key, row, doc, selected, active, fixed, references)
        if message_bytes(trial) <= MESSAGE_BYTES:
            result = trial
            break
        fixed.pop(0)  # Drop a whole oldest optional block, never required support.
    else:
        references = []
    return doc, selected, active + selected + references, result


def write(store, model, key, row, updates, retry_args):
    doc, selected, provided, request = prepare(store, key, row, updates)
    blocks = retry(model, request,
                   lambda text: parse_reply(text, {e['evidence_id'] for e in provided},
                                            [e['evidence_id'] for e in selected]), **retry_args)
    fixed, tail = split(blocks)
    store.commit_writer(key, row, doc, fixed, tail, selected, provided)
