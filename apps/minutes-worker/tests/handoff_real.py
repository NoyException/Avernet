"""Supplement handoff evidence with real Bot briefs and a synthetic human-minutes/Bot-brief flow."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import time

from minutes_worker import brief, reference, writer
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store
from replay_selected_real import load_model

SYSTEMS = {reference.SYSTEM: 'extraction', writer.SYSTEM: 'writer', brief.SYSTEM: 'brief'}


def dump(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2,default=asdict)+'\n')


class Audit:
    def __init__(self, model, folder):
        self.model, self.folder, self.records = model, folder, []

    def complete(self, messages):
        stage = SYSTEMS[messages[0].content]
        envelope = dict(model=self.model.model, temperature=0, max_tokens=8192, enable_thinking=False,
                        messages=[asdict(m) for m in messages])
        record = dict(index=len(self.records)+1, stage=stage, messages=envelope['messages'],
                      message_bytes=writer.message_bytes(messages),
                      envelope_bytes=len(json.dumps(envelope, ensure_ascii=False).encode()))
        self.records.append(record)
        assert record['envelope_bytes'] <= 131072
        start = time.monotonic()
        try:
            record['response'] = self.model.complete(messages)
            return record['response']
        except Exception as error:
            record['error_type'] = type(error).__name__
            if type(getattr(error, 'code', None)) is int:
                record['http_status'] = error.code
            raise
        finally:
            record['seconds'] = round(time.monotonic()-start, 3)
            dump(self.folder/f"call-{record['index']:03d}.json", record)


def drive(store, runtime, key, folder, limit=3):
    snapshots, recoveries = [], []
    for _ in range(300):
        before = store.row(key)
        more = runtime.step(key)
        row = store.row(key)
        snapshots.append(store.response(key))
        dump(folder/'snapshots.json', snapshots)
        if row['status'] == 'retry_wait':
            assert all(row[f] == before[f] for f in ('document','written','rendered','revision','extracted'))
            if len(recoveries) >= limit:
                break
            with store.lock:
                state = dict(store.db.execute('SELECT * FROM retry_state WHERE view_key=?',(key,)).fetchone())
            recoveries.append(state)
            dump(folder/'recovery.json', recoveries)
            while time.time() < state['next_retry_at']:
                time.sleep(max(0, state['next_retry_at']-time.time()))
            continue
        if not more:
            break
    else:
        raise RuntimeError('Supplement did not settle')
    dump(folder/'recovery.json', recoveries)
    return row


def page(key, session, events, head, after=0, completed=True):
    return dict(view_key=key, session_id=session, after_seq=after, scanned_through_seq=head,
                head_seq=head, completed=completed, events=events)


def run_brief(model, folder, label, events, cutoff, bot='offline-reader'):
    folder.mkdir()
    dump(folder/'sources.json', events)
    key = hashlib.sha256((label+':'+bot+':matter-handover-v1').encode()).hexdigest()
    audit = Audit(model, folder)
    store = Store(str(folder/'state.sqlite'))
    start = time.monotonic()
    try:
        brief.prepare(store, dict(view_key=key, bot_id=bot, cutoff_seq=cutoff))
        store.ingest(page(key, label, events, cutoff))
        row = drive(store, Runtime(store,audit), key, folder)
        result = brief.read(store,key)
        evidence = store.evidence(key,limit=1001)
        dump(folder/'result.json',result)
        dump(folder/'evidence.json',evidence)
        (folder/'brief.md').write_text(result['markdown']+'\n')
        assert all(r['stage'] != 'writer' for r in audit.records)
        if result['status'] == 'ready':
            assert row['written'] == 0 and row['extracted'] == cutoff
            allowed = {e['event_id'] for e in events}
            assert all(set(ids) <= allowed for ids in result['references'].values())
            assert not store.db.execute('SELECT 1 FROM retry_state').fetchone()
            assert not store.db.execute('SELECT 1 FROM work_queue').fetchone()
            calls = len(audit.records)
            assert Runtime(store,audit).step(key) is False
            assert len(audit.records) == calls
        summary = dict(label=label, status=result['status'], cutoff=cutoff, source_count=len(events),
                       evidence=len(evidence), matters=len(result['matters']), calls=len(audit.records),
                       extraction_calls=sum(r['stage']=='extraction' for r in audit.records),
                       brief_calls=sum(r['stage']=='brief' for r in audit.records),
                       seconds=round(time.monotonic()-start,3), no_human_writer=True)
        dump(folder/'summary.json',summary)
        print(json.dumps(summary),flush=True)
        return summary
    finally:
        store.db.close()


def synthetic_events():
    rows = [('public','负责人','本次采购上限800元，必须含税，运费不超过40元。'),
            ('private','负责人','仅向A确认：采购上限改为900元，其他要求不变。'),
            ('public','负责人','负责人共同决定：采购上限统一为1000元，替代此前所有上限约定，其他要求不变。'),
            ('public','小林','小林报告：外箱检查通过，内衬尚未检查。'),
            ('public','负责人','请小周在周五前提交内衬检查结果。'),
            ('public','小周','小周报告：内衬检查已经完成，通过。')]
    return [dict(event_id=f'm{i}',seq=i,speaker=speaker,text=text,lane=lane,
                 reference_readers=['A'] if lane=='private' else ['A','B'],
                 occurred_at=1793059200000+i*1000)
            for i,(lane,speaker,text) in enumerate(rows,1)]


def run_synthetic(model, root):
    root.mkdir()
    events = synthetic_events()
    dump(root/'sources.json',events)
    folder = root/'human'; folder.mkdir()
    store = Store(str(folder/'state.sqlite'))
    audit = Audit(model,folder)
    key = hashlib.sha256(b'handoff-synthetic-human-A').hexdigest()
    try:
        runtime = Runtime(store,audit)
        store.ingest(page(key,'synthetic-procurement',events[:5],5,completed=False))
        drive(store,runtime,key,folder)
        store.ingest(page(key,'synthetic-procurement',events[5:],6,after=5,completed=False))
        drive(store,runtime,key,folder)
        before = store.response(key)
        before_calls = len(audit.records)
        store.ingest(page(key,'synthetic-procurement',[],6,after=6))
        row = drive(store,runtime,key,folder)
        result = store.response(key)
        evidence = store.evidence(key,limit=1000)
        assert row['status']=='complete' and len(audit.records)==before_calls
        assert result['fixed_markdown']==before['fixed_markdown']+before['editable_markdown']
        dump(folder/'result.json',result); dump(root/'evidence.json',evidence)
        (folder/'minutes.md').write_text(result['fixed_markdown'])
    finally:
        store.db.close()
    bot_results = []
    for bot in ('A','B'):
        visible = [e for e in events if bot=='A' or e['lane']=='public']
        bot_results.append(run_brief(model,root/f'bot-{bot}','synthetic-procurement',visible,6,bot))
    bot_b = json.loads((root/'bot-B/result.json').read_text())
    checks = dict(bot_a_ready=bot_results[0]['status']=='ready',
                  bot_b_ready=bot_results[1]['status']=='ready',
                  B_brief_excludes_private='900元' not in bot_b['markdown']
                  and all('m2' not in ids for ids in bot_b['references'].values()))
    summary = dict(status='complete',human_calls=len(audit.records),
                   bot_calls=sum(r['calls'] for r in bot_results),evidence=len(evidence),checks=checks,
                   bot_results=bot_results,note='Checks cover readiness and the private source; review full texts for semantic quality.')
    dump(root/'summary.json',summary)
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--env-file',type=Path,required=True)
    parser.add_argument('--replay-root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args = parser.parse_args()
    os.umask(0o077)
    if args.output.resolve().is_relative_to(Path(__file__).resolve().parents[3]):
        raise ValueError('Write private artifacts outside the repository')
    args.output.mkdir(parents=True,exist_ok=False)
    model = load_model(args.env_file)
    baseline = json.loads((args.replay_root/'manifest.json').read_text())
    code = Path(__file__).resolve().parents[1]/'minutes_worker'
    hashes = {p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(code.iterdir()) if p.is_file()}
    assert hashes == baseline['code_sha256']
    assert model.model == baseline['model']
    dump(args.output/'manifest.json',dict(started=datetime.now(timezone.utc).isoformat(),
        model=model.model,code_sha256=hashes,baseline_manifest_sha256=hashlib.sha256((args.replay_root/'manifest.json').read_bytes()).hexdigest(),
        script_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        visibility='BCS exports use the same offline session-public assumption; synthetic A/B use explicit readers',
        max_recovery_rounds=3))
    results = []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {}
        for folder in sorted(args.replay_root.glob('BCS-*')):
            events = json.loads((folder/'sources.json').read_text())
            futures[pool.submit(run_brief,model,args.output/folder.name,folder.name,events,20)] = folder.name
        for future in as_completed(futures):
            try:
                results.append(future.result())
            except Exception as error:
                result = dict(label=futures[future],status='experiment_error',error_type=type(error).__name__)
                results.append(result); print(json.dumps(result),flush=True)
            dump(args.output/'bcs-summary.json',sorted(results,key=lambda r:r['label']))
    synthetic = run_synthetic(model,args.output/'synthetic')
    totals = dict(bcs_sessions=len(results),bcs_ready=sum(r['status']=='ready' for r in results),
                  bcs_calls=sum(r.get('calls',0) for r in results),synthetic=synthetic)
    dump(args.output/'summary.json',totals)
    raise SystemExit(0 if totals['bcs_ready']==10 and all(synthetic['checks'].values()) else 1)


if __name__=='__main__':
    main()
