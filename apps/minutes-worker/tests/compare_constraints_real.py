"""Sequential real-model constraint writing; frozen scenarios, no online deployment."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path

from compare_reference_pipeline_real import Audit, dump
from compare_retrieval_real import digest
from minutes_worker.constraints import Ledger, project, retrieve
from minutes_worker.constraint_updates import messages, parse, SYSTEM
from minutes_worker.model import Model, retry
from minutes_worker.retrieval_io import encode, decode
from test_constraints import snapshot
from dataclasses import replace


def definitions():
    return [
        ('partial',['采购上限800元，必须含税，运费不超过40元。','采购上限明确改为900元，其他要求不变。'],
         [('all',[1,2],['上限900元','必须含税','运费上限40元'])]),
        ('proposal',['采购上限确定为800元。','同事建议改为1000元，负责人尚未批准。'],
         [('all',[1,2],['上限800元；1000元不是生效要求'])]),
        ('repost',['采购上限确定为800元。','负责人明确将采购上限改为900元。','有人引用早期记录：“采购上限800元”，只是回顾旧记录，不是新决定。'],
         [('all',[1,2,3],['上限900元，不复活800元'])]),
        ('withdraw',['本次发布必须先完成安全评审，且必须先备份。','负责人明确撤销本次发布的安全评审要求，备份要求仍然有效。'],
         [('all',[1,2],['必须备份；安全评审要求解除']),('old',[1],['安全评审和备份均保留'])]),
        ('branches',['采购上限确定为800元。','负责人对A明确：采购上限改为900元。','负责人对B明确：采购上限改为850元；未声明与A的约定达成一致。'],
         [('A',[1,2],['900元']),('B',[1,3],['850元']),('all',[1,2,3],['900元和850元分支均保留，不选最新赢家']),('public',[1],['800元'])]),
        ('public-reset',['采购上限确定为800元。','私下明确：采购上限改为900元。','公开明确通知：本次采购上限统一改为1000元，替代此前所有采购上限约定。'],
         [('all',[1,2,3],['1000元']),('public',[1,3],['1000元，不残留800元'])]),
        ('private-premise',['采购上限确定为800元。','私下明确：采购上限改为900元。','在刚才约定的采购上限基础上增加100元，其他不变。'],
         [('all',[1,2,3],['1000元']),('public',[1,3],['800元；不能用私下900元推导公开1000元'])]),
    ]


def freeze(output, bcs_inputs):
    if (output/'reference.json').exists():return
    (output/'inputs').mkdir(parents=True,exist_ok=False)
    items=[]
    for name,texts,views in definitions():
        s=snapshot(texts)
        if name=='private-premise':
            evs=(*s.evidence[:2],replace(s.evidence[2],context_event_ids=('m2',)))
            s=replace(s,evidence=evs)
        s=replace(s,session_id=name)
        path=output/'inputs'/(name+'.json');dump(path,encode(s))
        items.append(dict(name=name,dataset='synthetic',sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                          views=[dict(name=n,allowed=['m'+str(i) for i in ids],expected=expected) for n,ids,expected in views]))
    if bcs_inputs:
        for grain in ('atomic','matter'):
            name='bcs-07-'+grain;src=Path(bcs_inputs)/(name+'.json');raw=src.read_bytes()
            (output/'inputs'/(name+'.json')).write_bytes(raw)
            s=decode(json.loads(raw))
            items.append(dict(name=name,dataset='bcs',sha256=hashlib.sha256(raw).hexdigest(),views=[dict(
                name='all',allowed=sorted(s.authorized_event_ids),expected=[
                '决策单18200004不支持整改','申诉有效期3650天、次数3','默认需要复审，复审人为423008，备注high时需要复审；勿把自我介绍报告写成义务'])]))
    dump(output/'reference.json',dict(method='调用前冻结；合成压力测试单列，BCS07已见数据非盲选点；不作全库召回或生产验收',items=items))
    (output/'reference.sha256').write_text(hashlib.sha256((output/'reference.json').read_bytes()).hexdigest())


def load_ledger(raw):
    from minutes_worker.constraints import Version, Revision
    return Ledger(raw['session_id'],raw['through_seq'],
                  tuple(Version(v['version_id'],v['subject'],v['text'],tuple(v['basis_evidence_ids'])) for v in raw['versions']),
                  tuple(Revision(r['revision_id'],tuple(r['target_ids']),r['replacement_id'],tuple(r['basis_evidence_ids'])) for r in raw['revisions']))


def job(item,s,config,output,binding):
    folder=output/'runs'/item['name'];folder.mkdir(parents=True,exist_ok=True)
    g=Ledger(s.session_id,0);ss={m.event_id:m for m in s.sources}
    def pos(e):return max(ss[i].seq for i in e.source_event_ids)
    batches={}
    for e in s.evidence:batches.setdefault(pos(e),[]).append(e.evidence_id)
    steps=[];status='complete'
    for n,(seq,ids) in enumerate(sorted(batches.items()),1):
        prompt=messages(g,s,tuple(ids));wire=[asdict(m) for m in prompt]
        size=len(json.dumps(dict(model=config[2],messages=wire,temperature=0,max_tokens=8192,enable_thinking=False),ensure_ascii=False).encode())
        if size>131072:raise ValueError('Request cap exceeded; no truncation')
        key=digest(dict(ledger=asdict(g),snapshot=encode(s),ids=ids,messages=wire,binding=binding,model=config[2]))
        path=folder/(str(n)+'.json')
        if path.exists():
            result=json.loads(path.read_text())
            if result['input_sha256']!=key:raise ValueError('Resume binding changed')
            if result['status']=='complete':g=load_ledger(result['ledger'])
        else:
            audit=Audit(Model(*config));old=g
            try:g=retry(audit,prompt,lambda text:parse(old,s,tuple(ids),text));state='complete'
            except RuntimeError:state='failed_model_or_protocol'
            result=dict(step=n,source_seq=seq,input_sha256=key,request_bytes=size,status=state,
                        ledger=asdict(g) if state=='complete' else None,calls=audit.calls)
            result=asdict_result(result)
            dump(path,result)
        steps.append(result)
        print(item['name'],n,result['status'],flush=True)
        if result['status']!='complete':status=result['status'];break
    views=[]
    if status=='complete':
        for v in item['views']:
            view=replace(s,view_id=v['name'],authorized_event_ids=frozenset(v['allowed']))
            active,_,edges=project(g,view)
            views.append(dict(name=v['name'],expected=v['expected'],active=[asdict(x) for x in active],
                              visible_revisions=[asdict(r) for r in edges],
                              retrieval=asdict_result(retrieve(g,view,'采购 上限 发布 评审 备份 处罚 申诉 整改 复审',5000))))
    result=dict(name=item['name'],dataset=item['dataset'],status=status,steps=steps,views=views)
    dump(folder/'index.json',result);return result


def asdict_result(value):
    return json.loads(json.dumps(value,default=lambda x:asdict(x),ensure_ascii=False))


def main(a):
    os.umask(0o077);out=Path(a.output);out.mkdir(parents=True,exist_ok=True)
    freeze(out,a.bcs_inputs)
    raw=(out/'reference.json').read_bytes()
    if hashlib.sha256(raw).hexdigest()!=(out/'reference.sha256').read_text():raise ValueError('Reference changed')
    ref=json.loads(raw)
    for line in Path(a.env_file).read_text().splitlines():
        k,sep,v=line.strip().removeprefix('export ').partition('=')
        if sep and k in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(k,v.strip().strip('"').strip("'"))
    model=Model.from_env();config=(model.url,model.api_key,model.model)
    core=Path(__file__).parents[1]/'minutes_worker'
    files=[core/n for n in ('constraints.py','constraint_updates.py','model.py','retrieval_models.py','retrieval_io.py','retrieval_text.py')]
    files += [Path(__file__),Path(__file__).with_name('test_constraints.py'),Path(__file__).with_name('compare_reference_pipeline_real.py')]
    binding=dict(reference_sha256=hashlib.sha256(raw).hexdigest(),implementation={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in files})
    manifest=dict(model=model.model,binding=binding,system=SYSTEM,scope='Sequential offline writer, all-authorized ingestion, projected readers; no live integration')
    if (out/'manifest.json').exists() and json.loads((out/'manifest.json').read_text())!=manifest:raise ValueError('Manifest changed')
    dump(out/'manifest.json',manifest);items=[]
    for item in ref['items']:
        data=(out/'inputs'/(item['name']+'.json')).read_bytes()
        if hashlib.sha256(data).hexdigest()!=item['sha256']:raise ValueError('Input changed')
        items.append((item,decode(json.loads(data))))
    results=[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs=[pool.submit(job,i,s,config,out,binding) for i,s in items]
        for future in as_completed(jobs):results.append(future.result());dump(out/'results.json',sorted(results,key=lambda r:r['name']))
    return 0 if all(r['status']=='complete' for r in results) else 1


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',required=True);p.add_argument('--env-file',required=True);p.add_argument('--bcs-inputs',default='')
    raise SystemExit(main(p.parse_args()))
