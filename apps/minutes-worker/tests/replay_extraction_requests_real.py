"""Compare extraction prompts on byte-identical frozen requests, without parser repair."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import re

from minutes_worker import reference
from minutes_worker.model import retry
from minutes_worker.prompts import Message
from minutes_worker.runtime import parse_evidence
from replay_selected_real import Audit, dump, load_model

NEW_MARKER = '=== NEW: extract speaker acts from these messages ===\n'


def roles(user, sources):
    before, new = user.split(NEW_MARKER,1)
    known = {e['event_id']:e for e in sources}
    def events(text):
        result = []
        for event_id,seq in re.findall(r'^\[event_id=([^|\n]+)\|seq=(\d+)\|speaker=[^\n]*\|time=[^\n]*\]$',text,re.M):
            if event_id not in known or known[event_id]['seq'] != int(seq):
                raise ValueError('Frozen source header mismatch')
            result.append(known[event_id])
        if len({e['event_id'] for e in result}) != len(result):
            raise ValueError('Duplicate frozen source headers')
        return result
    focus,refs = events(new),events(before)
    if not focus or len(focus)>5 or {e['event_id'] for e in focus} & {e['event_id'] for e in refs}:
        raise ValueError('Invalid frozen extraction roles')
    return focus,refs


def validation(content, focus, refs):
    try:
        parse_evidence(content,focus,refs)
        return dict(validation='accepted')
    except (ValueError,KeyError,TypeError) as error:
        result = dict(validation='rejected',validation_error=type(error).__name__)
        if type(error) is ValueError:
            result['validation_reason'] = str(error)
        return result


def frozen_requests(baseline):
    groups = {}
    for folder in sorted(baseline.glob('BCS-*')):
        sources = json.loads((folder/'sources.json').read_text())
        for path in sorted(folder.glob('call-*.json')):
            record = json.loads(path.read_text())
            if record['stage'] != 'extraction':
                continue
            user = record['messages'][1]['content']
            focus,refs = roles(user,sources)
            digest = hashlib.sha256(user.encode()).hexdigest()
            groups.setdefault(digest,[]).append(dict(path=str(path.relative_to(baseline)),record=record,
                 focus=focus,refs=refs,baseline_validation=validation(record['response'],focus,refs)['validation']))
    if not groups:
        raise ValueError('No frozen extraction requests')
    return list(groups.items())


class ExtractionAudit(Audit):
    def __init__(self, model, folder, focus, refs):
        super().__init__(model,folder)
        self.focus,self.refs = focus,refs

    def complete(self, messages):
        content = super().complete(messages)
        record = self.records[-1]
        record.update(validation(content,self.focus,self.refs))
        dump(self.folder/f"call-{record['index']:03d}.json",record)
        return content


def run_request(model, output, index, digest, old):
    folder = output/f'request-{index:03d}'
    folder.mkdir()
    first = old[0]
    user = first['record']['messages'][1]['content']
    assert hashlib.sha256(user.encode()).hexdigest()==digest
    focus,refs = first['focus'],first['refs']
    messages = [Message('system',reference.SYSTEM),Message('user',user)]
    audit = ExtractionAudit(model,folder,focus,refs)
    status = 'accepted'
    try:
        retry(audit,messages,lambda text:parse_evidence(text,focus,refs))
    except RuntimeError:
        status = 'failed_after_three_attempts'
    result = dict(index=index,input_sha256=digest,baseline_calls=[x['path'] for x in old],
                  focus_seqs=[e['seq'] for e in focus],
                  baseline_first_pass=first['baseline_validation']=='accepted',
                  baseline_success=any(x['baseline_validation']=='accepted' for x in old),
                  baseline_attempts=len(old),status=status,attempts=len(audit.records),
                  first_pass=audit.records[0].get('validation')=='accepted',
                  rejected=sum(x.get('validation')=='rejected' for x in audit.records),
                  transport_errors=sum('error_type' in x for x in audit.records))
    dump(folder/'summary.json',result)
    return result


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
    hashes = {name:hashlib.sha256((root/'minutes_worker'/name).read_bytes()).hexdigest()
              for name in ('runtime.py','model.py','reference.py','reference_budget.py')}
    if any(digest!=baseline['code_sha256'][name] for name,digest in hashes.items()):
        raise ValueError('Extraction parser, transport or input code changed; not prompt-only')
    if hashlib.sha256(reference.SYSTEM.encode()).hexdigest()!=algorithm['extraction']['system_sha256']:
        raise ValueError('Selected extraction prompt hash mismatch')
    dump(args.output/'manifest.json',dict(model=model.model,baseline=str(args.baseline),code_sha256=hashes,
         old_prompt_sha256=baseline['algorithm']['extraction']['system_sha256'],
         new_prompt_sha256=algorithm['extraction']['system_sha256'],
         scope='same frozen user payload, only system replaced, unchanged production parser and three-attempt retry'))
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
