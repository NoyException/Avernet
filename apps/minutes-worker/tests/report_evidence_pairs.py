"""Offline selected-pair report, with explicit class and scope review; no LLM judge."""
from dataclasses import asdict
import hashlib
import html
import json
from pathlib import Path
import argparse
from collections import Counter

from compare_evidence_pairs_real import prepare
from compare_reference_pipeline_real import dump
from compare_retrieval_real import digest
from minutes_worker.evidence_relations import messages, payload, parse

KINDS=('duplicates','supersedes','conflicts_with','none')


def metrics(pairs, results):
    completed=[p for p in pairs if results[p['id']]['status']=='complete']
    matrix=Counter((p['expected'],results[p['id']]['result']['relation_type']) for p in completed)
    per_class={}
    for k in KINDS:
        true=sum(n for (a,b),n in matrix.items() if a==k)
        predicted=sum(n for (a,b),n in matrix.items() if b==k)
        tp=matrix[k,k]
        per_class[k]=dict(support=true,predicted=predicted,tp=tp,
                          precision=tp/predicted if predicted else None,recall=tp/true if true else None)
    return dict(selected=len(pairs),completed=len(completed),failed=len(pairs)-len(completed),
                correct=sum(matrix[k,k] for k in KINDS),
                accuracy=sum(matrix[k,k] for k in KINDS)/len(completed) if completed else None,
                confusion={a:{b:matrix[a,b] for b in KINDS} for a in KINDS},per_class=per_class)


