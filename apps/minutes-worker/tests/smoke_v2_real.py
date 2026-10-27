"""One selected scheme, synthetic source stream, all real calls retained privately."""
import argparse
from dataclasses import asdict, replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from minutes_worker import brief, constraint_items, constraint_item_updates, retrieval
from minutes_worker.model import Model, retry
from minutes_worker.retrieval_models import Snapshot, Source, Evidence
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store


def dump(path,value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=asdict)+'\n')


class Audit:
    def __init__(self,model,root):
        self.model,self.root,self.calls=model,root,[]

    def complete(self,messages):
        record=dict(messages=[asdict(m) for m in messages],started=time.time())
        self.calls.append(record)
        try:
            record['response']=self.model.complete(messages)
            return record['response']
        except Exception as error:
            record['error_type']=type(error).__name__
            raise
        finally:
            record['seconds']=round(time.time()-record['started'],3)
            dump(self.root/'calls.json',self.calls)


def run(args):
    os.umask(0o077)
    root=Path(args.output);root.mkdir(parents=True,exist_ok=False)
    for line in Path(args.env_file).read_text().splitlines():
        key,sep,value=line.strip().removeprefix('export ').partition('=')
        if sep and key in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(key,value.strip().strip('"').strip("'"))
    model=Model.from_env();audit=Audit(model,root)
    texts=[('public','本次采购上限800元，必须含税，运费不超过40元。'),
           ('private','对A明确：采购上限改为900元，其他要求不变。'),
           ('public','负责人共同决定：采购上限统一为1000元，替代此前所有上限约定，其他要求不变。'),
           ('public','小林报告：外箱检查通过，内衬尚未检查。'),
           ('public','请小周在周五前提交内衬检查结果。'),
           ('public','小周报告：内衬检查已经完成，通过。')]
    events=[dict(event_id='m'+str(i),seq=i,speaker='负责人' if i<4 else '小周' if i==6 else '小林',
                 text=t,lane=lane,reference_readers=['A'] if lane=='private' else ['A','B'],
                 occurred_at=1793059200000+i*1000) for i,(lane,t) in enumerate(texts,1)]
    code=Path(__file__).parents[1]/'minutes_worker'
    dump(root/'manifest.json',dict(scheme='minutes-v2',model=model.model,temperature=0,max_tokens=8192,
                                   sources=events,code_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(code.iterdir()) if p.is_file()}))
    def drain(runtime,key):
        for _ in range(100):
            if not runtime.step(key):return
        raise RuntimeError('Smoke stream did not settle')
    def page(key,rows,after,completed=False):
        end=rows[-1]['seq'] if rows else after
        return dict(view_key=key,session_id='synthetic-v2',after_seq=after,scanned_through_seq=end,
                    head_seq=end,completed=completed,events=rows)
    with tempfile.TemporaryDirectory() as folder:
        store=Store(str(Path(folder)/'state.sqlite'));runtime=Runtime(store,audit)
        try:
            key='a'*64;checkpoints=[]
            for rows,after in [(events[:5],0),(events[5:],5)]:
                store.ingest(page(key,rows,after));drain(runtime,key);checkpoints.append(store.response(key))
                dump(root/'minutes.json',checkpoints)
                if checkpoints[-1]['status'].startswith('failed'):raise RuntimeError('Minutes generation failed')
            calls_before_flush=len(audit.calls)
            store.ingest(page(key,[],6,True));drain(runtime,key);checkpoints.append(store.response(key))
            dump(root/'minutes.json',checkpoints)
            if checkpoints[-1]['status']!='complete' or len(audit.calls)!=calls_before_flush:
                raise RuntimeError('Final flush failed or unexpectedly called model')
            evidence=store.evidence(key,limit=1000);dump(root/'evidence.json',evidence)
            bot_key='b'*64
            brief.prepare(store,dict(view_key=bot_key,bot_id='A',cutoff_seq=6))
            store.ingest(page(bot_key,events,0,True));drain(runtime,bot_key)
            result=brief.read(store,bot_key);dump(root/'brief.json',result)
            if result['status']!='ready':raise RuntimeError('Bot brief generation failed')
            sources=tuple(Source(e['event_id'],e['seq'],e['speaker'],e['text'],datetime.fromtimestamp(e['occurred_at']/1000,timezone.utc).isoformat()) for e in events)
            es=tuple(Evidence(e['evidence_id'],e['statement'],e['detail'] or '',e['statement_type'],tuple(e['source_event_ids']),tuple(e['context_event_ids'])) for e in evidence)
            snapshot=Snapshot('synthetic-v2','A','grant-A',6,6,frozenset(e['event_id'] for e in events),sources,es)
            ledger=constraint_items.ItemLedger(snapshot.session_id,0);batches={}
            for e in evidence:batches.setdefault(e['source_seq'],[]).append(e['evidence_id'])
            for ids in batches.values():
                previous=ledger
                ledger=retry(audit,constraint_item_updates.messages(previous,snapshot,tuple(ids)),
                             lambda text:constraint_item_updates.parse(previous,snapshot,tuple(ids),text))
                dump(root/'constraint-versions.json',asdict(ledger))
            views={}
            for name,allowed in [('A',snapshot.authorized_event_ids),('B',frozenset(e['event_id'] for e in events if e['lane']=='public'))]:
                view=replace(snapshot,view_id=name,authorized_event_ids=allowed)
                views[name]=constraint_items.retrieve(ledger,view,'采购 上限 含税 运费',5000)
            dump(root/'current-views.json',views)
            dump(root/'history.json',retrieval.retrieve(snapshot,'采购 内衬').payload())
            dump(root/'result.json',dict(status='complete',model=model.model,calls=len(audit.calls),evidence_count=len(evidence),
                                        note='Protocol/run completion only; inspect semantic quality separately.'))
            print(json.dumps(dict(status='complete',calls=len(audit.calls),evidence=len(evidence))))
        finally:
            store.db.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file',required=True);parser.add_argument('--output',required=True)
    run(parser.parse_args())
