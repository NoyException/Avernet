"""Opt-in paired real-model probe over frozen Evidence: prompt and message boundaries.

No judge or quality-driven retries. Review the fixture rubrics and raw outputs manually.
A private snapshot is optional and read-only; its content must not enter source control.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from minutes_worker import brief
from minutes_worker.model import Model, retry
from minutes_worker.prompts import Message


def load_cases(snapshot_db, cutoff, protocol='handover-v1'):
    cases = json.loads(Path(__file__).with_name('fixtures').joinpath('brief_status_cases.json').read_text())
    for case in cases:
        case['evidence'] = [dict(statement=e['statement'], detail=e['detail'], statement_type=e['statement_type'],
                                source_seq=e['source_seq'], source_event_ids=[e['ref']]) for e in case['basis']]
        case['sources'] = [dict(event_id=e['ref'], speaker=e['speakers'][0]) for e in case['basis']]
        case['cutoff_seq'] = len(case['basis'])
        case['bot_id'] = 'reader'
    if snapshot_db:
        uri = Path(snapshot_db).resolve().as_uri() + '?mode=ro'
        with sqlite3.connect(uri, uri=True) as db:
            columns = {r[1] for r in db.execute('PRAGMA table_info(brief_jobs)')}
            if 'protocol' in columns:
                rows = db.execute('SELECT view_key,bot_id,cutoff_seq FROM brief_jobs WHERE cutoff_seq=? AND protocol=?', (cutoff,protocol)).fetchall()
            elif protocol == 'handover-v1':
                rows = db.execute('SELECT view_key,bot_id,cutoff_seq FROM brief_jobs WHERE cutoff_seq=?', (cutoff,)).fetchall()
            else:
                raise ValueError('Legacy snapshot database does not contain the selected protocol')
            if len(rows) != 1:
                raise ValueError('Expected exactly one selected snapshot; use a private probe copy if ambiguous')
            key, bot, cutoff = rows[0]
            evidence = [json.loads(r[0]) for r in db.execute('SELECT data FROM evidence WHERE view_key=? ORDER BY ordinal', (key,))]
            sources = [json.loads(r[0]) for r in db.execute('SELECT data FROM sources WHERE view_key=? ORDER BY seq', (key,))]
        cases.append(dict(name='private_snapshot', bot_id=bot, cutoff_seq=cutoff, evidence=evidence, sources=sources,
                          rubric=['Review source-grounded current stage, resolved requests, residual conditions and key information.']))
    return cases


def run(args):
    os.umask(0o077)
    for line in Path(args.env_file).read_text().splitlines():
        key, sep, value = line.strip().removeprefix('export ').partition('=')
        if sep and key in {'OPENCLAW_OPENAI_BASE_URL', 'OPENCLAW_OPENAI_API_KEY', 'OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))
    model = Model.from_env()
    prompts = dict(baseline=Path(args.baseline_prompt).read_text(), candidate=Path(args.candidate_prompt).read_text())
    report = dict(model=model.model, prompts={k:dict(sha256=hashlib.sha256(v.encode()).hexdigest(), characters=len(v))
                                            for k,v in prompts.items()}, runs=[])
    cases = load_cases(args.snapshot_db, args.cutoff_seq, args.snapshot_protocol)
    if args.cases:
        requested = set(args.cases)
        if not requested <= {case['name'] for case in cases}:
            raise ValueError('Unknown selected case')
        cases = [case for case in cases if case['name'] in requested]
    for turn in range(args.rounds):
        for case in cases:
            messages, refs = brief.build_messages(case['name'], case['bot_id'], case['cutoff_seq'], case['evidence'], case['sources'])
            variants = args.variants if turn % 2 == 0 else list(reversed(args.variants))
            for variant in variants:
                packagings = args.packagings if turn % 2 == 0 else list(reversed(args.packagings))
                for packaging in packagings:
                    request = package_messages(messages, prompts[variant], packaging)
                    start = time.monotonic()
                    entry = dict(name=case['name'], round=turn+1, variant=variant, packaging=packaging, rubric=case['rubric'],
                                 input_sha256=hashlib.sha256(messages[1].content.encode()).hexdigest())
                    try:
                        # Retries only for transport/protocol errors, exactly as production.
                        entry['sections'] = retry(model, request, lambda text: brief.parse_reply(text, set(refs)))
                        entry['status'] = 'ok'
                    except RuntimeError:
                        entry['status'] = 'failed_model_or_protocol'
                    entry['elapsed_s'] = round(time.monotonic()-start,2)
                    report['runs'].append(entry)
                    Path(args.output).write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
                    print(case['name'], turn+1, variant, packaging, entry['status'], flush=True)


def package_messages(messages, system, packaging):
    """One request, no simulated assistant replies or persistent dialogue state.

    Both arms have the same closing request and identical ordered basis records.
    Only metadata/basis placement within user-message boundaries changes.
    """
    payload = json.loads(messages[1].content)
    request = [Message('system',system)]
    if packaging == 'single':
        request.append(messages[1])
    elif packaging == 'messages':
        meta = {k:v for k,v in payload.items() if k != 'basis'}
        request.append(Message('user',json.dumps(meta,ensure_ascii=False,separators=(',',':'))))
        for entry in payload['basis']:
            request.append(Message('user',json.dumps(dict(basis=[entry]),ensure_ascii=False,separators=(',',':'))))
    else:
        raise ValueError('Unknown packaging')
    # Identical final request in both arms, so recency of the output request is controlled.
    request.append(Message('user','历史依据已全部提供。请依据以上全部basis，生成截至cutoff_seq的交接摘要。'))
    return request


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--env-file', required=True)
    parser.add_argument('--baseline-prompt', required=True)
    parser.add_argument('--candidate-prompt', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--rounds', type=int, choices=(1,2,3), default=2)
    parser.add_argument('--variants', nargs='+', choices=('baseline','candidate'), default=['baseline','candidate'])
    parser.add_argument('--packagings', nargs='+', choices=('single','messages'), default=['single'])
    parser.add_argument('--cases', nargs='+')
    parser.add_argument('--snapshot-protocol', choices=('handover-v1','matter-handover-v1'), default='handover-v1')
    parser.add_argument('--snapshot-db')
    parser.add_argument('--cutoff-seq', type=int, default=0)
    run(parser.parse_args())
