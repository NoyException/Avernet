"""Frozen two-grain Fact/Relation foundation test. No live routes or retrieval changes."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
import hashlib
import json
import os
from pathlib import Path

from compare_reference_pipeline_real import Audit, dump
from compare_retrieval_real import digest, synthetic
from minutes_worker.fact_relations import (MERGE_SYSTEM, RELATION_SYSTEM, visible_snapshot,
    messages, parse_merges, parse_relations, encode_candidate)
from minutes_worker.model import Model, retry
from minutes_worker.retrieval_io import decode, encode


def call(stage, snapshot, config, path, implementation):
    prompt = messages(snapshot, 'merge' if stage == 'merge' else 'relation')
    bound = dict(snapshot=encode(snapshot), stage=stage, messages=[asdict(m) for m in prompt], implementation=implementation,
                 model=config[2])
    fingerprint = digest(bound)
    if path.exists():
        previous = json.loads(path.read_text())
        if previous['input_sha256'] != fingerprint:
            raise ValueError('Resume belongs to different inputs/prompt/implementation')
        return previous
    audit = Audit(Model(*config)); result = None
    try:
        if stage == 'merge':
            result = encode_candidate(retry(audit, prompt, lambda s: parse_merges(snapshot, s)), ())
        else:
            result = encode_candidate(snapshot, retry(audit, prompt, lambda s: parse_relations(snapshot, s)))
        status = 'complete'
    except RuntimeError:
        status = 'failed_model_or_protocol'
    value = dict(stage=stage, input_sha256=fingerprint, input_snapshot_sha256=digest(encode(snapshot)),
                 status=status, result=result, calls=audit.calls)
    dump(path, value)
    return value


def job(name, snapshot, config, output, implementation):
    folder = output / 'runs' / name; folder.mkdir(parents=True, exist_ok=True)
    base = visible_snapshot(snapshot)
    dump(output / 'inputs' / (name + '.json'), encode(base))
    merged = call('merge', base, config, folder / 'merge.json', implementation)
    single = call('relation_single', base, config, folder / 'relation_single.json', implementation)
    if merged['status'] == 'complete':
        dedup = decode(json.loads(json.dumps(merged['result']['snapshot'])))
        related = call('relation_merged', dedup, config, folder / 'relation_merged.json', implementation)
    else:
        related = dict(stage='relation_merged', status='blocked_by_merge_failure', result=None, calls=[])
        dump(folder / 'relation_merged.json', related)
    result = dict(name=name, merge=merged, relation_single=single, relation_merged=related)
    dump(folder / 'index.json', result)
    print(name, {k: result[k]['status'] for k in ('merge', 'relation_single', 'relation_merged')}, flush=True)
    return result


def main(args):
    os.umask(0o077)
    for line in Path(args.env_file).read_text().splitlines():
        key, sep, value = line.strip().removeprefix('export ').partition('=')
        if sep and key in {'OPENCLAW_OPENAI_BASE_URL', 'OPENCLAW_OPENAI_API_KEY', 'OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))
    model = Model.from_env(); config = (model.url, model.api_key, model.model)
    output = Path(args.output); (output / 'inputs').mkdir(parents=True, exist_ok=True)
    ref_bytes = (output / 'reference.json').read_bytes()
    ref_hash = hashlib.sha256(ref_bytes).hexdigest()
    if (output / 'reference.sha256').read_text().strip() != ref_hash:
        raise ValueError('Frozen reference changed')
    reference = json.loads(ref_bytes); items = []
    for item in reference['items']:
        name = item['case'] + '-' + item['grain']; path = Path(args.inputs) / (name + '.json')
        if hashlib.sha256(path.read_bytes()).hexdigest() != item['snapshot_sha256']:
            raise ValueError('Frozen Evidence changed')
        items.append((name, decode(json.loads(path.read_text()))))
    items.extend((name, s) for name, _, s in synthetic())
    core = Path(__file__).parents[1] / 'minutes_worker'
    files = [core / 'fact_relations.py', core / 'model.py', core / 'retrieval.py', core / 'retrieval_models.py',
             core / 'retrieval_io.py', Path(__file__)]
    implementation = {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in files}
    manifest = dict(schema='fact-relation-foundation-run-v1', baseline='35f286124', model=model.model,
                    reference_sha256=ref_hash, implementation=implementation, merge_prompt_sha256=digest(MERGE_SYSTEM),
                    relation_prompt_sha256=digest(RELATION_SYSTEM), real_streams=18, synthetic_streams=4,
                    inputs={name:digest(encode(s)) for name,s in items},
                    protocol='fact-relation-candidate-v1', exclusions=['bcs-03: paired upstream incomplete'],
                    scope='P0-P2 only. No Bot answer or retrieval-quality rerun; no online/default modification')
    mf = output / 'manifest.json'
    if mf.exists() and json.loads(mf.read_text()) != manifest:
        raise ValueError('Existing experiment manifest differs')
    dump(mf, manifest); results = []
    for stage, text in [('merge', MERGE_SYSTEM), ('relation', RELATION_SYSTEM)]:
        (output / (stage + '-system.txt')).write_text(text)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        jobs = [pool.submit(job, name, s, config, output, implementation) for name,s in items]
        for future in as_completed(jobs):
            results.append(future.result()); dump(output / 'results.json', sorted(results, key=lambda r:r['name']))
    return 0 if all(r[k]['status'] == 'complete' for r in results for k in ('merge','relation_single','relation_merged')) else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ('inputs', 'output', 'env-file'):
        parser.add_argument('--'+key, required=True)
    parser.add_argument('--workers', type=int, default=4)
    raise SystemExit(main(parser.parse_args()))
