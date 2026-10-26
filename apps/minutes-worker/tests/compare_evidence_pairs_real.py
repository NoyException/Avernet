"""Fixed-pair Evidence relation experiment; no discovery, Fact merging or online changes."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path

from compare_reference_pipeline_real import Audit, dump
from compare_retrieval_real import digest
from minutes_worker.evidence_relations import SYSTEM, messages, parse
from minutes_worker.model import Model, retry
from minutes_worker.retrieval_io import decode


def call(pair, snapshot, config, path, binding):
    a,b = pair['evidence_ids']; prompt = messages(snapshot,a,b)
    fingerprint = digest(dict(messages=[asdict(m) for m in prompt], binding=binding, model=config[2]))
    if path.exists():
        previous = json.loads(path.read_text())
        if previous['input_sha256'] != fingerprint:
            raise ValueError('Resume input/prompt/implementation/model changed')
        return previous
    audit = Audit(Model(*config)); result = None
    try:
        result = asdict(retry(audit,prompt,lambda text:parse(snapshot,a,b,text)))
        status = 'complete'
    except RuntimeError:
        status = 'failed_model_or_protocol'
    value = dict(id=pair['id'],input_sha256=fingerprint,status=status,result=result,calls=audit.calls)
    dump(path,value); print(pair['id'],status,result['relation_type'] if result else '',flush=True)
    return value


def prepare(output, model_id):
    raw = (output/'reference.json').read_bytes(); sha = hashlib.sha256(raw).hexdigest()
    if (output/'reference.sha256').read_text().strip() != sha:
        raise ValueError('Frozen reference changed')
    reference = json.loads(raw); snapshots = {}
    for name, expected in reference['input_sha256'].items():
        data = (output/'inputs'/(name+'.json')).read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError('Frozen input changed')
        snapshots[name] = decode(json.loads(data))
    core = Path(__file__).parents[1]/'minutes_worker'
    files = [core/k for k in ('evidence_relations.py','retrieval_models.py','retrieval_io.py','prompts.py','model.py')]
    files += [Path(__file__),Path(__file__).with_name('compare_reference_pipeline_real.py')]
    binding = dict(reference_sha256=sha,implementation={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in files})
    sizes = {}
    ids = [p['id'] for p in reference['pairs']]
    if len(set(ids)) != len(ids):raise ValueError('Duplicate pair IDs')
    for p in reference['pairs']:
        prompt = messages(snapshots[p['snapshot']],*p['evidence_ids'])
        body = dict(model=model_id,temperature=0,messages=[asdict(m) for m in prompt],max_tokens=8192,enable_thinking=False)
        sizes[p['id']] = len(json.dumps(body,ensure_ascii=False).encode())
        if sizes[p['id']] > 131072:raise ValueError('Pair request exceeds model cap; no silent truncation')
    manifest = dict(schema='evidence-direct-pairs-run-v1',model=model_id,binding=binding,input_sha256=reference['input_sha256'],
                    request_bytes=sizes,protocol='evidence-direct-pair-v1',system_sha256=digest(SYSTEM),
                    scope='Selected pair classification only; not discovery/graph recall or downstream Bot evaluation')
    path=output/'manifest.json'
    if path.exists() and json.loads(path.read_text()) != manifest:raise ValueError('Manifest changed')
    (output/'runs').mkdir(exist_ok=True);dump(path,manifest);(output/'system.txt').write_text(SYSTEM)
    return reference,snapshots,binding


def main(args):
    os.umask(0o077)
    for line in Path(args.env_file).read_text().splitlines():
        key,sep,value=line.strip().removeprefix('export ').partition('=')
        if sep and key in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(key,value.strip().strip('"').strip("'"))
    model=Model.from_env();config=(model.url,model.api_key,model.model);output=Path(args.output)
    reference,snapshots,binding=prepare(output,model.model);results=[]
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs=[pool.submit(call,p,snapshots[p['snapshot']],config,output/'runs'/(p['id']+'.json'),binding) for p in reference['pairs']]
        for future in as_completed(jobs):
            results.append(future.result());dump(output/'results.json',sorted(results,key=lambda r:r['id']))
    return 0 if all(r['status']=='complete' for r in results) else 1


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('output','env-file'):p.add_argument('--'+k,required=True)
    p.add_argument('--workers',type=int,default=4)
    raise SystemExit(main(p.parse_args()))