def report(output):
    manifest=json.loads((output/'manifest.json').read_text())
    ref,snapshots,binding=prepare(output,manifest['model'])
    results={r['id']:r for r in json.loads((output/'results.json').read_text())}
    reviews=json.loads((output/'manual-review.json').read_text())
    if set(results)!={p['id'] for p in ref['pairs']} or set(reviews['pairs'])!=set(results):
        raise ValueError('Missing/extra results or manual reviews')
    for p in ref['pairs']:
        r=results[p['id']];s=snapshots[p['snapshot']];prompt=messages(s,*p['evidence_ids'])
        actual=[asdict(m) for m in prompt]
        fingerprint=digest(dict(messages=actual,binding=binding,model=manifest['model']))
        disk=json.loads((output/'runs'/(p['id']+'.json')).read_text())
        if r!=disk or fingerprint!=r['input_sha256'] or not r['calls']:
            raise ValueError('Result/input binding differs')
        if any(c['messages']!=actual for c in r['calls']):raise ValueError('Actual calls differ')
        review=reviews['pairs'][p['id']]
        if review['result_sha256']!=digest(r):raise ValueError('Manual review bound to another result')
        if r['status']=='complete':
            parsed=asdict(parse(s,*p['evidence_ids'],r['calls'][-1]['response']))
            if parsed!=r['result']:raise ValueError('Parsed response differs')
            match=r['result']['relation_type']==p['expected']
            if review['class_correct']!=match:raise ValueError('Review disagrees with frozen class')
    summary={grain:metrics([p for p in ref['pairs'] if p['grain']==grain],results) for grain in ('atomic','matter','control')}
    summary['calls']=sum(len(r['calls']) for r in results.values())
    summary['model']=manifest['model'];summary['reference_sha256']=binding['reference_sha256']
    summary['scope_review']={g:Counter(reviews['pairs'][p['id']]['scope_verdict'] for p in ref['pairs'] if p['grain']==g)
                             for g in ('atomic','matter','control')}
    dump(output/'summary.json',summary)
    esc=html.escape
    out=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Evidence直接关系 · 三类实验</title>',
         '<style>body{font:16px/1.7 system-ui;max-width:1250px;margin:auto;padding:24px;color:#243044}section,article{border:1px solid #ccd5df;border-radius:8px;padding:18px;margin:16px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6f8;padding:12px}table{border-collapse:collapse}td,th{border:1px solid #ccd5df;padding:8px}.grid{display:grid;grid-template-columns:1fr 1fr;gap:12px}.bad{border-left:5px solid #c34545}.ok{border-left:5px solid #298664}@media(max-width:800px){.grid{display:block}}</style>',
         '<h1>Evidence直接关系：三类分类实验</h1><p>'+esc(ref['method'])+'</p>',
         '<section><h2>本轮结构</h2><p>冻结Evidence两粒度 → 权限/处理水位检查 → 固定候选对＋按时序排列的出处 → 一次Flash分类 → 保存结果供核对</p>',
         '<p>不构建Fact、不删除Evidence、不改变在线默认、不重跑Bot。模型输出三类关系或none；none不存为边。修订B→A，仅作用于scope。每对独立调用是诊断实验，不是计划对全库两两调用。</p></section>',
         '<p><a href="reference.json">调用前冻结参考</a> · <a href="summary.json">逐类指标</a> · <a href="manual-review.json">人工核对</a> · <a href="manifest.json">版本绑定</a> · <a href="system.txt">提示词</a></p>',
         '<h2>分类结果（分母仅为选中的候选对）</h2><table><tr><th>粒度</th><th>正确/完成</th><th>重复precision / recall</th><th>修订precision / recall</th><th>冲突</th></tr>']
    def pct(v):return 'N/A' if v is None else f'{v:.1%}'
    for g in ('atomic','matter','control'):
        m=summary[g];dup=m['per_class']['duplicates'];rev=m['per_class']['supersedes'];con=m['per_class']['conflicts_with']
        out.append(f'<tr><td>{g}</td><td>{m["correct"]}/{m["completed"]}</td><td>{pct(dup["precision"])} / {pct(dup["recall"])}</td><td>{pct(rev["precision"])} / {pct(rev["recall"])}</td><td>{con["tp"]}/{con["support"]}参考正例；precision {pct(con["precision"])}</td></tr>')
    out.append('</table><p>真实冲突正例为0，不能据合成例声称真实冲突质量可靠。原子3条修订锚点实际来自同一次字段更正。49次成功无重试不等于语义全对；错误答案未触发语义重试。</p>')
    if (output/'结论.txt').exists():out.append('<details open><summary>判断与后续取舍</summary><pre>'+esc((output/'结论.txt').read_text())+'</pre></details>')
    for p in ref['pairs']:
        r=results[p['id']];review=reviews['pairs'][p['id']];data=payload(snapshots[p['snapshot']],*p['evidence_ids'])
        out.append('<section class="'+('ok' if review['class_correct'] else 'bad')+'"><h2>'+esc(p['id'])+'</h2><p>参考 '+esc(p['expected'])+' → 实测 '+esc(r['result']['relation_type'] if r['result'] else r['status'])+'</p><p>'+esc(p['note'])+'</p><div class="grid">')
        for label,record in data['pair'].items():
            out.append('<article><h3>'+label+' · source_seq '+str(record['source_seq'])+'</h3><p>'+esc(record['statement_type'])+'</p><pre>'+esc(record['statement']+'\n'+record['detail'])+'</pre></article>')
        out.append('</div><p>模型scope：'+esc(r['result']['scope'] if r['result'] else '')+'</p><p>人工核对：'+esc(review['note'])+'</p><details><summary>按时序的完整出处（含上下文依赖）</summary><pre>'+esc(json.dumps(data['timeline'],ensure_ascii=False,indent=2))+'</pre></details><details><summary>请求、原始响应与重试记录</summary><pre>'+esc(json.dumps(r,ensure_ascii=False,indent=2))+'</pre></details></section>')
    (output/'index.html').write_text(''.join(out)+'</html>')
    files=sorted(p for p in output.rglob('*') if p.is_file() and p.name!='CHECKSUMS.sha256')
    (output/'CHECKSUMS.sha256').write_text(''.join(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+str(p.relative_to(output))+'\n' for p in files))
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',required=True,type=Path)
    report(p.parse_args().output)
