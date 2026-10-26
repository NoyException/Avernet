"""Audit/render the layout-only follow-up separately from the foundation run."""
import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
from compare_fact_relation_layout_real import inline_messages
from compare_retrieval_real import digest
from minutes_worker.fact_relations import decode_candidate, encode_candidate, parse_relations
from report_fact_relations import audit, fold, pre


def main(parent,folder):
    _,_,parents=audit(parent)
    manifest=json.loads((folder/'manifest.json').read_text())
    if hashlib.sha256((parent/'results.json').read_bytes()).hexdigest()!=manifest['parent_results_sha256']:
        raise ValueError('Parent changed')
    for name,sha in manifest['implementation'].items():
        f=Path(__file__).with_name(name)
        if not f.exists():f=Path(__file__).parents[1]/'minutes_worker'/name
        if hashlib.sha256(f.read_bytes()).hexdigest()!=sha:raise ValueError('Implementation changed')
    original={r['name']:r for r in parents};runs=json.loads((folder/'results.json').read_text())
    expected={(name,arm)for name in original for arm in ('relation_single','relation_merged')}
    if len(runs)!=len(expected) or {(r['name'],r['arm'])for r in runs}!=expected:
        raise ValueError('Missing/duplicate layout run')
    reviews=json.loads((folder/'manual-review.json').read_text())
    if reviews['results_sha256']!=hashlib.sha256((folder/'results.json').read_bytes()).hexdigest():
        raise ValueError('Manual review belongs to other result')
    if set(reviews['edges'])!={r['name']+'-'+r['arm']for r in runs}:raise ValueError('Missing explicit review')
    summary={'real':Counter(),'synthetic':Counter()};parts=['''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>关系输入布局对照</title><style>body{font:16px/1.7 system-ui;max-width:1400px;margin:30px auto;padding:18px;color:#243448}section,article{border:1px solid #dbe3ed;border-radius:10px;padding:18px;margin:16px 0}.grid{display:grid;grid-template-columns:1fr 1fr;gap:15px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f5f7fa;padding:12px;font:14px/1.7 monospace}summary{cursor:pointer;font-weight:600}@media(max-width:850px){.grid{display:block}}</style><h1>仅改变关系输入布局的对照</h1><p>Fact成员、关系提示词、原文与Evidence相同。左侧为成员表与时序正文分离；右侧为Fact ID直接放在所属Evidence旁。两边均为真实调用。不是新一轮提取或归并，不改变主实验结果。</p>''']
    for r in runs:
        key=r['name']+'-'+r['arm'];base=original[r['name']][r['arm']]
        snapshot,_=decode_candidate(base['result']);ms=inline_messages(snapshot)
        bound=dict(snapshot=encode_candidate(snapshot,()),messages=[asdict(m)for m in ms],model=manifest['model'],implementation=manifest['implementation'])
        if digest(bound)!=r['input_sha256'] or any(c['messages']!=bound['messages']for c in r['calls']):
            raise ValueError('Actual inline request differs')
        record=json.loads((folder/'runs'/(key+'.json')).read_text())
        if record!=r or not 1<=len(r['calls'])<=3:raise ValueError('Run artifact differs')
        edges=[]
        if r['status']=='complete':
            edges=parse_relations(snapshot,r['calls'][-1]['response'])
            if digest(encode_candidate(snapshot,edges))!=digest(r['result']):raise ValueError('Captured response differs')
        elif r['status']!='failed_model_or_protocol' or r['result']is not None:raise ValueError('Hidden failure')
        cells=reviews['edges'][key]
        if len(cells)!=len(edges) or {c['index']for c in cells}!=set(range(len(edges))):raise ValueError('Missing edge review')
        if any(c['grade']not in {'pass','partial','wrong','uncertain'}or not c['note']for c in cells):raise ValueError('Invalid edge review')
        category='synthetic'if r['name'].startswith('synthetic-')else'real'
        summary[category].update(dict(calls=len(r['calls']),complete=int(r['status']=='complete'),edges=len(edges)))
        summary[category].update(c['grade']for c in cells)
        parts.append('<section><h2>'+key+'</h2><div class="grid"><article><h3>原布局</h3>'+pre(base['result']['scoped_relations'])+'</article><article><h3>行内Fact ID</h3>'+pre(r['result']['scoped_relations']if r['result']else r['status'])+'</article></div>'+fold('行内布局每条预测边的人工核对',pre(cells))+fold('两边完整实际请求与响应',pre(dict(original=base,inline=r)))+'</section>')
    if (folder/'结论.md').exists():parts.insert(1,fold('结论',pre((folder/'结论.md').read_text())))
    parts.insert(1,'<section><h2>机械与逐边人工指标</h2>'+pre(summary)+'</section>')
    (folder/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    (folder/'index.html').write_text(''.join(parts)+'</html>')
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('parent',type=Path);parser.add_argument('experiment',type=Path)
    args=parser.parse_args();main(args.parent,args.experiment)
