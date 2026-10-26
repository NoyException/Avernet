"""Real-model active-query simulator: one optional search, no online tool install."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict
import hashlib
import html
import json
import os
from pathlib import Path
from minutes_worker.model import Model, retry
from minutes_worker.prompts import Message
from minutes_worker.retrieval import RetrievalTurn
from minutes_worker.retrieval_io import decode
from compare_reference_pipeline_real import Audit, dump
from compare_retrieval_real import BOT_SYSTEM, digest
from analyze_reference_pipeline import markdown

DECIDE='''你是协作Bot，当前没有群聊历史正文，但有一个search_history工具，可查询你获准的历史。你不能指定其他Bot身份或扩大权限。
根据问题决定是否需要查询。只输出以下一种JSON：
{"action":"search_history","query":"简短自然语言查询"}
或 {"action":"answer","answer":"不需要历史即可确定的回答"}。
缺历史且问题依赖先前约定时应查询，不猜测历史。最多查一次，工具结果之后给最终回答。'''


def decision(text):
    obj=json.loads(text)
    if not isinstance(obj,dict):raise ValueError('Invalid tool decision')
    action=obj.get('action');field='query' if action=='search_history' else 'answer'
    if action not in {'search_history','answer'} or set(obj)!={'action',field}:
        raise ValueError('Unknown action/arguments')
    if not isinstance(obj[field],str) or not obj[field].strip() or len(obj[field])>16000:
        raise ValueError('Invalid action content')
    return obj


def one(record,config,output):
    s=decode(record['snapshot']);name=record['name'];q=record['query']
    fingerprint=digest(dict(input=record,decision_system=DECIDE,answer_system=BOT_SYSTEM,context_protocol='rendered-only-v1'))
    path=output/(name+'.json')
    if path.exists():
        old=json.loads(path.read_text())
        if old['input_sha256']!=fingerprint:raise ValueError('Tool resume mismatch')
        return old
    audit=Audit(Model(*config));memory=None;chosen={};answer=''
    try:
        chosen=retry(audit,[Message('system',DECIDE),Message('user',q)],decision)
        if chosen['action']=='search_history':
            memory=RetrievalTurn(s).search_history(chosen['query'])
            messages=[Message('system',BOT_SYSTEM),Message('user',q),
                      Message('assistant',json.dumps(chosen,ensure_ascii=False)),
                      Message('user',memory.rendered_context or memory.status)]
            def valid(text):
                if not text.strip():raise ValueError('Empty answer')
                return text
            answer=retry(audit,messages,valid)
        else:answer=chosen['answer']
        status='complete'
    except RuntimeError:status='failed_model_or_protocol'
    result=dict(name=name,query=q,input_sha256=fingerprint,status=status,decision=chosen,
                memory=memory.payload() if memory else None,answer=answer,calls=audit.calls,
                protocol='local-json-tool-simulator-v1; not deployed native function calling')
    dump(path,result);print(name,status,chosen.get('action'),flush=True);return result


def main(args):
    os.umask(0o077)
    for line in Path(args.env_file).read_text().splitlines():
        k,sep,v=line.strip().removeprefix('export ').partition('=')
        if sep and k in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
            os.environ.setdefault(k,v.strip().strip('"').strip("'"))
    model=Model.from_env();config=(model.url,model.api_key,model.model)
    folder=Path(args.experiment);output=folder/'tool';output.mkdir(exist_ok=True)
    auto=json.loads((folder/'answers.json').read_text());items=[]
    for path in sorted((folder/'relations').glob('*.json')):
        r=json.loads(path.read_text());name=r['name']
        if r['status']!='complete' or not (name.endswith('-candidate') or name.startswith('synthetic-')):continue
        q=next(x['query'] for x in auto if x['name']==name)
        items.append(dict(name=name,query=q,snapshot=r['snapshot']))
    dump(output/'manifest.json',dict(model=model.model,inputs_sha256=digest(items),rounds=1,
         protocol='local-json-tool-simulator-v1',max_searches=1,
         implementation_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in
             sorted(Path(__file__).parents[1].joinpath('minutes_worker').glob('retrieval*.py'))}))
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=[f.result() for f in as_completed([pool.submit(one,r,config,output) for r in items])]
    dump(output/'results.json',sorted(results,key=lambda x:x['name']))
    parts=['<!doctype html><meta charset="utf-8"><title>Bot主动检索实验</title><style>body{font:16px/1.7 system-ui;max-width:1100px;margin:auto;padding:24px}pre{white-space:pre-wrap;background:#f5f7fa;padding:15px}article{border-top:1px solid #ccc;margin-top:24px}</style>',
           '<h1>Bot主动检索：本地工具协议模拟</h1><p>真实模型自己决定是否查询、形成查询。最多一次查询。复用同一冻结快照，无扩大权限。不是线上BCS工具安装或原生function-calling验收。</p>']
    for r in sorted(results,key=lambda x:x['name']):
        parts+=['<article><h2>'+html.escape(r['name'])+'</h2><p>'+html.escape(r['query'])+'</p><pre>'+html.escape(json.dumps(r['decision'],ensure_ascii=False))+'</pre>',markdown(r['answer']),'<details><summary>实际工具返回</summary><pre>'+html.escape(json.dumps(r['memory'],ensure_ascii=False,indent=2))+'</pre></details></article>']
    (output/'index.html').write_text(''.join(parts))
    return 0 if all(r['status']=='complete' for r in results) else 1


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--experiment',required=True);p.add_argument('--env-file',required=True)
    raise SystemExit(main(p.parse_args()))
