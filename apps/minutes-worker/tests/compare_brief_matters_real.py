"""Opt-in one-shot four-column vs matter-organized protocol comparison."""
import argparse
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import time
from minutes_worker import brief, brief_matters
from minutes_worker.model import Model, retry
from compare_brief_status_real import load_cases


def run(args):
    os.umask(0o077)
    for line in Path(args.env_file).read_text().splitlines():
        key, sep, value = line.strip().removeprefix('export ').partition('=')
        if sep and key in {'OPENCLAW_OPENAI_BASE_URL', 'OPENCLAW_OPENAI_API_KEY', 'OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(key, value.strip().strip('"').strip("'"))
    model = Model.from_env()
    cases = load_cases(args.snapshot_db, args.cutoff_seq, args.snapshot_protocol)
    fresh = json.loads(Path(__file__).with_name('fixtures').joinpath('brief_matters_holdout.json').read_text())
    for case in fresh:
        case.update(bot_id='reader', cutoff_seq=len(case['basis']),
                    evidence=[dict(statement=e['statement'], detail=e['detail'], statement_type=e['statement_type'],
                                   source_seq=e['source_seq'], source_event_ids=[e['ref']]) for e in case['basis']],
                    sources=[dict(event_id=e['ref'], speaker=e['speakers'][0]) for e in case['basis']])
    cases += fresh
    prompts = dict(columns=Path(__file__).with_name('fixtures').joinpath('brief_handover_v1.txt').read_text(),
                   matters=brief_matters.SYSTEM)
    report = dict(model=model.model, prompts={k:dict(sha256=hashlib.sha256(v.encode()).hexdigest(), characters=len(v))
                                            for k,v in prompts.items()}, runs=[])
    for turn in range(args.rounds):
        for case in cases:
            messages, refs = brief.build_messages(case['name'], case['bot_id'], case['cutoff_seq'], case['evidence'], case['sources'])
            for variant in (args.variants if turn % 2 == 0 else list(reversed(args.variants))):
                request = [replace(messages[0], content=prompts[variant]), messages[1]]
                decoder = brief.parse_reply if variant == 'columns' else brief_matters.parse_reply
                entry = dict(name=case['name'], round=turn+1, variant=variant, rubric=case['rubric'],
                             input_sha256=hashlib.sha256(messages[1].content.encode()).hexdigest())
                start = time.monotonic()
                try:
                    entry['output'] = retry(model, request, lambda text: decoder(text, set(refs)))
                    entry['status'] = 'ok'
                except RuntimeError:
                    entry['status'] = 'failed_model_or_protocol'
                entry['elapsed_s'] = round(time.monotonic()-start,2)
                report['runs'].append(entry)
                Path(args.output).write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
                print(case['name'],turn+1,variant,entry['status'],flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--env-file', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--rounds', type=int, choices=(1,2,3), default=2)
    parser.add_argument('--variants', nargs='+', choices=('columns','matters'), default=['columns','matters'])
    parser.add_argument('--snapshot-protocol', choices=('handover-v1','matter-handover-v1'), default='handover-v1')
    parser.add_argument('--snapshot-db')
    parser.add_argument('--cutoff-seq', type=int, default=0)
    run(parser.parse_args())
