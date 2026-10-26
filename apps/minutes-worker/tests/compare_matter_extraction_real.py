"""Opt-in prompt-only paired experiment; no production policy or schema changes."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
from minutes_worker import reference, runtime as runtime_module
import analyze_reference_pipeline as analysis_module
from minutes_worker.model import Model
from minutes_worker.runtime import Runtime, WRITER_SYSTEM
from minutes_worker.store import Store
from compare_reference_pipeline_real import Audit, dump
from analyze_reference_pipeline import measure


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def replay(item, arm, system, config, output, writer_system=WRITER_SYSTEM):
    destination = Path(output) / arm / (item['name'] + '.json')
    destination.parent.mkdir(parents=True, exist_ok=True)
    input_hash = digest(json.dumps(item, sort_keys=True))
    if destination.exists():
        old = json.loads(destination.read_text())
        if old['prompt_sha256'] != digest(system) or old['input_sha256'] != input_hash or old.get('writer_sha256') != digest(writer_system):
            raise ValueError('Existing output belongs to another experiment')
        return dict(name=item['name'], arm=arm, metrics=old['metrics'])
    key = digest(item['name'])  # Identical IDs and visible report ID across arms.
    audit, checkpoints = Audit(Model(*config)), []
    with tempfile.TemporaryDirectory() as folder:
        store = Store(str(Path(folder) / 'run.sqlite'))
        runtime = Runtime(store, audit, extraction_policy=reference.CONTIGUOUS)
        def drain():
            for _ in range(4000):
                advanced = runtime.step(key)
                current = store.response(key)
                if not checkpoints or current != checkpoints[-1]:
                    checkpoints.append(current)
                if not advanced:
                    return
            raise RuntimeError('Bounded processing did not drain')
        try:
            # Test composition root; process isolation prevents cross-arm globals.
            with (patch.object(reference, 'SYSTEM', system),
                  patch.object(runtime_module, 'WRITER_SYSTEM', writer_system)):
                head = item['head']
                for after in range(0, head, 5):
                    end = min(after + 5, head)
                    store.ingest(dict(view_key=key, session_id=item['session_id'], after_seq=after,
                        scanned_through_seq=end, head_seq=head, completed=False,
                        events=[e for e in item['sources'] if after < e['seq'] <= end]))
                    drain()
                    if store.row(key)['status'].startswith('failed'):
                        break
                if not store.row(key)['status'].startswith('failed'):
                    store.ingest(dict(view_key=key, session_id=item['session_id'], after_seq=head,
                        scanned_through_seq=head, head_seq=head, completed=True, events=[]))
                    drain()
            final = store.response(key)
            result = dict(name=item['name'], actor='human-full-offline', arm=arm,
                prompt_sha256=digest(system), writer_sha256=digest(writer_system),
                input_sha256=input_hash, sources=item['sources'],
                origin=item['origin'], evidence=store.evidence(key, limit=10001),
                checkpoints=checkpoints, final=final, calls=audit.calls)
            result['metrics'] = dict(calls=len(audit.calls), human_pipeline_calls=len(audit.calls),
                response_errors=sum('error_type' in c for c in audit.calls),
                input_message_bytes=sum(len(json.dumps(c['messages'], ensure_ascii=False).encode()) for c in audit.calls),
                model_seconds=round(sum(c['seconds'] for c in audit.calls), 3))
            with patch.object(analysis_module, 'WRITER_SYSTEM', writer_system):
                result['metrics'] = measure(result)
            result['metrics'].update(
                extraction_calls=sum(c['messages'][0]['content'] == system for c in audit.calls),
                writer_calls=sum(c['messages'][0]['content'] == writer_system for c in audit.calls),
                evidence_content_characters=sum(len(e['statement'])+len(e['detail'] or '') for e in result['evidence']),
                fixed_prefix_monotonic=all(b['fixed_markdown'].startswith(a['fixed_markdown'])
                    for a,b in zip(checkpoints,checkpoints[1:])),
                source_order_monotonic=all(b['rendered_through_seq'] >= a['rendered_through_seq']
                    for a,b in zip(checkpoints,checkpoints[1:])))
            dump(destination, result)
            destination.with_suffix('.md').write_text(final['fixed_markdown']+final['editable_markdown']+'\n')
        finally:
            store.db.close()
    print(item['name'], arm, final['status'], 'Evidence', len(result['evidence']),
          'calls', len(audit.calls), flush=True)
    return dict(name=item['name'], arm=arm, metrics=result['metrics'])


def run(args):
    os.umask(0o077)
    for line in Path(args.env_file).read_text().splitlines():
        key, sep, value = line.strip().removeprefix('export ').partition('=')
        if sep and key in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))
    model = Model.from_env()
    config = (model.url, model.api_key, model.model)  # Private child-process arguments only.
    items = json.loads(Path(args.input).read_text())
    if len({i['name'] for i in items}) != len(items):
        raise ValueError('Duplicate input names')
    prompts = dict(baseline=Path(args.baseline_prompt).read_text().strip(),
                   candidate=Path(args.candidate_prompt).read_text().strip())
    writers = {arm:Path(path).read_text() if path else WRITER_SYSTEM
               for arm,path in [('baseline',args.baseline_writer),('candidate',args.candidate_writer)]}
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    dump(output/'input.json', items)
    dump(output/'run-manifest.json', dict(model=model.model, policy=reference.CONTIGUOUS,
        rounds=1, prompt_sha256={k:digest(v) for k,v in prompts.items()},
        input_sha256=digest(json.dumps(items, sort_keys=True)), writer_sha256={k:digest(v) for k,v in writers.items()},
        scope='Offline paired replay; not a deployment E2E'))
    for arm, system in prompts.items():
        (output/(arm+'-prompt.txt')).write_text(system+'\n')
        (output/(arm+'-writer.txt')).write_text(writers[arm])
    rows = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        tasks = [pool.submit(replay,item,arm,system,config,str(output),writers[arm])
                 for index,item in enumerate(items)
                 for arm,system in (list(prompts.items()) if index%2 == 0 else list(prompts.items())[::-1])]
        for task in as_completed(tasks):
            rows.append(task.result())
            dump(output/'metrics.json', sorted(rows,key=lambda r:(r['name'],r['arm'])))
    return 0 if all(r['metrics']['status'] == 'complete' for r in rows) else 1


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('input','env-file','output','baseline-prompt','candidate-prompt'):
        p.add_argument('--'+key, required=True)
    p.add_argument('--baseline-writer')
    p.add_argument('--candidate-writer')
    p.add_argument('--workers',type=int,default=4)
    raise SystemExit(run(p.parse_args()))
