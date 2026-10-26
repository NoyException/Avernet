"""Freeze existing BCS10 replays, two validation streams and online WC snapshots.

Historical BCS visibility is inherited from the exporter, not re-established here.
These full-human streams are not Bot authorization or historical membership tests.
"""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path


def prepare(main, output):
    root = Path(main)
    out = Path(output)
    out.mkdir(parents=True, exist_ok=True)
    selected = root/'minutes-verify/examples/bcs_session_selected'
    manifest = json.loads((selected/'manifest.json').read_text())
    items = []
    for index, session in enumerate(manifest['sessions'],1):
        replay = selected/'replay'/(Path(session['json_file']).stem+'.jsonl')
        events = [json.loads(line) for line in replay.read_text().splitlines() if line]
        items.append(normalize('bcs-%02d'%index, session['session_id'], events,
            'Frozen normal human/bot export; empty audience assumed session-public by original converter'))
    for name in ('worldcup','anniv18'):
        path = root/f'minutes-verify/examples/replay_{name}.jsonl'
        events = [json.loads(line) for line in path.read_text().splitlines() if line]
        items.append(normalize('validation-'+name, 'validation-'+name, events,
            'Existing validation replay; all-evidence human view; not unseen data'))
    online = root/'tmp/worldcup-quality-20261023'
    for suffix in ('53b61b51','2c38a74a'):
        sources = json.loads((online/(suffix+'-sources.json')).read_text())
        items.append(dict(name='online-wc-'+suffix, session_id='online-wc-'+suffix,
            head=max(e['seq'] for e in sources), sources=sources,
            origin='Actual online Worker authorized source snapshot; original gaps retained'))
    for item in items:
        seqs = [e['seq'] for e in item['sources']]
        if seqs != sorted(set(seqs)):
            raise ValueError('Invalid source ordering')
        if max(len(e['text'].encode()) for e in item['sources']) > 32768:
            raise ValueError('Source exceeds production bound; do not truncate')
    text = json.dumps(items, ensure_ascii=False, indent=2)+'\n'
    (out/'input.json').write_text(text)
    (out/'input.sha256').write_text(hashlib.sha256(text.encode()).hexdigest()+'\n')
    return items


def normalize(name, session, events, origin):
    sources = []
    for e in events:
        visibility = e['visibility']
        # No owner/domain metadata in old exports: derive visibility lanes only.
        # Named visibility includes the speaker; never fabricate trusted readers.
        audience = {'kind':'public'} if visibility['kind'] == 'public' else {
            'kind':'named', 'to':sorted(set(visibility['to']) | {e['speaker']})}
        lane = json.dumps([None, 'offline-chat', audience],ensure_ascii=False,sort_keys=True)
        sources.append(dict(event_id=e['event_id'], seq=e['seq'], speaker=e['speaker'], text=e['text'],
            lane=lane, occurred_at=int(datetime.fromisoformat(e['occurred_at']).timestamp()*1000)))
    return dict(name=name, session_id=session, head=max(e['seq'] for e in sources), sources=sources, origin=origin)


if __name__ == '__main__':
    p = argparse.ArgumentParser()
    p.add_argument('--main',required=True)
    p.add_argument('--output',required=True)
    a = p.parse_args()
    for item in prepare(a.main,a.output):
        print(item['name'],len(item['sources']),'sources; head',item['head'])
