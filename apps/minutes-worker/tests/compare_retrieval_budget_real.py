"""Fresh paired 2-granularity x 2-budget replay; frozen inputs and model prompt."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path
from minutes_worker.model import Model, retry
from minutes_worker.prompts import Message
from minutes_worker.retrieval import RetrievalTurn
from minutes_worker.retrieval_models import Budget
from minutes_worker.retrieval_io import decode, encode
from compare_reference_pipeline_real import Audit, dump
from compare_retrieval_real import BOT_SYSTEM, digest

POLICIES={'five':5,'chars':None}
GRAINS={'atomic':'baseline','matter':'candidate'}


def prepare(source,output,gold):
    if len(gold['cases'])!=9 or sum(len(c['points']) for c in gold['cases'].values())!=29:
        raise ValueError('Unexpected frozen annotation denominator')
    items=[]
    for case,annotation in gold['cases'].items():
        for grain,suffix in GRAINS.items():
            path=source/'relations'/(case+'-'+suffix+'.json')
            original=json.loads(path.read_text())
            if original['status']!='complete':raise ValueError('Incomplete frozen relation input')
            snap=original['snapshot'];snapshot=decode(snap)
            if digest(snap['sources'])!=annotation['source_sha256']:
                raise ValueError('Gold/source mismatch')
            dump(output/'inputs'/(case+'-'+grain+'.json'),snap)
            items.append((case,grain,annotation['question'],snapshot))
    return items


def replay(case,grain,policy,query,snapshot,config,output,code_hash):
    path=output/'runs'/(case+'-'+grain+'-'+policy+'.json')
    path.parent.mkdir(parents=True,exist_ok=True)
    memory=RetrievalTurn(snapshot,Budget(max_chars=3000,max_groups=POLICIES[policy])).automatic(query)
    if len(memory.rendered_context)>3000:raise ValueError('Actual injection exceeds budget')
    messages=[Message('system',BOT_SYSTEM)]
    if memory.rendered_context:messages.append(Message('user',memory.rendered_context))
    messages.append(Message('user',query))
    bound=dict(snapshot_sha256=digest(encode(snapshot)),
        policy=policy,max_groups=POLICIES[policy],max_chars=3000,implementation_sha256=code_hash,
        messages=[asdict(m) for m in messages])
    fingerprint=digest(bound)
    if path.exists():
        old=json.loads(path.read_text())
        if old['input_sha256']!=fingerprint:raise ValueError('Resume belongs to another experiment')
        return old
    audit=Audit(Model(*config));answer=''
    try:
        def valid(text):
            if not text.strip():raise ValueError('Empty answer')
            return text
        answer=retry(audit,messages,valid);status='complete'
    except RuntimeError:status='failed_model_or_protocol'
    result=dict(case=case,grain=grain,policy=policy,query=query,input_sha256=fingerprint,
                snapshot_sha256=bound['snapshot_sha256'],memory=memory.payload(),answer=answer,status=status,calls=audit.calls)
    dump(path,result)
    print(case,grain,policy,status,len(memory.groups),'groups',len(memory.rendered_context),'chars',flush=True)
    return result


def main(args):
    os.umask(0o077)
    for line in Path(args.env_file).read_text().splitlines():
        k,sep,v=line.strip().removeprefix('export ').partition('=')
        if sep and k in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(k,v.strip().strip('"').strip("'"))
    model=Model.from_env();config=(model.url,model.api_key,model.model)
    output=Path(args.output)
    for sub in ('inputs','runs'):(output/sub).mkdir(parents=True,exist_ok=True)
    gold_file=output/'query-points.json';gold_bytes=gold_file.read_bytes()
    expected=(output/'query-points.sha256').read_text().strip()
    if hashlib.sha256(gold_bytes).hexdigest()!=expected:raise ValueError('Frozen gold modified')
    gold=json.loads(gold_bytes);items=prepare(Path(args.source),output,gold)
    code={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(Path(__file__).parents[1].joinpath('minutes_worker').glob('retrieval*.py'))}
    manifest=dict(model=model.model,baseline_commit='88bd0e808',rounds=1,chars=3000,policies=POLICIES,
       schema='retrieval-budget-ablation-v1',gold_sha256=expected,implementation_sha256=code,
       bot_prompt_sha256=digest(BOT_SYSTEM),runner_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
       inputs_sha256={c+'-'+g:digest(json.loads((output/'inputs'/(c+'-'+g+'.json')).read_text())) for c,g,_,_ in items},
       excluded=json.loads((Path(args.source)/'manifest.json').read_text())['excluded'],
       scope='New model answers both policies; no re-extraction, no relation generation, no vectors, no active-tool test')
    mf=output/'manifest.json'
    if mf.exists() and json.loads(mf.read_text())!=manifest:raise ValueError('Existing manifest differs')
    dump(mf,manifest);(output/'bot-system.txt').write_text(BOT_SYSTEM)
    jobs=[];results=[]
    # Interleave budget/grain order across cases; no shared model conversation.
    by_case={}
    for case,grain,q,s in items:by_case.setdefault(case,[]).extend((case,grain,p,q,s) for p in POLICIES)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for i,conditions in enumerate(by_case.values()):
            conditions=conditions[i%4:]+conditions[:i%4]
            jobs.extend(pool.submit(replay,*condition,config,output,code) for condition in conditions)
        for job in as_completed(jobs):
            results.append(job.result());dump(output/'results.json',sorted(results,key=lambda x:(x['case'],x['grain'],x['policy'])))
    return 0 if all(r['status']=='complete' for r in results) else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('source','output','env-file'):parser.add_argument('--'+key,required=True)
    parser.add_argument('--workers',type=int,default=4)
    raise SystemExit(main(parser.parse_args()))
