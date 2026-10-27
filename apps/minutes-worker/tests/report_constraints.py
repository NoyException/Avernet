"""Offline audit of sequential constraint writing, including non-blind manual notes."""
import argparse
from dataclasses import asdict
import hashlib
import html
import json
from pathlib import Path

from compare_constraints_real import load_ledger
from compare_retrieval_real import digest
from minutes_worker.constraints import Ledger
from minutes_worker.constraint_updates import messages, parse
from minutes_worker.retrieval_io import decode, encode
from compare_reference_pipeline_real import dump


def report(root):
    ref=json.loads((root/'reference.json').read_text());mf=json.loads((root/'manifest.json').read_text())
    sha=hashlib.sha256((root/'reference.json').read_bytes()).hexdigest()
    if sha!=(root/'reference.sha256').read_text() or sha!=mf['binding']['reference_sha256']:
        raise ValueError('Reference changed')
    for filename,expected in mf['binding']['implementation'].items():
        if hashlib.sha256((root/'frozen-code'/filename).read_bytes()).hexdigest()!=expected:
            raise ValueError('Captured implementation differs')
    reviews=json.loads((root/'manual-review.json').read_text())
    valid=json.loads((root/'reference-validity.json').read_text()).get('bcs_reference_valid',False)
    results=json.loads((root/'results.json').read_text());items={i['name']:i for i in ref['items']}
    if {r['name'] for r in results}!=items.keys():raise ValueError('Missing results')
    calls=0;failures=0;steps=0;esc=html.escape
    out=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>约束版本候选 · 首轮测试</title>',
         '<style>body{font:16px/1.7 system-ui;max-width:1200px;margin:auto;padding:24px;color:#243044}section{border:1px solid #ccd5df;border-radius:8px;padding:18px;margin:16px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6f8;padding:12px}</style>',
         '<h1>约束版本与授权投影 · 首轮候选</h1><p>每批一次真实Flash更新；读取时机械授权投影和检索。没有Fact归并、额外模型校验或语义重试，未接在线默认。</p>',
         '<p>授权模拟使用全授权写入账本后对不同读取者投影，不代表多授权写入管线或真实BCS权限集成已验收。分支仍可能漏连。</p>',
         '<p><a href="reference.json">原冻结参考</a> · <a href="reference-validity.json">参考有效性说明</a> · <a href="manual-review.json">逐视图人工核对</a> · <a href="manifest.json">模型与版本</a></p>',
         '<h2>注意</h2><p>首轮BCS07预设核对项误用了旧数据口径，已独立保留；本轮是否使用纠正后的参考见下方说明。数据和旧输出已见，不作盲测泛化声明。</p>']
    out.append('<p>本轮BCS参考有效性：'+('已纠正并在新调用前冻结（非盲）' if valid else '原预设失效，不作量化评分')+'</p>')
    for r in results:
        item=items[r['name']];raw=(root/'inputs'/(r['name']+'.json')).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=item['sha256']:raise ValueError('Input changed')
        s=decode(json.loads(raw));g=Ledger(s.session_id,0);ss={m.event_id:m for m in s.sources};batches={}
        for e in s.evidence:
            seq=max(ss[m].seq for m in e.source_event_ids);batches.setdefault(seq,[]).append(e.evidence_id)
        if r['status']=='complete' and len(r['steps'])!=len(batches):raise ValueError('Missing completed steps')
        for step,(seq,ids) in zip(r['steps'],sorted(batches.items())):
            disk=json.loads((root/'runs'/r['name']/(str(step['step'])+'.json')).read_text())
            if disk!=step:raise ValueError('Aggregate and raw step differ')
            steps+=1;calls+=len(step['calls'])
            wire=[asdict(m) for m in messages(g,s,tuple(ids))]
            key=digest(dict(ledger=asdict(g),snapshot=encode(s),ids=ids,messages=wire,binding=mf['binding'],model=mf['model']))
            if key!=step['input_sha256'] or any(c['messages']!=wire for c in step['calls']):raise ValueError('Actual request differs')
            if step['status']=='complete':
                next_g=parse(g,s,tuple(ids),step['calls'][-1]['response'])
                if next_g!=load_ledger(step['ledger']):raise ValueError('Stored ledger differs')
                g=next_g
            else:failures+=1
        if reviews[r['name']]['result_sha256']!=digest(r):raise ValueError('Review differs')
        out.append('<section><h2>'+esc(r['name'])+'</h2><p>'+esc(reviews[r['name']]['summary'])+'</p>')
        for v in r['views']:
            note=reviews[r['name']]['views'][v['name']]
            out.append('<h3>读取视图：'+esc(v['name'])+'</h3><p>'+esc(note)+'</p><pre>'+esc('\n'.join(x['version_id']+'：'+x['text'] for x in v['active']))+'</pre><details><summary>投影与检索原始结果</summary><pre>'+esc(json.dumps(v,ensure_ascii=False,indent=2))+'</pre></details>')
        out.append('<details><summary>Evidence全文与时序出处</summary><pre>'+esc(json.dumps(encode(s),ensure_ascii=False,indent=2))+'</pre></details><details><summary>逐批请求、原始响应和账本</summary><pre>'+esc(json.dumps(r['steps'],ensure_ascii=False,indent=2))+'</pre></details></section>')
    summary=dict(streams=len(results),batches=steps,actual_calls=calls,failed_batches=failures,model=mf['model'],
                 semantic_retries=0,bcs_reference_valid=valid,scope='Synthetic stress + non-blind BCS qualitative inspection; no overall quality score')
    dump(root/'summary.json',summary)
    out.insert(5,'<pre>'+esc(json.dumps(summary,ensure_ascii=False,indent=2))+'</pre>')
    (root/'index.html').write_text(''.join(out)+'</html>')
    files=sorted(p for p in root.rglob('*') if p.is_file() and p.name!='CHECKSUMS.sha256')
    (root/'CHECKSUMS.sha256').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+str(p.relative_to(root))+'\n' for p in files))
    print(json.dumps(summary,ensure_ascii=False))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    report(p.parse_args().output)
