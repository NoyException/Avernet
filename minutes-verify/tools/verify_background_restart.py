"""Offline process-restart probe of the production periodic Worker, with a scripted model."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time

from minutes_worker.processor import Worker
from minutes_worker.store import Store
from minutes_worker import reference, writer

KEY = hashlib.sha256(b'handoff-background-restart').hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')


class ScriptedModel:
    def __init__(self, folder, failing):
        self.folder, self.failing, self.index = folder, failing, 0

    def complete(self,messages):
        self.index += 1
        stage = 'extraction' if messages[0].content == reference.SYSTEM else 'writer'
        dump(self.folder/f'call-{self.index:03d}.json',dict(stage=stage,failing=self.failing))
        if self.failing:
            return 'synthetic malformed JSON'
        if stage == 'extraction':
            return json.dumps(dict(evidences=[dict(statement='负责人确认采购上限800元。',detail=None,
                              statement_type='decision_constraint',source_event_ids=['m1'])]))
        payload = json.loads(messages[1].content)
        return json.dumps(dict(tail_blocks=[dict(markdown='采购上限800元。',
                          evidence_ids=[e['evidence_id'] for e in payload['NEW_UPDATES']])]),ensure_ascii=False)


def child(folder, failing):
    folder.mkdir()
    store = Store(str(folder.parent/'state.sqlite'))
    worker = Worker(store,ScriptedModel(folder,failing))
    worker.start()  # No wake(), recover(), GET, ingest or manual retry in either process.
    deadline = time.monotonic()+30
    try:
        while time.monotonic() < deadline:
            row = store.row(KEY)
            if row['status'] == ('retry_wait' if failing else 'complete'):
                worker.close()
                worker = None
                state = store.db.execute('SELECT * FROM retry_state WHERE view_key=?',(KEY,)).fetchone()
                dump(folder/'result.json',dict(row=row,retry=dict(state) if state else None,
                    completed_at=time.time(),queue=store.db.execute('SELECT COUNT(*) FROM work_queue').fetchone()[0]))
                return
            time.sleep(0.05)
        raise RuntimeError('Background process did not settle')
    finally:
        if worker is not None:
            worker.close()
        store.db.close()


def run(output):
    os.umask(0o077)
    output.mkdir(parents=True,exist_ok=False)
    store = Store(str(output/'state.sqlite'))
    event = dict(event_id='m1',seq=1,speaker='负责人',text='采购上限800元。',
                 occurred_at=1793059200000,lane='public',reference_readers=['reader'])
    store.ingest(dict(view_key=KEY,session_id='restart-probe',after_seq=0,scanned_through_seq=1,
                     head_seq=1,completed=True,events=[event]))
    store.db.close()  # Input is durably accepted before either worker exists.
    started = time.monotonic()
    for phase in ('fail','resume'):
        with (output/f'{phase}.log').open('w') as log:
            subprocess.run([sys.executable,__file__,'--child',phase,'--output',str(output/phase)],
                           check=True,stdout=log,stderr=log,timeout=45)
    first = json.loads((output/'fail/result.json').read_text())
    final = json.loads((output/'resume/result.json').read_text())
    assert first['row']['extracted'] == first['row']['rendered'] == 0
    assert first['queue']==1 and first['retry']['attempts']==1
    assert final['row']['extracted']==final['row']['rendered']==1
    assert final['completed_at'] >= first['retry']['next_retry_at']
    assert final['retry'] is None and final['queue']==0
    store = Store(str(output/'state.sqlite'))
    try:
        assert store.response(KEY)['fixed_markdown']=='采购上限800元。'
    finally:
        store.db.close()
    code = Path(reference.__file__).resolve().parent
    result = dict(status='complete',model='scripted offline; no provider calls',processes=2,
        initial_model_calls=len(list((output/'fail').glob('call-*.json'))),
        resumed_model_calls=len(list((output/'resume').glob('call-*.json'))),
        before=first,after=final,seconds=round(time.monotonic()-started,3),
        no_external_wake=True,real_clock=True,
        code_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(code.iterdir()) if p.is_file()})
    dump(output/'summary.json',result)
    print(json.dumps(dict(status='complete',processes=2,seconds=result['seconds'])))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--child',choices=('fail','resume'))
    args = parser.parse_args()
    if args.child:
        child(args.output,args.child=='fail')
    else:
        run(args.output)
