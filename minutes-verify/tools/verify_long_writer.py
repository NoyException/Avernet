"""Measure bounded writer state over 10,004 scripted Evidence updates; no model I/O."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import time

from minutes_worker import writer
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store
from test_online import KEY, page
from writer_helpers import RollingModel, evidence, seed


def run(output):
    os.umask(0o077)
    output.mkdir(parents=True,exist_ok=False)
    store = Store(str(output/'state.sqlite'))
    model = RollingModel()
    start = time.monotonic()
    try:
        seed(store,[evidence(i) for i in range(1,10005)])
        runtime = Runtime(store,model)
        points = []
        for turn in range(1,5003):
            statements = []
            sampled = turn in (1,50,500,5002)
            if sampled:
                store.db.set_trace_callback(statements.append)
            assert runtime.step(KEY)
            if sampled:
                store.db.set_trace_callback(None)
                row = store.row(KEY)
                doc = json.loads(row['document'])
                points.append(dict(evidence_consumed=row['written'],active=len(doc['active']),
                    hot_bytes=len(row['document'].encode()),fixed_blocks=doc['fixed_count'],
                    select_count=sum(q.startswith('SELECT') for q in statements),
                    max_message_bytes=model.max_request_bytes))
        before = store.response(KEY)
        calls = model.calls
        store.ingest(page([],after=10004,completed=True))
        assert runtime.step(KEY) is False
        result = store.response(KEY)
        assert result['status']=='complete' and result['fixed_markdown'].count('## 事项')==10004
        assert result['fixed_markdown']==before['fixed_markdown']+before['editable_markdown']
        assert model.calls==calls
        code = Path(writer.__file__).resolve().parent
        summary = dict(status='complete',kind='scripted writer; preseeded Evidence, no extraction or real model',
            evidence=10004,writer_calls=model.calls,flush_calls=0,points=points,
            max_message_bytes=model.max_request_bytes,seconds=round(time.monotonic()-start,3),
            final_fixed_bytes=len(result['fixed_markdown'].encode()),
            code_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(code.iterdir()) if p.is_file()})
        (output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps({k:v for k,v in summary.items() if k!='code_sha256'}))
    finally:
        store.db.close()


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    run(parser.parse_args().output)
