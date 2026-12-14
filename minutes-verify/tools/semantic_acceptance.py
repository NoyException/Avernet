"""Run isolated semantic probes and collect explicit human judgments; no LLM judge."""
import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path

from minutes_worker import brief, reference
from minutes_worker.model import Model
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store, encode
from semantic_corpus import DEFAULT_SUITE, DIMENSIONS, LAYERS, checks_for, digest, ingest, load_suite, require, text

REPO = Path(__file__).resolve().parents[2]


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def file_digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Script:
    """Supplied raw replies, for offline replay/tool tests, not semantic scoring."""
    def __init__(self, replies):
        self.replies = iter(replies)

    def complete(self, messages):
        return next(self.replies)


class Audit:
    def __init__(self, model, folder):
        self.model, self.folder, self.count = model, folder, 0

    def complete(self, messages):
        self.count += 1
        call = dict(messages=[asdict(m) for m in messages])
        try:
            call['response'] = self.model.complete(messages)
            return call['response']
        except Exception as error:
            call['error_type'] = type(error).__name__
            raise
        finally:
            dump(self.folder / f'call-{self.count:03d}.json', call)


def run_layer(case, layer, folder, model, execution):
    folder.mkdir(parents=True)
    audit = Audit(model, folder)
    store = Store(':memory:')
    key = digest(case['id'])
    try:
        if layer == 'brief':
            brief.prepare(store, dict(view_key=key, bot_id='A', cutoff_seq=sum(
                s.get('repeat', 1) for s in case['history'] + case['focus'])))
        sources, focus = ingest(store, key, case)
        candidates = reference.select(store, key, focus)
        _, refs = reference.prepare(key, focus, candidates)
        if layer != 'extraction':
            # The downstream layers receive fixed gold, never this run's extracted output.
            gold_model = Script([encode(dict(evidences=case['gold_evidences']))])
            Runtime(store, gold_model)._extract(key, store.row(key), focus)
        dump(folder / 'input.json', dict(case_id=case['id'], layer=layer, sources=sources,
             focus_event_ids=[e['event_id'] for e in focus],
             reference_event_ids=[e['event_id'] for e in refs],
             gold_evidences=store.evidence(key) if layer != 'extraction' else None,
             checks=checks_for(case, layer)))
        runtime = Runtime(store, audit, sleep=(lambda _: None) if execution == 'scripted' else None)
        if layer == 'extraction':
            runtime.step(key)
            complete = store.row(key)['extracted'] == focus[-1]['seq']
            result = dict(evidences=store.evidence(key))
        else:
            # Bounded probe: retain a deferred stage; do not spend indefinitely on recovery.
            for _ in range(100):
                if not runtime.step(key):
                    break
            result = brief.read(store, key) if layer == 'brief' else store.response(key)
            complete = result['status'] == ('ready' if layer == 'brief' else 'complete')
        artifact = dict(case_id=case['id'], layer=layer, input_basis='sources' if layer == 'extraction' else 'gold-evidence',
                        execution_status='complete' if complete else 'failed',
                        runtime_status=store.row(key)['status'], calls=audit.count, result=result)
        dump(folder / 'artifact.json', artifact)
        return artifact
    finally:
        store.db.close()


