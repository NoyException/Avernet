"""Opt-in real-model Bot brief probe over synthetic BCS-authorized Bot pages."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from minutes_worker import brief
from minutes_worker.model import Model
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store


def run(args):
    for line in Path(args.env_file).read_text().splitlines():
        key, sep, value = line.strip().removeprefix('export ').partition('=')
        if sep and key in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))
    model = Model.from_env()
    pages = {r['name']:r['page'] for r in map(json.loads,Path(args.pages).read_text().splitlines())}
    if set(pages) != {'mw-worker','mw-manager'}:
        raise ValueError('Expected synthetic Bot projections exported by BCS tests')
    results = []
    with tempfile.TemporaryDirectory() as folder:
        store = Store(str(Path(folder)/'brief.sqlite'))
        runtime = Runtime(store,model)
        for name, original in pages.items():
            page = dict(original)
            key = hashlib.sha256((name+page['view_key']).encode()).hexdigest()
            page.update(view_key=key, completed=True)
            bot = 'worker-a' if name == 'mw-worker' else 'mgr'
            brief.prepare(store,dict(view_key=key,bot_id=bot,cutoff_seq=page['head_seq']))
            store.ingest(page)
            start = time.monotonic()
            for _ in range(100):
                if not runtime.step(key):
                    break
            result = brief.read(store,key)
            evidence = store.evidence(key,limit=1000)
            results.append(dict(name=name,sources=page['events'],evidence=evidence,result=result,elapsed_s=round(time.monotonic()-start,2)))
            Path(args.output).write_text(json.dumps(dict(model=model.model,results=results),ensure_ascii=False,indent=2)+'\n')
            print(json.dumps(dict(name=name,status=result['status'],evidence=len(evidence)),ensure_ascii=False),flush=True)
            if result['status'] != 'ready':
                raise RuntimeError('Real-model brief failed; inspect private artifact')
            if name == 'mw-worker' and ('worker-b' in json.dumps(result,ensure_ascii=False) or '另一Worker' in result['markdown']):
                raise RuntimeError('Unexpected hidden Worker content in brief')
        store.db.close()

if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--env-file', required=True)
    parser.add_argument('--pages', required=True)
    parser.add_argument('--output', required=True)
    run(parser.parse_args())
