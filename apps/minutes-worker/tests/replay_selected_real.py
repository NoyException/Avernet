"""Explicit real-model replay of selected BCS exports; never reuse legacy state.

Credentials are loaded internally from the specified env file, never printed or
copied into artifacts. The exports have unknown audiences: an explicit offline
session-public assumption is required, not a reconstruction of BCS authorization.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time

from minutes_worker import reference, writer
from minutes_worker.model import Model
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def load_model(env_file):
    allowed = {'OPENCLAW_OPENAI_BASE_URL', 'OPENCLAW_OPENAI_API_KEY', 'OPENCLAW_OPENAI_MODEL_ID'}
    for line in env_file.read_text().splitlines():
        key, sep, value = line.strip().removeprefix('export ').partition('=')
        if sep and key in allowed:
            os.environ[key] = value.strip().strip('"').strip("'")
    return Model.from_env()


def convert(root, entry, assume_public):
    if not assume_public:
        raise ValueError('Explicit offline audience assumption required')
    source = root / entry['json_file']
    rows = json.loads(source.read_text())
    if len(rows) != int(entry['raw_record_count']):
        raise ValueError('Raw export count mismatch')
    selected = {}
    for row in rows:
        if (row['env'], row['session_id']) != (entry['env'], entry['session_id']):
            raise ValueError('Source session mismatch')
        if row['status'] != 'normal' or row['message_type'] != 'chat' or row['sender_type'] not in {'human', 'bot'}:
            continue
        if row['audience_kind'] or row['audience_actor_ids_json']:
            raise ValueError('Unexpected audience: this replay only handles the documented empty-audience export')
        previous = selected.setdefault(row['message_id'], row)
        if previous != row:
            raise ValueError('Conflicting delivery copies')
    ordered = sorted(selected.values(), key=lambda row: int(row['session_seq']))
    if len(ordered) != int(entry['dialogue_turn_count']):
        raise ValueError('Dialogue export count mismatch')
    if len({int(row['session_seq']) for row in ordered}) != len(ordered):
        raise ValueError('Conflicting source positions')
    events = []
    for seq, row in enumerate(ordered, 1):
        try:
            content = json.loads(row['content'])
        except ValueError:
            content = row['content']
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        if not isinstance(text, str) or not text.strip():
            raise ValueError('Empty dialogue')
        events.append(dict(event_id=row['message_id'], seq=seq, speaker=row['sender_id'], text=text,
                           occurred_at=int(row['created_at']), lane='offline-session-public',
                           reference_readers=['offline-session-public']))
    return events, hashlib.sha256(source.read_bytes()).hexdigest()


class Audit:
    def __init__(self, model, folder):
        self.model, self.folder, self.records = model, folder, []

    def complete(self, messages):
        stage = 'writer' if messages[0].content == writer.SYSTEM else 'extraction'
        if stage == 'extraction' and messages[0].content != reference.SYSTEM:
            raise ValueError('Unexpected model stage')
        envelope = dict(model=self.model.model, temperature=0, messages=[asdict(m) for m in messages],
                        max_tokens=8192, enable_thinking=False)
        record = dict(index=len(self.records) + 1, stage=stage, messages=envelope['messages'],
                      message_bytes=writer.message_bytes(messages),
                      envelope_bytes=len(json.dumps(envelope, ensure_ascii=False).encode()))
        self.records.append(record)
        assert record['message_bytes'] <= 98304
        assert record['envelope_bytes'] <= 131072
        start = time.monotonic()
        try:
            record['response'] = self.model.complete(messages)
            if stage == 'writer':
                payload = json.loads(messages[1].content)
                allowed = {e['evidence_id'] for role in ('TAIL_SUPPORT', 'NEW_UPDATES', 'REFERENCE_ONLY') for e in payload[role]}
                try:
                    writer.parse_reply(record['response'], allowed, [e['evidence_id'] for e in payload['NEW_UPDATES']])
                    record['validation'] = 'accepted'
                except (ValueError, KeyError, TypeError) as error:
                    record['validation'] = 'rejected'
                    record['validation_error'] = type(error).__name__
                    # Only our fixed parser messages, never provider bodies/URLs.
                    if type(error) is ValueError and not isinstance(error, json.JSONDecodeError):
                        record['validation_reason'] = str(error)
            return record['response']
        except Exception as error:
            record['error_type'] = type(error).__name__
            if hasattr(error, 'reason'):
                record['reason_type'] = type(error.reason).__name__
            if isinstance(getattr(error, 'code', None), int):
                record['http_status'] = error.code
            # Do not stringify network exceptions: these may contain endpoints.
            raise
        finally:
            record['seconds'] = round(time.monotonic() - start, 3)
            dump(self.folder / f"call-{record['index']:03d}.json", record)


def erasure(previous, current):
    # Character-LCP incremental erasure, normalized by final displayed length.
    limit = min(len(previous), len(current))
    prefix = 0
    while prefix < limit and previous[prefix] == current[prefix]:
        prefix += 1
    return len(previous) - prefix


def replay(model, output, label, entry, events, max_recovery_rounds=0):
    folder = output / label
    folder.mkdir()
    dump(folder / 'sources.json', events)
    session = f"bcs-selected:{entry['env']}:{entry['session_id']}"
    key = hashlib.sha256((session + ':tail-blocks-v1-n12-collaboration-v3').encode()).hexdigest()
    store = Store(str(folder / 'state.sqlite'))
    audit = Audit(model, folder)
    runtime = Runtime(store, audit)
    snapshots, prior, erased, invariants = [], '', 0, []
    start = time.monotonic()
    recovery_trace = []
    stop_reason = None

    def capture(before):
        nonlocal prior, erased
        row = store.row(key)
        result = store.response(key)
        doc = json.loads(row['document'])
        text = result['fixed_markdown'] + result['editable_markdown']
        assert result['fixed_markdown'].startswith(before['fixed_markdown'])
        assert doc['active'] == writer.support(doc['tail_blocks'])
        if result['revision'] != before['revision']:
            erased += erasure(prior, text)
            prior = text
        snapshot = dict(result, written=row['written'], active=doc['active'],
                        hot_bytes=len(row['document'].encode()), fixed_blocks=doc['fixed_count'],
                        tail_blocks=doc['tail_blocks'], calls=len(audit.records))
        snapshots.append(snapshot)
        dump(folder / 'snapshots.json', snapshots)
        return result

    def interrupted(result):
        return result['status'] == 'retry_wait' or result['status'].startswith('failed')

    def drain():
        nonlocal stop_reason
        pending_recovery = None
        for _ in range(400):
            before = store.response(key)
            old = store.row(key)
            more = runtime.step(key)
            result = capture(before)
            if pending_recovery is not None:
                now = store.row(key)
                pending_recovery.update(status_after=result['status'], calls_after=len(audit.records),
                    checkpoint_after={f:now[f] for f in ('written', 'rendered', 'revision', 'extracted')},
                    stage_committed=any(now[f] != old[f] for f in ('written', 'rendered', 'revision', 'extracted')))
                dump(folder / 'recovery.json', recovery_trace)
                pending_recovery = None
            if interrupted(result):
                now = store.row(key)
                assert all(now[f] == old[f] for f in ('document', 'written', 'rendered', 'revision', 'extracted'))
                invariants.append('failure_did_not_advance_stage')
                if result['status'] == 'retry_wait' and len(recovery_trace) < max_recovery_rounds:
                    with store.lock:
                        state = dict(store.db.execute('SELECT * FROM retry_state WHERE view_key=?', (key,)).fetchone())
                    assert not state['blocked']
                    delay = max(0, state['next_retry_at'] - time.time())
                    pending_recovery = dict(round=len(recovery_trace) + 1, stage=state['stage'],
                        attempts=state['attempts'], error_code=state['error_code'], error_type=state['error_type'],
                        http_status=state['http_status'], next_retry_at=state['next_retry_at'], wait_seconds=delay,
                        checkpoint_before={f:now[f] for f in ('written', 'rendered', 'revision', 'extracted')},
                        calls_before=len(audit.records))
                    recovery_trace.append(pending_recovery)
                    dump(folder / 'recovery.json', recovery_trace)
                    print(json.dumps(dict(label=label, event='recovery_wait',
                        round=pending_recovery['round'], stage=state['stage'], wait_seconds=round(delay, 3))), flush=True)
                    waiting = time.monotonic()
                    # Follow the durable due time; no /retry, resume, clock advance or state mutation.
                    while time.time() < state['next_retry_at']:
                        time.sleep(max(0, state['next_retry_at'] - time.time()))
                    pending_recovery['actual_wait_seconds'] = round(time.monotonic() - waiting, 3)
                    continue
                stop_reason = 'recovery_limit' if result['status'] == 'retry_wait' else 'blocked'
            if not more:
                return result
        raise RuntimeError('Replay did not settle')

    try:
        result = None
        for start_seq in range(0, len(events), 5):
            batch = events[start_seq:start_seq + 5]
            store.ingest(dict(view_key=key, session_id=session, after_seq=start_seq,
                              scanned_through_seq=batch[-1]['seq'], head_seq=batch[-1]['seq'], completed=False, events=batch))
            result = drain()
            if interrupted(result):
                break
        flush_calls = None
        if not interrupted(result):
            calls_before = len(audit.records)
            text_before = result['fixed_markdown'] + result['editable_markdown']
            end = len(events)
            store.ingest(dict(view_key=key, session_id=session, after_seq=end, scanned_through_seq=end,
                              head_seq=end, completed=True, events=[]))
            result = drain()
            flush_calls = len(audit.records) - calls_before
            assert flush_calls == 0
            assert result['fixed_markdown'] == text_before
            assert result['editable_markdown'] == ''
            before = result
            assert runtime.step(key) is False
            assert store.response(key) == before
            invariants.extend(['zero_model_flush', 'flush_exact_text', 'idempotent_completion'])
        row = store.row(key)
        evidence = store.evidence(key, limit=100000)
        dump(folder / 'recovery.json', recovery_trace)
        dump(folder / 'evidence.json', evidence)
        dump(folder / 'result.json', result)
        (folder / 'minutes.md').write_text(result['fixed_markdown'] + result['editable_markdown'])
        totals = dict(label=label, status=result['status'], source_count=len(events),
                      observed=result['observed_through_seq'], extracted=result['extracted_through_seq'],
                      rendered=result['rendered_through_seq'], evidence=len(evidence), written=row['written'],
                      recovery_rounds=len(recovery_trace), recovery_commits=sum(r.get('stage_committed', False) for r in recovery_trace),
                      recovery_wait_seconds=round(sum(r.get('actual_wait_seconds', 0) for r in recovery_trace), 3),
                      stop_reason=stop_reason, calls=len(audit.records), extraction_calls=sum(r['stage']=='extraction' for r in audit.records),
                      writer_calls=sum(r['stage']=='writer' for r in audit.records),
                      rejected_writer_replies=sum(r.get('validation')=='rejected' for r in audit.records),
                      transport_errors=sum('error_type' in r for r in audit.records),
                      max_message_bytes=max((r['message_bytes'] for r in audit.records), default=0),
                      max_envelope_bytes=max((r['envelope_bytes'] for r in audit.records), default=0),
                      max_active=max((len(s['active']) for s in snapshots), default=0),
                      max_hot_bytes=max((s['hot_bytes'] for s in snapshots), default=0),
                      fixed_blocks=json.loads(row['document'])['fixed_count'],
                      normalized_erasure=round(erased / max(1, len(prior)), 6), erased_characters=erased,
                      flush_calls=flush_calls, seconds=round(time.monotonic()-start, 3),
                      invariants=['immutable_fixed_prefix', 'active_matches_tail_support', 'message_and_envelope_budgets']+invariants)
        dump(folder / 'summary.json', totals)
        print(json.dumps(totals, ensure_ascii=False), flush=True)
        return totals
    finally:
        store.db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file', type=Path, required=True)
    parser.add_argument('--input', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--assume-session-public', action='store_true')
    parser.add_argument('--sessions', default='', help='Optional comma-separated two-digit session numbers')
    parser.add_argument('--max-recovery-rounds', type=int, default=0,
                        help='Opt-in per-session recovery dispatch limit; default saves at first retry_wait')
    args = parser.parse_args()
    if args.max_recovery_rounds < 0:
        parser.error('--max-recovery-rounds must be nonnegative')
    os.umask(0o077)
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[3]):
        raise ValueError('Write private replay artifacts outside the repository')
    args.output.mkdir(parents=True, exist_ok=False)
    model = load_model(args.env_file)
    manifest = json.loads((args.input / 'manifest.json').read_text())
    selected = set(args.sessions.split(',')) if args.sessions else set()
    cases = []
    for entry in manifest['sessions']:
        number = Path(entry['json_file']).name[:2]
        if selected and number not in selected:
            continue
        events, digest = convert(args.input, entry, args.assume_session_public)
        cases.append((f'BCS-{number}', entry, events, digest))
    if not cases:
        raise ValueError('No selected sessions')
    code = Path(__file__).resolve().parents[1] / 'minutes_worker'
    dump(args.output / 'manifest.json', dict(started=datetime.now(timezone.utc).isoformat(),
         model=model.model, algorithm=json.loads((code.parent / 'algorithm.json').read_text()),
         code_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(code.iterdir()) if p.is_file()},
         source_sha256={label:digest for label,_,_,digest in cases},
         visibility='offline assumed session-public; real audience unknown; not an authorization test',
         extraction_and_writer='unmodified production Runtime, concurrency=2; direct stage driver, not background scheduler; no manual retry',
         recovery=dict(max_rounds_per_session=args.max_recovery_rounds,
                       policy='wait real durable next_retry_at; blocked/limit preserves pending state; no injected faults'),
         harness_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
         erasure='sum(len(previous)-character_LCP(previous,current))/len(final_display), revision changes only'))
    results = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(replay, model, args.output, label, entry, events, args.max_recovery_rounds):label for label,entry,events,_ in cases}
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception as error:
                # Keep provider URLs, response bodies and credentials out of logs.
                result = dict(label=futures[future], status='harness_error', error_type=type(error).__name__)
                results.append(result)
                print(json.dumps(result), flush=True)
            dump(args.output / 'summary.json', sorted(results, key=lambda r:r['label']))
    raise SystemExit(0 if all(r['status']=='complete' for r in results) else 1)


if __name__ == '__main__':
    main()
