"""Opt-in real-model paired replay of permission-projected pages. No service restart.

Compare real source streams under old/new extraction, then run the unchanged
human writer and matter handover over exactly those extracted Evidences.
Artifacts retain every request/reply, including failed/rejected candidates.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time
from minutes_worker import brief, brief_matters, reference
from minutes_worker.model import Model
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store, encode


class Audit:
    def __init__(self, model):
        self.model, self.calls = model, []

    def complete(self, messages):
        call = dict(messages=[asdict(m) for m in messages], started=time.time())
        self.calls.append(call)
        try:
            result = self.model.complete(messages)
            call['response'] = result
            return result
        except Exception as error:
            call['error_type'] = type(error).__name__
            raise
        finally:
            call['seconds'] = round(time.time()-call['started'], 3)


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n')


def run_one(item, policy, repeat, model, output):
    name = item['name']
    destination = output / f'{name}-{policy}-r{repeat}.json'
    if destination.exists():
        return json.loads(destination.read_text())
    key = hashlib.sha256(f'{name}:{policy}:{repeat}'.encode()).hexdigest()
    pages = item['pages']
    sources = [e for page in pages for e in page['events']]
    head = pages[-1]['head_seq']
    audit = Audit(model)
    checkpoints = []
    with tempfile.TemporaryDirectory() as folder:
        store = Store(str(Path(folder)/'run.sqlite'))
        runtime = Runtime(store, audit, extraction_policy=policy)
        def drain():
            for _ in range(2000):
                if not runtime.step(key):
                    return
            raise RuntimeError('Bounded processing did not drain')
        def feed(after, scanned, events, completed=False):
            store.ingest(dict(view_key=key,session_id=pages[0]['session_id'],after_seq=after,
                              scanned_through_seq=scanned,head_seq=head,completed=completed,events=events))
            drain()
            checkpoints.append(store.response(key))
        for after in range(0,head,5):
            end=min(after+5,head)
            feed(after,end,[e for e in sources if after<e['seq']<=end])
        feed(head,head,[],True)
        evidence=store.evidence(key,limit=2001)
        final=store.response(key)
        human_calls=len(audit.calls)
        result=dict(name=name,actor=item['actor'],policy=policy,repeat=repeat,sources=sources,
                    evidence=evidence,checkpoints=checkpoints,final=final)
        if final['status']=='complete':
            # Same frozen Evidence, separate job: this does not pretend that a
            # summary for one principal is automatically injected into another.
            bk=hashlib.sha256((key+':brief').encode()).hexdigest()
            brief.prepare(store,dict(view_key=bk,bot_id=item['actor'],cutoff_seq=head,protocol=brief_matters.PROTOCOL))
            for after in range(0,head,20):
                end=min(after+20,head)
                store.ingest(dict(view_key=bk,session_id=pages[0]['session_id'],after_seq=after,
                                 scanned_through_seq=end,head_seq=head,completed=end==head,
                                 events=[e for e in sources if after<e['seq']<=end]))
            with store.lock,store.db:
                for i,e in enumerate(evidence,1):
                    store.db.execute('INSERT INTO evidence VALUES(?,?,?,?)',(bk,i,e['source_seq'],encode(e)))
                store.db.execute('UPDATE views SET extracted=? WHERE view_key=?',(head,bk))
            for _ in range(10):
                if not runtime.step(bk):break
            result['brief']=brief.read(store,bk)
        result['calls']=audit.calls
        result['metrics']=dict(calls=len(audit.calls),human_pipeline_calls=human_calls,
            response_errors=sum('error_type' in c for c in audit.calls),
            input_message_bytes=sum(len(json.dumps(c['messages'],ensure_ascii=False).encode()) for c in audit.calls),
            model_seconds=round(sum(c['seconds'] for c in audit.calls),3))
        store.db.close()
    dump(destination,result)
    print(name,policy,'round',repeat,'status',final['status'],'evidence',len(evidence),'calls',len(audit.calls),flush=True)
    return result


def run(args):
    os.umask(0o077)
    for line in Path(args.env_file).read_text().splitlines():
        key,sep,value=line.strip().removeprefix('export ').partition('=')
        if sep and key in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(key,value.strip().strip('"').strip("'"))
    model=Model.from_env()
    items=[json.loads(line) for line in Path(args.pages).read_text().splitlines() if line.strip()]
    if len({i['name'] for i in items})!=len(items):raise ValueError('Duplicate stream export')
    output=Path(args.output);output.mkdir(parents=True,exist_ok=True)
    dump(output/'input-pages.json',items)
    jobs=[(item,policy,repeat) for item in items for policy in args.policies
          for repeat in range(1,args.rounds+1)]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        futures=[pool.submit(run_one,item,policy,repeat,model,output) for item,policy,repeat in jobs]
        results=[f.result() for f in futures]
    dump(output/'report.json',dict(model=model.model,rounds=args.rounds,results=results,
         scope='Production BCS core permission projection -> production Worker paired replay; not a deployment E2E'))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--pages',required=True)
    parser.add_argument('--env-file',required=True)
    parser.add_argument('--output',required=True)
    parser.add_argument('--rounds',type=int,default=1)
    parser.add_argument('--workers',type=int,default=3)
    parser.add_argument('--policies', nargs='+', choices=[reference.LEGACY,reference.CANDIDATE,reference.CONTIGUOUS], default=[reference.LEGACY,reference.CANDIDATE])
    run(parser.parse_args())
