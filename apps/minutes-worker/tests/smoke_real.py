"""Explicit paid/network probe; excluded from unit test discovery."""
import argparse
import json
import os
from pathlib import Path
import tempfile
from minutes_worker.model import Model
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store


def run(env_file,output):
    for line in Path(env_file).read_text().splitlines():
        key,sep,value=line.strip().removeprefix('export ').partition('=')
        if sep and key in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(key,value.strip().strip('"').strip("'"))
    model=Model.from_env()
    key='b'*64
    checkpoints=[]
    with tempfile.TemporaryDirectory() as folder:
        store=Store(str(Path(folder)/'online.sqlite'))
        runtime=Runtime(store,model)
        def feed(texts,offset,completed=False):
            events=[dict(event_id=f'synthetic-{offset+i}',seq=offset+i,speaker='human_lin' if i%2 else 'bot_zhou',
                         text=text,lane='public-chat',occurred_at=1792454400000+(offset+i)*1000)
                    for i,text in enumerate(texts,1)]
            end=offset+len(texts)
            store.ingest(dict(view_key=key,session_id='synthetic-live-smoke',after_seq=offset,
                              scanned_through_seq=end,head_seq=end,completed=completed,events=events))
            for _ in range(40):
                if not runtime.step(key):break
            checkpoints.append(store.response(key))
        feed(['小林：周五寄送6份样品和6份说明书，由小林负责，使用普通快递。',
              '小周报告：外箱检查通过，内衬还没有检查。',
              '小林：运费预算先按10元记录。',
              '小周：收件地址由我在周四前确认。',
              '小林：刚才运费说错了，应当是5元，不是10元。'],0)
        feed(['小周报告：内衬有松动，需要更换后再寄送。',
              '小林：下面讨论接待排班，周五上午小许负责，下午小陈负责。'],5)
        feed([],7,True)
        result=dict(model=model.model,checkpoints=checkpoints,evidence=store.evidence(key,0,100))
        Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        if checkpoints[-1]['status']!='complete':raise RuntimeError('Real model stream did not complete; inspect output')
        print(json.dumps(dict(model=model.model,evidence=checkpoints[-1]['evidence_count'],
                              revision=checkpoints[-1]['revision'],status=checkpoints[-1]['status']),ensure_ascii=False))

if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--env-file',required=True);p.add_argument('--output',required=True)
    a=p.parse_args();run(a.env_file,a.output)