def run_suite(suite, output, factory, execution, model_id):
    output = Path(output).resolve()
    require(not output.is_relative_to(REPO), 'Run artifacts must be outside the repository')
    output.mkdir(parents=True, exist_ok=False, mode=0o700)
    production = REPO / 'apps' / 'minutes-worker'
    code_files = sorted((production / 'minutes_worker').glob('*.py'))
    code_files += sorted((production / 'minutes_worker').glob('*.txt')) + [production / 'algorithm.json']
    manifest = dict(schema='minutes-semantic-run-v1', suite_sha256=digest(suite),
                    created_at=datetime.now(timezone.utc).isoformat(),
                    execution=execution, model_id=model_id,
                    code_sha256={str(p.relative_to(REPO)): file_digest(p) for p in code_files},
                    tooling_sha256={p.name: file_digest(p) for p in (Path(__file__), Path(__file__).with_name('semantic_corpus.py'))},
                    results=[])
    dump(output / 'suite.json', suite)
    for case in suite['cases']:
        for layer in LAYERS:
            folder = output / case['id'] / layer
            artifact = run_layer(case, layer, folder, factory(case, layer), execution)
            manifest['results'].append(dict(case_id=case['id'], layer=layer,
                artifact=str((folder / 'artifact.json').relative_to(output)),
                artifact_sha256=file_digest(folder / 'artifact.json'),
                execution_status=artifact['execution_status']))
            # Keep results of earlier probes even if a later probe raises a write error.
            dump(output / 'run.json', manifest)
    manifest['execution_status'] = ('complete' if all(r['execution_status'] == 'complete' for r in manifest['results'])
                                    else 'failed')
    dump(output / 'run.json', manifest)
    by_id = {c['id']: c for c in suite['cases']}
    review = dict(schema='minutes-semantic-review-v1', suite_sha256=digest(suite),
                  run_sha256=file_digest(output / 'run.json'), reviewer='', results=[])
    for result in manifest['results']:
        review['results'].append(dict(case_id=result['case_id'], layer=result['layer'],
            artifact_sha256=result['artifact_sha256'], checks={c['id']: dict(verdict='pending', note='')
                for c in checks_for(by_id[result['case_id']], result['layer'])}))
    dump(output / 'review.json', review)
    return manifest


def score(suite, root, review):
    """Validate complete, artifact-bound ratings. Missing reviews are never passes."""
    root = Path(root)
    manifest = json.loads((root / 'run.json').read_text())
    require(manifest.get('schema') == 'minutes-semantic-run-v1'
            and review.get('schema') == 'minutes-semantic-review-v1', 'Unsupported run/review schema')
    require(digest(suite) == manifest['suite_sha256'] == review['suite_sha256'], 'Suite fingerprint mismatch')
    require(review['run_sha256'] == file_digest(root / 'run.json'), 'Review belongs to another run')
    expected = {(c['id'], layer): checks_for(c, layer) for c in suite['cases'] for layer in LAYERS}
    results = {(r['case_id'], r['layer']): r for r in manifest['results']}
    ratings = {(r['case_id'], r['layer']): r for r in review['results']}
    require(len(results) == len(manifest['results']) and len(ratings) == len(review['results'])
            and results.keys() == ratings.keys() == expected.keys(), 'Incomplete or duplicate case/layer coverage')
    dimensions = {d: Counter(pass_count=0, fail_count=0, pending_count=0) for d in DIMENSIONS}
    counts = {layer: Counter(execution_complete=0, semantic_passed=0, semantic_failed=0, semantic_pending=0,
                             critical_failures=0) for layer in LAYERS}
    for identity, checks in expected.items():
        result, rating = results[identity], ratings[identity]
        path = root / identity[0] / identity[1] / 'artifact.json'
        require(result['artifact'] == str(path.relative_to(root)), 'Unexpected artifact path')
        require(file_digest(path) == result['artifact_sha256'] == rating['artifact_sha256'], 'Artifact changed since review')
        artifact = json.loads(path.read_text())
        require((artifact['case_id'], artifact['layer']) == identity
                and artifact['execution_status'] == result['execution_status'], 'Artifact/run mismatch')
        require(set(rating['checks']) == {c['id'] for c in checks}, 'Incomplete or unknown semantic checks')
        verdicts = []
        tally = counts[identity[1]]
        tally['execution_complete'] += result['execution_status'] == 'complete'
        for check in checks:
            judgment = rating['checks'][check['id']]
            verdict = judgment['verdict']
            require(verdict in ('pass', 'fail', 'pending'), 'Invalid semantic verdict')
            if verdict != 'pending':
                require(text(review['reviewer']) and text(judgment['note']), 'Judgments require reviewer and rationale')
            verdicts.append(verdict)
            dimensions[check['dimension']][verdict + '_count'] += 1
            tally['critical_failures'] += verdict == 'fail' and check['severity'] == 'critical'
        state = 'failed' if 'fail' in verdicts else 'pending' if 'pending' in verdicts else 'passed'
        tally['semantic_' + state] += 1
    semantic = ('failed' if any(c['semantic_failed'] for c in counts.values()) else
                'pending' if any(c['semantic_pending'] for c in counts.values()) else 'passed')
    execution = 'complete' if all(c['execution_complete'] == len(suite['cases']) for c in counts.values()) else 'failed'
    acceptance = 'failed' if execution == 'failed' or semantic == 'failed' else semantic
    return dict(execution=manifest['execution'], execution_status=execution, semantic_status=semantic,
                acceptance_status=acceptance, layers=counts, dimensions=dimensions,
                policy='All required checks must pass; no averaged score or implicit pass for unreviewed output.')


