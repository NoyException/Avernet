"""Input-layout-only relation comparison on the already frozen Fact memberships."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path

from compare_reference_pipeline_real import Audit, dump
from compare_retrieval_real import digest
from minutes_worker.fact_relations import (messages, payload, parse_relations, encode_candidate, decode_candidate)
from minutes_worker.model import Model, retry
from minutes_worker.prompts import Message


def inline_messages(snapshot):
    data=payload(snapshot)
    owners={e:f.fact_id for f in snapshot.facts for e in f.evidence_ids}
    data.pop('facts')
    for turn in data['timeline']:
        turn['evidence']=[dict(fact_id=owners[e['evidence_id']],**e) for e in turn['evidence']]
    return [messages(snapshot,'relation')[0],Message('user',json.dumps(data,ensure_ascii=False))]


def job(name, arm, snapshot, config, output, implementation):
    path=output/'runs'/(name+'-'+arm+'.json');ms=inline_messages(snapshot)
    bound=dict(snapshot=encode_candidate(snapshot,()),messages=[asdict(m)for m in ms],model=config[2],implementation=implementation)
    if path.exists():
        previous=json.loads(path.read_text())
        if previous['input_sha256']!=digest(bound):raise ValueError('Layout resume differs')
        return previous
    audit=Audit(Model(*config));result=None
    try:
        result=encode_candidate(snapshot,retry(audit,ms,lambda s:parse_relations(snapshot,s)));status='complete'
    except RuntimeError:status='failed_model_or_protocol'
    record=dict(name=name,arm=arm,status=status,result=result,input_sha256=digest(bound),calls=audit.calls)
    dump(path,record);print(name,arm,status,flush=True);return record


def main(args):
    os.umask(0o077)
    for line in Path(args.env_file).read_text().splitlines():
        k,sep,v=line.strip().removeprefix('export ').partition('=')
        if sep and k in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(k,v.strip().strip('"').strip("'"))
    model=Model.from_env();config=model.url,model.api_key,model.model
    parent=Path(args.parent);output=Path(args.output);(output/'runs').mkdir(parents=True,exist_ok=True)
    original=(parent/'results.json').read_bytes();runs=json.loads(original)
    files=[Path(__file__),Path(__file__).parents[1]/'minutes_worker/fact_relations.py']
    implementation={f.name:hashlib.sha256(f.read_bytes()).hexdigest()for f in files}
    manifest=dict(schema='fact-relation-layout-v1',parent_results_sha256=hashlib.sha256(original).hexdigest(),
                  parent_reference_sha256=json.loads((parent/'manifest.json').read_text())['reference_sha256'],
                  parent_implementation=json.loads((parent/'manifest.json').read_text())['implementation'],
                  implementation=implementation,model=model.model,
                  change='Same Fact memberships and relation system prompt; membership table moved inline to each Evidence. No extraction/merge rerun.')
    mf=output/'manifest.json'
    if mf.exists()and json.loads(mf.read_text())!=manifest:raise ValueError('Existing layout manifest differs')
    dump(mf,manifest)
    jobs=[];results=[]
    with ThreadPoolExecutor(max_workers=args.workers)as pool:
        for run in runs:
            for arm in ('relation_single','relation_merged'):
                if run[arm]['status']!='complete':raise ValueError('Parent incomplete')
                snapshot,_=decode_candidate(run[arm]['result'])
                jobs.append(pool.submit(job,run['name'],arm,snapshot,config,output,implementation))
        for future in as_completed(jobs):
            results.append(future.result());dump(output/'results.json',sorted(results,key=lambda r:(r['name'],r['arm'])))
    return 0 if all(r['status']=='complete'for r in results)else 1


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('parent','output','env-file'):parser.add_argument('--'+key,required=True)
    parser.add_argument('--workers',type=int,default=4)
    raise SystemExit(main(parser.parse_args()))
