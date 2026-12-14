"""Replay frozen Writer requests with only the selected system prompt replaced.

This diagnoses prompt/structure conformance, not semantic or end-to-end quality.
Artifacts remain private; credentials are loaded by the shared real-test bootstrap.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path

from minutes_worker import writer
from minutes_worker.model import retry
from minutes_worker.prompts import Message
from replay_selected_real import Audit, dump, load_model


def frozen_requests(baseline):
    groups = {}
    for path in sorted(baseline.glob('BCS-*/call-*.json')):
        record = json.loads(path.read_text())
        if record['stage'] != 'writer':
            continue
        digest = hashlib.sha256(record['messages'][1]['content'].encode()).hexdigest()
        group = groups.setdefault(digest, [])
        group.append(dict(path=str(path.relative_to(baseline)),record=record))
    if not groups:
        raise ValueError('No frozen Writer requests')
    return list(groups.items())


def run_request(model, output, index, digest, old):
    folder = output/f'request-{index:03d}'
    folder.mkdir()
    first = old[0]['record']
    user = first['messages'][1]['content']
    assert hashlib.sha256(user.encode()).hexdigest() == digest
    payload = json.loads(user)
    provided = {e['evidence_id'] for role in ('TAIL_SUPPORT','NEW_UPDATES','REFERENCE_ONLY')
                for e in payload[role]}
    new = [e['evidence_id'] for e in payload['NEW_UPDATES']]
    messages = [Message('system',writer.SYSTEM),Message('user',user)]
    audit = Audit(model,folder)
    status = 'accepted'
    try:
        retry(audit,messages,lambda text:writer.parse_reply(text,provided,new))
    except RuntimeError:
        status = 'failed_after_three_attempts'
    result = dict(index=index,input_sha256=digest,baseline_calls=[x['path'] for x in old],
                  baseline_first_pass=first.get('validation')=='accepted',
                  baseline_success=any(x['record'].get('validation')=='accepted' for x in old),
                  baseline_attempts=len(old),status=status,attempts=len(audit.records),
                  first_pass=audit.records[0].get('validation')=='accepted',
                  rejected=sum(x.get('validation')=='rejected' for x in audit.records),
                  transport_errors=sum('error_type' in x for x in audit.records))
    dump(folder/'summary.json',result)
    return result


def verify_parser(baseline, root):
    for name in ('writer.py','markdown_units.py','model.py'):
        digest = hashlib.sha256((root/'minutes_worker'/name).read_bytes()).hexdigest()
        if baseline['code_sha256'][name] != digest:
            raise ValueError('Writer parser or transport changed; not a prompt-only comparison')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file',type=Path,required=True)
    parser.add_argument('--baseline',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[3]):
        raise ValueError('Private output must be outside the repository')
    os.umask(0o077)
    args.output.mkdir(parents=True,exist_ok=False)
    model = load_model(args.env_file)
    baseline = json.loads((args.baseline/'manifest.json').read_text())
    if baseline['model'] != model.model:
        raise ValueError('Frozen replay model differs from current configuration')
    root = Path(__file__).resolve().parents[1]
    algorithm = json.loads((root/'algorithm.json').read_text())
    verify_parser(baseline,root)
    if hashlib.sha256(writer.SYSTEM.encode()).hexdigest()!=algorithm['writer']['system_sha256']:
        raise ValueError('Selected Writer prompt hash mismatch')
    if baseline['algorithm']['writer']['markdown_units_sha256'] != algorithm['writer']['markdown_units_sha256']:
        raise ValueError('Parser changed; this is not a prompt-only comparison')
    dump(args.output/'manifest.json',dict(model=model.model,baseline=str(args.baseline),
         old_prompt_sha256=baseline['algorithm']['writer']['system_sha256'],
         new_prompt_sha256=algorithm['writer']['system_sha256'],
         parser_sha256=algorithm['writer']['markdown_units_sha256'],
         scope='same frozen user payload, selected prompt, unchanged parser and three-attempt retry'))
    results = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(run_request,model,args.output,index,digest,old)
                   for index,(digest,old) in enumerate(frozen_requests(args.baseline),1)]
        for future in as_completed(futures):
            results.append(future.result())
            dump(args.output/'results.json',sorted(results,key=lambda r:r['index']))
    totals = dict(requests=len(results),baseline_first_pass=sum(r['baseline_first_pass'] for r in results),
                  baseline_success=sum(r['baseline_success'] for r in results),
                  current_first_pass=sum(r['first_pass'] for r in results),
                  current_success=sum(r['status']=='accepted' for r in results),
                  calls=sum(r['attempts'] for r in results),rejected=sum(r['rejected'] for r in results),
                  transport_errors=sum(r['transport_errors'] for r in results))
    dump(args.output/'summary.json',totals)
    print(json.dumps(totals),flush=True)
    raise SystemExit(0 if totals['current_success']==totals['requests'] else 1)


if __name__ == '__main__':
    main()
