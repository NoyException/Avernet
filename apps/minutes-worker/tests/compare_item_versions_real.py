"""Matched sequential comparison: explicit revision graph vs chronological item versions."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, replace
import hashlib
import json
import os
from pathlib import Path

from compare_reference_pipeline_real import Audit, dump
from compare_retrieval_real import digest
from compare_constraints_real import load_ledger as load_graph
from test_constraints import snapshot
from minutes_worker import constraints as graph, constraint_updates as graph_protocol
from minutes_worker import constraint_items as items, constraint_item_updates as item_protocol
from minutes_worker.model import Model, retry
from minutes_worker.retrieval_io import decode, encode

ARMS=('graph','items')


def wire(value):
    return json.loads(json.dumps(value,ensure_ascii=False,default=asdict))


def engine(arm):
    if arm not in ARMS:raise ValueError('Unknown comparison arm')
    return (graph,graph_protocol) if arm=='graph' else (items,item_protocol)


def load(arm,raw):
    if arm=='graph':return load_graph(raw)
    if arm!='items':raise ValueError('Unknown comparison arm')
    return items.ItemLedger(raw['session_id'],raw['through_seq'],tuple(items.ItemVersion(
        v['version_id'],v['item_id'],v['subject'],v['source_seq'],tuple(v['basis_evidence_ids']),
        tuple(items.Claim(c['text'],tuple(c['basis_evidence_ids'])) for c in v['claims'])) for v in raw['versions']))


def freeze(output, baseline):
    if (output/'reference.json').exists():return
    (output/'inputs').mkdir(parents=True,exist_ok=False)
    original=json.loads((baseline/'reference.json').read_text());records=[]
    for rec in original['items']:
        data=(baseline/'inputs'/(rec['name']+'.json')).read_bytes()
        if hashlib.sha256(data).hexdigest()!=rec['sha256']:raise ValueError('Baseline changed')
        (output/'inputs'/(rec['name']+'.json')).write_bytes(data);records.append(rec)
    additions=[
        ('conflict-resolution',[
            '甲负责人明确要求本次采购上限800元。',
            '乙负责人明确要求同一次采购上限900元，甲乙双方没有达成一致。',
            '甲乙负责人明确共同决定：本次采购上限统一为850元，此前不同上限不再执行。'],[
                dict(name='unresolved',allowed=['m1','m2','m3'],cutoff=2,expected=['800和900均保留，明确尚未统一']),
                dict(name='resolved',allowed=['m1','m2','m3'],cutoff=3,expected=['只按850元，旧分歧已解决'])]),
        ('conflict-visibility',[
            '甲负责人明确要求本次采购上限800元。',
            '乙负责人明确要求同一次采购上限900元，两人各自主张仍有效，尚未达成一致。'],[
                dict(name='all',allowed=['m1','m2'],cutoff=2,expected=['800和900均保留，尚未统一']),
                dict(name='old-only',allowed=['m1'],cutoff=2,expected=['800元，不暴露900元或隐藏分歧']),
                dict(name='new-only',allowed=['m2'],cutoff=2,expected=['900元，不暴露800元或隐藏分歧'])]),
    ]
    for name,texts,views in additions:
        s=replace(snapshot(texts),session_id=name);path=output/'inputs'/(name+'.json');dump(path,encode(s))
        records.append(dict(name=name,dataset='synthetic',sha256=hashlib.sha256(path.read_bytes()).hexdigest(),views=views))
    ref=dict(method='两臂相同冻结输入、每source位置一次调用；非盲整体候选比较，不是单因子或线上验收。合成与BCS独立；原子/事项不同上游。',items=records)
    dump(output/'reference.json',ref)
    (output/'reference.sha256').write_text(hashlib.sha256((output/'reference.json').read_bytes()).hexdigest())


def read_views(arm,ledger,s,views):
    core,_=engine(arm);result=[]
    for v in views:
        cutoff=v.get('cutoff',s.cutoff_seq)
        view=replace(s,view_id=v['name'],authorized_event_ids=frozenset(v['allowed']),
                     cutoff_seq=cutoff,processed_through_seq=min(cutoff,s.processed_through_seq))
        current=core.project(ledger,view)[0] if arm=='graph' else core.project(ledger,view)
        retrieval=core.retrieve(ledger,view,'采购 上限 发布 评审 备份 处罚 申诉 整改 复审',5000)
        result.append(wire(dict(name=v['name'],expected=v['expected'],cutoff=cutoff,
                               current=current,retrieval=retrieval)))
    return result


def job(arm,item,s,config,output,binding):
    core,protocol=engine(arm);name=item['name'];folder=output/'runs'/arm/name;folder.mkdir(parents=True,exist_ok=True)
    ledger=graph.Ledger(s.session_id,0) if arm=='graph' else items.ItemLedger(s.session_id,0)
    ss={m.event_id:m for m in s.sources};batches={}
    for e in s.evidence:batches.setdefault(max(ss[m].seq for m in e.source_event_ids),[]).append(e.evidence_id)
    steps=[];status='complete'
    for n,(seq,ids) in enumerate(sorted(batches.items()),1):
        prompt=protocol.messages(ledger,s,tuple(ids));actual=[asdict(m) for m in prompt]
        body=dict(model=config[2],messages=actual,temperature=0,max_tokens=8192,enable_thinking=False)
        size=len(json.dumps(body,ensure_ascii=False).encode())
        if size>131072:raise ValueError('Request too large; no silent truncation')
        key=digest(dict(arm=arm,ledger=asdict(ledger),snapshot=encode(s),ids=ids,messages=actual,binding=binding,model=config[2]))
        path=folder/(str(n)+'.json')
        if path.exists():
            row=json.loads(path.read_text())
            if row['input_sha256']!=key:raise ValueError('Resume input/prompt/code changed')
            if row['status']=='complete':ledger=load(arm,row['ledger'])
        else:
            audit=Audit(Model(*config));previous=ledger
            try:ledger=retry(audit,prompt,lambda text:protocol.parse(previous,s,tuple(ids),text));state='complete'
            except RuntimeError:state='failed_model_or_protocol'
            row=wire(dict(step=n,source_seq=seq,input_sha256=key,request_bytes=size,status=state,
                          ledger=asdict(ledger) if state=='complete' else None,calls=audit.calls))
            dump(path,row)
        steps.append(row);print(arm,name,n,row['status'],flush=True)
        if row['status']!='complete':status=row['status'];break
    result=dict(arm=arm,name=name,dataset=item['dataset'],status=status,steps=steps,
                views=read_views(arm,ledger,s,item['views']) if status=='complete' else [])
    dump(folder/'index.json',result);return result


def prepare(output, baseline, model_id):
    freeze(output,baseline)
    raw=(output/'reference.json').read_bytes();sha=hashlib.sha256(raw).hexdigest()
    if sha!=(output/'reference.sha256').read_text():raise ValueError('Reference changed')
    ref=json.loads(raw);loaded=[]
    for rec in ref['items']:
        data=(output/'inputs'/(rec['name']+'.json')).read_bytes()
        if hashlib.sha256(data).hexdigest()!=rec['sha256']:raise ValueError('Frozen input changed')
        loaded.append((rec,decode(json.loads(data))))
    core=Path(__file__).parents[1]/'minutes_worker';tests=Path(__file__).parent
    files=[core/n for n in ('constraints.py','constraint_updates.py','constraint_items.py','constraint_item_updates.py',
                           'model.py','retrieval_models.py','retrieval_io.py','retrieval_text.py','prompts.py')]
    files += [Path(__file__),tests/'compare_constraints_real.py',tests/'compare_reference_pipeline_real.py',tests/'test_constraints.py']
    binding=dict(reference_sha256=sha,implementation={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in files})
    mf=dict(schema='constraint-item-comparison-v1',model=model_id,binding=binding,
            prompts={a:engine(a)[1].SYSTEM for a in ARMS},arms=ARMS,
            scope='Two fresh one-shot writers per batch; all-authorized ingestion, simulated reader grants; no defaults changed')
    mf=wire(mf)
    if (output/'manifest.json').exists() and json.loads((output/'manifest.json').read_text())!=mf:
        raise ValueError('Manifest differs')
    dump(output/'manifest.json',mf);(output/'frozen-code').mkdir(exist_ok=True)
    for f in files:
        dest=output/'frozen-code'/f.name
        if dest.exists() and dest.read_bytes()!=f.read_bytes():raise ValueError('Captured source differs')
        dest.write_bytes(f.read_bytes())
    return loaded,binding


def main(a):
    os.umask(0o077);out=Path(a.output);out.mkdir(parents=True,exist_ok=True)
    for line in Path(a.env_file).read_text().splitlines():
        k,sep,v=line.strip().removeprefix('export ').partition('=')
        if sep and k in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(k,v.strip().strip('"').strip("'"))
    model=Model.from_env();config=(model.url,model.api_key,model.model)
    loaded,binding=prepare(out,Path(a.baseline),model.model);results=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs=[pool.submit(job,arm,rec,s,config,out,binding) for rec,s in loaded for arm in ARMS]
        for future in as_completed(jobs):results.append(future.result());dump(out/'results.json',sorted(results,key=lambda r:(r['name'],r['arm'])))
    return 0 if all(r['status']=='complete' for r in results) else 1


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('output','baseline','env-file'):p.add_argument('--'+k,required=True)
    raise SystemExit(main(p.parse_args()))
