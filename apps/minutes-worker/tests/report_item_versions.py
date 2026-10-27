"""Audit and offline display of the matched constraint candidate comparison."""
import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
import html
import json
from pathlib import Path

from compare_item_versions_real import ARMS, engine, load, read_views, wire
from compare_retrieval_real import digest
from compare_reference_pipeline_real import dump
from minutes_worker.retrieval_io import encode, decode
from minutes_worker.constraints import Ledger
from minutes_worker.constraint_items import ItemLedger


def audit(root):
    raw=(root/'reference.json').read_bytes();ref=json.loads(raw);mf=json.loads((root/'manifest.json').read_text())
    sha=hashlib.sha256(raw).hexdigest()
    if sha!=(root/'reference.sha256').read_text() or sha!=mf['binding']['reference_sha256']:raise ValueError('Reference changed')
    for filename,expected in mf['binding']['implementation'].items():
        if hashlib.sha256((root/'frozen-code'/filename).read_bytes()).hexdigest()!=expected:raise ValueError('Captured code changed')
    refs={r['name']:r for r in ref['items']};results=json.loads((root/'results.json').read_text())
    expected={(a,n) for a in ARMS for n in refs}
    if {(r['arm'],r['name']) for r in results}!=expected or len(results)!=len(expected):raise ValueError('Missing or duplicate streams')
    snapshots={};first_call=float('inf')
    for r in results:
        arm=r['arm'];name=r['name'];path=root/'runs'/arm/name
        if json.loads((path/'index.json').read_text())!=r:raise ValueError('Aggregate differs from raw stream')
        source=(root/'inputs'/(name+'.json')).read_bytes()
        if hashlib.sha256(source).hexdigest()!=refs[name]['sha256']:raise ValueError('Input changed')
        s=decode(json.loads(source));snapshots[name]=s;_,protocol=engine(arm)
        ledger=Ledger(s.session_id,0) if arm=='graph' else ItemLedger(s.session_id,0)
        ss={m.event_id:m for m in s.sources};batches={}
        for e in s.evidence:batches.setdefault(max(ss[m].seq for m in e.source_event_ids),[]).append(e.evidence_id)
        if r['status']=='complete' and len(r['steps'])!=len(batches):raise ValueError('Missing completed batches')
        for n,(row,(seq,ids)) in enumerate(zip(r['steps'],sorted(batches.items())),1):
            if row['step']!=n or row['source_seq']!=seq or json.loads((path/(str(n)+'.json')).read_text())!=row:
                raise ValueError('Raw step differs')
            messages=[asdict(m) for m in protocol.messages(ledger,s,tuple(ids))]
            key=digest(dict(arm=arm,ledger=asdict(ledger),snapshot=encode(s),ids=ids,messages=messages,binding=mf['binding'],model=mf['model']))
            if row['input_sha256']!=key or not row['calls'] or any(c['messages']!=messages for c in row['calls']):
                raise ValueError('Actual request differs')
            first_call=min(first_call,min(c['started'] for c in row['calls']))
            if row['status']=='complete':
                value=protocol.parse(ledger,s,tuple(ids),row['calls'][-1]['response'])
                if value!=load(arm,row['ledger']):raise ValueError('Parsed ledger differs')
                ledger=value
            elif n!=len(r['steps']) or row['ledger'] is not None or len(row['calls'])!=3:
                raise ValueError('Failed stream not stopped')
        if r['status']=='complete':
            if read_views(arm,ledger,s,refs[name]['views'])!=r['views']:raise ValueError('Reader projection differs')
        elif r['views']:raise ValueError('Failed stream has ready views')
    if (root/'reference.json').stat().st_mtime>=first_call:raise ValueError('Reference not frozen before calls')
    return ref,mf,results,snapshots


