"""Opt-in real-model probe over synthetic pages exported by BCS permission tests.

BCS_MINUTES_SYNTHETIC_PAGES=/tmp/pages.jsonl cargo test -p bcs-message minutes -- --test-threads=1
PYTHONPATH=. python3.12 tests/smoke_collaboration_real.py --pages /tmp/pages.jsonl --env-file ... --output ...
This exercises BCS projection -> real extraction/writing, not live Bot orchestration.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
from minutes_worker.model import Model
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store


def run(args):
    for line in Path(args.env_file).read_text().splitlines():
        key, sep, value = line.strip().removeprefix('export ').partition('=')
        if sep and key in {'OPENCLAW_OPENAI_BASE_URL', 'OPENCLAW_OPENAI_API_KEY', 'OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))
    model = Model.from_env()
    results = []
    pages = [json.loads(line) for line in Path(args.pages).read_text().splitlines() if line.strip()]
    if {item['name'] for item in pages} != {'mw-full', 'mw-participant', 'sm-full', 'sm-participant'}:
        raise ValueError('Expected four freshly exported synthetic BCS views')
    with tempfile.TemporaryDirectory() as folder:
        store = Store(str(Path(folder) / 'probe.sqlite'))
        runtime = Runtime(store, model)
        for item in pages:
            page = dict(item['page'])
            key = hashlib.sha256((item['name'] + page['view_key']).encode()).hexdigest()
            page['view_key'] = key
            store.ingest(page)
            for _ in range(100):
                if not runtime.step(key):
                    break
            live = store.response(key)
            # A whole-Session END, not a node/run status: drains then freezes with no model call.
            store.ingest(dict(page, after_seq=page['scanned_through_seq'], events=[], completed=True))
            for _ in range(100):
                if not runtime.step(key):
                    break
            final = store.response(key)
            results.append(dict(name=item['name'], sources=page['events'], live=live,
                                final=final, evidence=store.evidence(key, 0, 100)))
            Path(args.output).write_text(json.dumps(dict(model=model.model, results=results), ensure_ascii=False, indent=2) + '\n')
            print(json.dumps(dict(name=item['name'], sources=len(page['events']),
                                  evidence=final['evidence_count'], status=final['status']), ensure_ascii=False), flush=True)
            if final['status'] != 'complete' or final['editable_markdown'] or final['rendered_through_seq'] != page['head_seq']:
                raise RuntimeError('Probe did not drain; inspect saved output')
        store.db.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--pages', required=True)
    parser.add_argument('--env-file', required=True)
    parser.add_argument('--output', required=True)
    run(parser.parse_args())
