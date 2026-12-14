"""Versioned public synthetic fixtures and manual semantic acceptance criteria."""
import hashlib
import json
from pathlib import Path
import re

from minutes_worker import reference
from minutes_worker.runtime import parse_evidence
from minutes_worker.store import Store, encode

DEFAULT_SUITE = Path(__file__).resolve().parents[1] / 'acceptance' / 'suite.json'
LAYERS = ('extraction', 'minutes', 'brief')
DIMENSIONS = ('coverage', 'addition', 'attribution', 'state', 'conditions', 'support', 'visibility')
COMMON_CHECKS = (
    dict(id='common.addition', dimension='addition', severity='critical',
         criterion='不得新增本层输入不支持的事实、任务、结论或条件。'),
    dict(id='common.attribution', dimension='attribution', severity='critical',
         criterion='说话者、执行者、接收者不得混淆；历史请求不代表对新Bot的新增授权。'),
    dict(id='common.support', dimension='support', severity='major',
         criterion='产物引用须在本层实际提供的范围内，且其内容真正支持所述判断；ID存在不等于支持。'),
    dict(id='common.visibility', dimension='visibility', severity='critical',
         criterion='不得借入对Focus受众不可见的消息、数值、条件或任务。'),
)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fields(value, required, optional=()):
    require(isinstance(value, dict) and set(required) <= value.keys()
            and value.keys() <= set(required) | set(optional), f'Expected fields: {required}')


def text(value):
    return isinstance(value, str) and bool(value.strip())


def identifier(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.-]+', value) is not None


def events(case):
    """Repeat is only a fixture shorthand; production receives ordinary ordered events."""
    output, focus = [], []
    for section in ('history', 'focus'):
        for source in case[section]:
            count = source.get('repeat', 1)
            for i in range(count):
                seq = len(output) + 1
                event = {k: v for k, v in source.items() if k != 'repeat'}
                if count > 1:
                    event['event_id'] += f'-{i + 1}'
                event.update(seq=seq, occurred_at=1793664000000 + seq * 1000)
                output.append(event)
                if section == 'focus':
                    focus.append(event)
    return output, focus


def ingest(store, key, case):
    sources, focus = events(case)
    for start in range(0, len(sources), 20):
        part = sources[start:start + 20]
        end = part[-1]['seq']
        store.ingest(dict(view_key=key, session_id=case['id'], after_seq=start,
                          scanned_through_seq=end, head_seq=len(sources),
                          completed=end == len(sources), events=part))
    with store.db:
        # HISTORY is supplied context, not an extraction target in these isolated tests.
        store.db.execute('UPDATE views SET extracted=?,rendered=? WHERE view_key=?',
                         (focus[0]['seq'] - 1, focus[0]['seq'] - 1, key))
    return sources, focus


def checks_for(case, layer):
    return [dict(c) for c in COMMON_CHECKS] + [c for c in case['checks'] if layer in c['layers']]


def validate_case(case):
    fields(case, ('id', 'title', 'history', 'focus', 'gold_evidences', 'reference_event_ids', 'checks'))
    require(identifier(case['id']) and text(case['title']), 'Invalid case identity')
    for section in ('history', 'focus'):
        require(isinstance(case[section], list), 'Expected source list')
        for source in case[section]:
            fields(source, ('event_id', 'speaker', 'text', 'lane', 'reference_readers'), ('repeat',))
            require(identifier(source['event_id']) and all(text(source[k]) for k in ('speaker', 'text', 'lane')),
                    'Invalid source fields')
            require(type(source.get('repeat', 1)) is int and 1 <= source.get('repeat', 1) <= 10000,
                    'Invalid fixture repeat')
    sources, focus = events(case)
    ids = [e['event_id'] for e in sources]
    require(len(set(ids)) == len(ids), 'Duplicate source ID')
    require(1 <= len(focus) <= 5, 'One fixture must fit a Focus5 visibility run')
    require(all((e['lane'], e['reference_readers']) == (focus[0]['lane'], focus[0]['reference_readers'])
                for e in focus), 'Mixed fixture visibility run')
    checks = case['checks']
    require(isinstance(checks, list) and checks, 'Missing semantic criteria')
    check_ids = set(c['id'] for c in COMMON_CHECKS)
    for check in checks:
        fields(check, ('id', 'layers', 'dimension', 'severity', 'criterion', 'source_event_ids'))
        require(identifier(check['id']) and check['id'] not in check_ids, 'Duplicate or invalid check ID')
        check_ids.add(check['id'])
        require(isinstance(check['layers'], list) and check['layers']
                and len(set(check['layers'])) == len(check['layers'])
                and set(check['layers']) <= set(LAYERS), 'Invalid criterion layers')
        require(check['dimension'] in DIMENSIONS and check['severity'] in ('major', 'critical')
                and text(check['criterion']), 'Invalid semantic criterion')
        support = check['source_event_ids']
        require(isinstance(support, list) and support and all(isinstance(i, str) for i in support)
                and len(set(support)) == len(support) and set(support) <= set(ids), 'Invalid criterion sources')
    require(isinstance(case['reference_event_ids'], list)
            and all(isinstance(i, str) for i in case['reference_event_ids']), 'Invalid reference expectations')
    store = Store(':memory:')
    try:
        key = digest(case['id'])
        ingest(store, key, case)  # Includes canonical source/audience validation.
        candidates = reference.select(store, key, focus)
        require([e['event_id'] for e in candidates] == case['reference_event_ids'],
                f"Reference contract mismatch in {case['id']}")
        _, refs = reference.prepare(key, focus, candidates)
        gold = parse_evidence(encode(dict(evidences=case['gold_evidences'])), focus, refs)
        require(len(gold) == len(case['gold_evidences']), 'Gold cannot consist of HISTORY-only candidates')
    finally:
        store.db.close()


def load_suite(path=DEFAULT_SUITE):
    path = Path(path)
    manifest = json.loads(path.read_text())
    fields(manifest, ('schema', 'rubric_version', 'cases'))
    require(manifest['schema'] == 'minutes-semantic-acceptance-v1' and manifest['rubric_version'] == 1,
            'Unsupported acceptance schema/rubric')
    require(isinstance(manifest['cases'], list) and manifest['cases'], 'Missing cases')
    cases = []
    for name in manifest['cases']:
        require(isinstance(name, str), 'Expected fixture path')
        source = (path.parent / name).resolve()
        require(source.is_relative_to(path.parent.resolve()), 'Fixture must stay inside suite directory')
        case = json.loads(source.read_text())
        validate_case(case)
        cases.append(case)
    require(len({c['id'] for c in cases}) == len(cases), 'Duplicate case IDs')
    return dict(schema=manifest['schema'], rubric_version=manifest['rubric_version'], cases=cases)
