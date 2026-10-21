"""One-shot matter-organized handover; matters are not source Events or Facts."""
import json
from pathlib import Path

PROTOCOL = 'matter-handover-v1'
SYSTEM = Path(__file__).with_name('brief_matters_system.txt').read_text()


def _text(value):
    if not isinstance(value, str) or not value.strip() or '\n' in value or '\r' in value:
        raise ValueError('Expected nonempty single-line text')
    return len(value)


def _item(item, refs):
    if not isinstance(item, dict) or set(item) != {'text', 'refs'}:
        raise ValueError('Expected text and refs')
    count = _text(item['text'])
    ids = item['refs']
    if (not isinstance(ids, list) or not ids or any(not isinstance(i, str) for i in ids)
            or len(set(ids)) != len(ids) or not set(ids) <= refs):
        raise ValueError('Unknown or duplicate matter ref')
    return count


def parse_reply(content, refs):
    text = content.strip()
    if text.startswith('```') and text.endswith('```'):
        text = text.split('\n', 1)[1].rsplit('```', 1)[0]
    obj = json.loads(text)
    if not isinstance(obj, dict) or set(obj) != {'matters'} or not isinstance(obj['matters'], list):
        raise ValueError('Expected matters array')
    total = 0
    for matter in obj['matters']:
        if not isinstance(matter, dict) or set(matter) != {'subject', 'summary', 'remaining'}:
            raise ValueError('Expected subject, summary and remaining')
        total += _text(matter['subject']) + _item(matter['summary'], refs)
        if not isinstance(matter['remaining'], list):
            raise ValueError('Expected remaining array')
        total += sum(_item(item, refs) for item in matter['remaining'])
    if total > 6000:
        raise ValueError('Matter output exceeds budget')
    return obj['matters']


def render(matters):
    def item_text(item):
        return item['text'] + ' [' + ', '.join(item['refs']) + ']'
    blocks = []
    for matter in matters:
        lines = ['## ' + matter['subject'], '', item_text(matter['summary'])]
        if matter['remaining']:
            lines += ['', '**后续动作与问题**']
            lines += ['- ' + item_text(item) for item in matter['remaining']]
        blocks.append('\n'.join(lines))
    return '\n\n'.join(blocks)