def report(root):
    ref,mf,results,snapshots=audit(root);reviews=json.loads((root/'manual-review.json').read_text())
    rs={(r['arm'],r['name']):r for r in results};summary={}
    for arm in ARMS:
        records=[r for r in results if r['arm']==arm];grades={}
        for dataset in ('synthetic','bcs'):
            count=Counter()
            for r in records:
                key=arm+'/'+r['name'];review=reviews[key]
                if review['result_sha256']!=digest(r):raise ValueError('Manual review differs')
                expected={v['name'] for v in next(x for x in ref['items'] if x['name']==r['name'])['views']}
                if set(review['views'])!=expected:raise ValueError('Manual view review missing')
                if r['dataset']==dataset:
                    for v in review['views'].values():
                        if v['grade'] not in {'pass','partial','fail','unavailable'}:raise ValueError('Unknown grade')
                        count[v['grade']]+=1
            grades[dataset]=dict(count)
        summary[arm]=dict(streams=len(records),completed=sum(r['status']=='complete' for r in records),
                          batches=sum(len(r['steps']) for r in records),actual_calls=sum(len(s['calls']) for r in records for s in r['steps']),
                          manual_view_grades=grades)
    summary['model']=mf['model'];summary['method']='非盲选场景；合成与BCS单列，不合成总准确率；结构与提示词同时变动'
    dump(root/'summary.json',summary);esc=html.escape
    out=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>约束条目时序版本 · 同输入对照</title>',
         '<style>body{font:16px/1.75 system-ui;max-width:1450px;margin:auto;padding:24px;color:#243044}.grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}section,article{border:1px solid #ccd5df;border-radius:8px;padding:18px;margin:14px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6f8;padding:12px}.fail{border-left:5px solid #bd4141}.partial{border-left:5px solid #b38220}.pass{border-left:5px solid #298664}@media(max-width:850px){.grid{display:block}}</style>',
         '<h1>旧修订图 vs 条目时序版本</h1><p>两臂相同冻结Evidence、来源次序、读取权限、截止点与正文预算，每批一次独立真实模型调用。旧候选也重新生成，不复用旧结果。结构与提示词整体对照，非单因素消融；无在线默认变动。</p>',
         '<section><h2>候选结构</h2><p>新Evidence → 一次编写完整条目版本 → 版本依据及分项授权 → 每条目取最新可见状态 → 整条预算检索</p><p>不再维护替代边或列举祖先。空claims明确解除；多个claims应当表示未解决分歧。模型若把兼容要求混入多个claims，会触发错误分歧提示，报告不掩盖。</p></section>',
         '<p><a href="reference.json">调用前冻结参考</a> · <a href="manifest.json">实际模型与版本</a> · <a href="summary.json">指标</a> · <a href="manual-review.json">逐视图人工核对</a></p>',
         '<pre>'+esc(json.dumps(summary,ensure_ascii=False,indent=2))+'</pre>']
    if (root/'结论.txt').exists():out.append('<details open><summary>取舍与局限</summary><pre>'+esc((root/'结论.txt').read_text())+'</pre></details>')
    for rec in ref['items']:
        name=rec['name'];out.append('<section><h2>'+esc(name)+' · '+esc(rec['dataset'])+'</h2><div class="grid">')
        for arm in ARMS:
            r=rs[arm,name];review=reviews[arm+'/'+name]
            out.append('<article><h3>'+esc(arm)+'</h3><p>'+esc(r['status'])+' · '+esc(review['note'])+'</p>')
            views={v['name']:v for v in r['views']}
            for wanted in rec['views']:
                v=views.get(wanted['name']);grade=review['views'][wanted['name']]
                out.append('<section class="'+esc(grade['grade'])+'"><h4>'+esc(wanted['name'])+' · '+esc(grade['grade'])+'</h4><p>参考：'+esc('；'.join(wanted['expected']))+'</p><p>核对：'+esc(grade['note'])+'</p>')
                if v:
                    out.append('<pre>'+esc(v['retrieval']['rendered_context'])+'</pre><details><summary>完整当前状态与授权依据</summary><pre>'+esc(json.dumps(v['current'],ensure_ascii=False,indent=2))+'</pre></details>')
                else:out.append('<p>前置模型/协议失败，本视图不可用；不展示部分账本为最终状态。</p>')
                out.append('</section>')
            out.append('<details><summary>逐批原始请求、响应、全部重试与状态</summary><pre>'+esc(json.dumps(r['steps'],ensure_ascii=False,indent=2))+'</pre></details></article>')
        out.append('</div><details><summary>两臂共同的Evidence与原始出处</summary><pre>'+esc(json.dumps(encode(snapshots[name]),ensure_ascii=False,indent=2))+'</pre></details></section>')
    (root/'index.html').write_text(''.join(out)+'</html>')
    files=sorted(p for p in root.rglob('*') if p.is_file() and p.name!='CHECKSUMS.sha256')
    (root/'CHECKSUMS.sha256').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+str(p.relative_to(root))+'\n' for p in files))
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path)
    report(p.parse_args().output)