def load_model(env_file):
    # Configuration bootstrap only. Never print/copy env content into artifacts.
    allowed = {'OPENCLAW_OPENAI_BASE_URL', 'OPENCLAW_OPENAI_API_KEY', 'OPENCLAW_OPENAI_MODEL_ID'}
    for line in Path(env_file).read_text().splitlines():
        key, sep, value = line.strip().removeprefix('export ').partition('=')
        if sep and key in allowed:
            os.environ[key] = value.strip().strip('"').strip("'")
    return Model.from_env()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--suite', type=Path, default=DEFAULT_SUITE)
    sub = parser.add_subparsers(dest='command', required=True)
    sub.add_parser('validate')
    run = sub.add_parser('run')
    run.add_argument('--output', type=Path, required=True)
    model = run.add_mutually_exclusive_group(required=True)
    model.add_argument('--responses', type=Path, help='Offline JSON map: case/layer -> list of raw reply strings')
    model.add_argument('--env-file', type=Path, help='Explicit real-model run, with provider cost')
    judge = sub.add_parser('score')
    judge.add_argument('--run', type=Path, required=True)
    judge.add_argument('--review', type=Path, help='Defaults to <run>/review.json')
    args = parser.parse_args()
    suite = load_suite(args.suite)
    if args.command == 'validate':
        print(encode(dict(cases=len(suite['cases']), layers=list(LAYERS), probes=len(suite['cases']) * len(LAYERS),
                          suite_sha256=digest(suite))))
        return 0
    if args.command == 'score':
        review = json.loads((args.review or args.run / 'review.json').read_text())
        summary = score(suite, args.run, review)
        dump(args.run / 'score.json', summary)
        print(json.dumps(summary, ensure_ascii=False, indent=2))
        return 0 if summary['acceptance_status'] == 'passed' else 1
    os.umask(0o077)
    if args.responses:
        replies = json.loads(args.responses.read_text())
        expected = {c['id'] + '/' + layer for c in suite['cases'] for layer in LAYERS}
        require(isinstance(replies, dict) and set(replies) == expected
                and all(isinstance(rows, list) and all(isinstance(row, str) for row in rows)
                        for rows in replies.values()), 'Invalid or incomplete scripted replies')
        factory = lambda case, layer: Script(replies[case['id'] + '/' + layer])
        execution, name = 'scripted', 'supplied-offline-replies'
    else:
        model = load_model(args.env_file)
        factory = lambda case, layer: model
        execution, name = 'real-model', model.model
    manifest = run_suite(suite, args.output, factory, execution, name)
    print(encode(dict(execution_status=manifest['execution_status'], semantic_status='pending',
                      probes=len(manifest['results']), execution=execution)))
    return 0 if manifest['execution_status'] == 'complete' else 1


if __name__ == '__main__':
    raise SystemExit(main())
