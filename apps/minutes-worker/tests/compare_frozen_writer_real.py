"""Writer-only comparison over byte-identical frozen Evidence; no extraction."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
import analyze_reference_pipeline as analysis
from compare_matter_extraction_real import digest
from compare_reference_pipeline_real import Audit, dump
from minutes_worker import reference, runtime as runtime_module
from minutes_worker.model import Model
from minutes_worker.store import Store, encode


def replay_frozen(source, arm, writer, config, output):
    if source['final']['status'] != 'complete':
        raise ValueError('Frozen incomplete stream must not be presented as full history')
    destination=Path(output)/arm/(source['name']+'.json')
    destination.parent.mkdir(parents=True,exist_ok=True)
    frozen=dict(name=source['name'],sources=source['sources'],evidence=source['evidence'])
    input_hash=digest(json.dumps(frozen,sort_keys=True))
    if destination.exists():
        old=json.loads(destination.read_text())
        if old['input_sha256']!=input_hash or old['writer_sha256']!=digest(writer):
            raise ValueError('Existing output belongs to another experiment')
        return dict(name=source['name'],arm=arm,metrics=old['metrics'])
    key=digest(source['name'])
    audit=Audit(Model(*config));checkpoints=[]
    with tempfile.TemporaryDirectory() as folder:
        store=Store(str(Path(folder)/'run.sqlite'))
        try:
            events=source['sources'];head=max(e['seq'] for e in events);after=0
            for start in range(0,len(events),20):
                batch=events[start:start+20];end=batch[-1]['seq']
                store.ingest(dict(view_key=key,session_id=source['name'],after_seq=after,
                    scanned_through_seq=end,head_seq=head,completed=end==head,events=batch))
                after=end
            # Test composition root injects accepted frozen Evidence only. No
            # source is passed to the model and no production extraction runs.
            with store.lock,store.db:
                for ordinal,e in enumerate(source['evidence'],1):
                    store.db.execute('INSERT INTO evidence VALUES(?,?,?,?)',
                                     (key,ordinal,e['source_seq'],encode(e)))
                store.db.execute("UPDATE views SET extracted=?,status='writing' WHERE view_key=?",(head,key))
            runtime=runtime_module.Runtime(store,audit,extraction_policy=reference.CONTIGUOUS)
            with patch.object(runtime_module,'WRITER_SYSTEM',writer):
                for _ in range(4000):
                    advanced=runtime.step(key);current=store.response(key)
                    if not checkpoints or checkpoints[-1]!=current:checkpoints.append(current)
                    if not advanced:break
                else:raise RuntimeError('Bounded processing did not drain')
            final=store.response(key)
            result=dict(name=source['name'],origin='Frozen Evidence from preceding matter-v1 candidate',
                arm=arm,actor='human-full-offline',input_sha256=input_hash,writer_sha256=digest(writer),
                sources=events,evidence=store.evidence(key,limit=10001),checkpoints=checkpoints,
                final=final,calls=audit.calls)
            result['metrics']=dict(calls=len(audit.calls),human_pipeline_calls=len(audit.calls),
                response_errors=sum('error_type' in c for c in audit.calls),
                input_message_bytes=sum(len(json.dumps(c['messages'],ensure_ascii=False).encode()) for c in audit.calls))
            with patch.object(analysis,'WRITER_SYSTEM',writer):result['metrics']=analysis.measure(result)
            result['metrics'].update(extraction_calls=0,writer_calls=len(audit.calls),
                evidence_content_characters=sum(len(e['statement'])+len(e['detail'] or '') for e in result['evidence']),
                fixed_prefix_monotonic=all(b['fixed_markdown'].startswith(a['fixed_markdown']) for a,b in zip(checkpoints,checkpoints[1:])),
                source_order_monotonic=all(b['rendered_through_seq']>=a['rendered_through_seq'] for a,b in zip(checkpoints,checkpoints[1:])))
            dump(destination,result)
            destination.with_suffix('.md').write_text(final['fixed_markdown']+final['editable_markdown']+'\n')
        finally:store.db.close()
    print(source['name'],arm,final['status'],'writer calls',len(audit.calls),flush=True)
    return dict(name=source['name'],arm=arm,metrics=result['metrics'])


def run(args):
    os.umask(0o077)
    for line in Path(args.env_file).read_text().splitlines():
        k,sep,v=line.strip().removeprefix('export ').partition('=')
        if sep and k in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(k,v.strip().strip('"').strip("'"))
    model=Model.from_env();config=(model.url,model.api_key,model.model)
    sources=[json.loads(p.read_text()) for p in sorted(Path(args.frozen).glob('*.json'))]
    excluded=[s['name'] for s in sources if s['final']['status']!='complete']
    sources=[s for s in sources if s['final']['status']=='complete']
    if not sources:raise ValueError('No complete frozen streams')
    writers=dict(baseline=Path(args.baseline_writer).read_text(),candidate=Path(args.candidate_writer).read_text())
    output=Path(args.output);output.mkdir(parents=True,exist_ok=True)
    dump(output/'run-manifest.json',dict(model=model.model,scope='Writer-only frozen Evidence replay, not end-to-end',
        excluded_incomplete=excluded,rounds=1,writer_sha256={k:digest(v) for k,v in writers.items()}))
    for arm,writer in writers.items():(output/(arm+'-writer.txt')).write_text(writer)
    rows=[]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        tasks=[pool.submit(replay_frozen,s,arm,w,config,str(output))
               for i,s in enumerate(sources) for arm,w in (list(writers.items()) if i%2==0 else list(writers.items())[::-1])]
        for task in as_completed(tasks):
            rows.append(task.result());dump(output/'metrics.json',sorted(rows,key=lambda r:(r['name'],r['arm'])))
    return 0 if all(r['metrics']['status']=='complete' for r in rows) else 1


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for key in ('frozen','env-file','output','baseline-writer','candidate-writer'):p.add_argument('--'+key,required=True)
    p.add_argument('--workers',type=int,default=4)
    raise SystemExit(run(p.parse_args()))
