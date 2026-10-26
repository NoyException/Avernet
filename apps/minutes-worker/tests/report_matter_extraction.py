"""Offline paired report. Mechanical metrics are not semantic accuracy."""
import argparse
import hashlib
import html
import json
from pathlib import Path
from analyze_reference_pipeline import markdown


def aggregate(rows):
    result=[]
    for group in ('bcs','validation','online-wc'):
        for arm in ('baseline','candidate'):
            selected=[r for r in rows if r['arm']==arm and r['name'].startswith(group+'-')]
            if not selected:
                continue
            good=[r['metrics'] for r in selected if r['metrics']['status']=='complete']
            result.append(dict(group=group,arm=arm,streams=len(selected),complete=len(good),
                **{k:sum(r['metrics'][k] for r in selected) for k in (
                    'calls','extraction_calls','writer_calls','evidence','final_characters',
                    'evidence_content_characters','parser_discarded_candidates','invalid_extraction_attempts',
                    'response_errors','input_message_bytes')},
                complete_only={k:sum(m[k] for m in good) for k in (
                    'calls','evidence','final_characters','input_message_bytes')},
                micro_NE_char=sum(r['erasure_characters'] for r in good)/sum(r['final_characters'] for r in good)
                    if good and sum(r['final_characters'] for r in good) else None))
    return result


def render(folder):
    folder=Path(folder)
    runs=folder/'runs'
    rows=json.loads((runs/'metrics.json').read_text())
    summary=aggregate(rows)
    (folder/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    content=['<!doctype html><html lang="zh-CN"><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        '<title>独立事项 Evidence · 2026-10-26</title>',
        '<style>body{font:16px/1.7 system-ui;color:#263345;background:#f5f7fa;margin:auto;max-width:1600px;padding:25px}',
        'section,article{background:white;border:1px solid #dce2ea;border-radius:10px;padding:22px;margin:16px 0}',
        '.pair{display:grid;grid-template-columns:1fr 1fr;gap:18px}.pair article{min-width:0}',
        'h1,h2,h3,h4{line-height:1.4}summary{cursor:pointer;font-weight:600}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6f8;padding:14px;font-size:13px}',
        'table{border-collapse:collapse;width:100%;margin:12px 0}td,th{border:1px solid #cbd5e1;padding:8px;text-align:left}',
        '.ev{border-bottom:1px solid #ddd;padding:12px 0}.muted,small{color:#64748b}.bullet{margin-left:12px}a{color:#2563eb}',
        '@media(max-width:900px){.pair{grid-template-columns:1fr}}</style>',
        '<h1>独立事项 Evidence 提取对照</h1>',
        '<p>只改提取提示词；四类性质、引用与可见性规则、Focus5、纪要全尾复写与N12固定均不变。',
        '真实模型离线回放；不是上线E2E。每例每组1次，样本曾用于迭代，不能宣称未见集泛化。</p>',
        '<p>BCS-03两组均未完成，页面展示的是部分结果，不是完整纪要。主要语义评分只覆盖其余9例，执行完成率仍按10例计算。</p>',
        '<p>原方案基线快照 <code>96510d177</code>；实验分支 <code>experiment/evidence-independent-matters-20261026</code>。',
        '在线服务与默认未变。页面含原始会话，只用于获准本地查看。</p>',
        '<p><a href="实验口径.md">实验口径</a> · <a href="runs/baseline-prompt.txt">基线提示词</a> · ',
        '<a href="runs/candidate-prompt.txt">候选提示词</a> · <a href="runs/run-manifest.json">运行清单</a></p>']
    if (folder/'结论.md').exists():
        content.append('<section>'+markdown((folder/'结论.md').read_text())+'</section>')
    content.append('<details><summary>机械指标（不是信息正确率）</summary><pre>'+html.escape(json.dumps(summary,ensure_ascii=False,indent=2))+'</pre><p>NE_char = 每次writer修订擦除的旧后缀字符总数 / 最终全文字符数；按模型提交记录，不是浏览器轮询帧。失败流不参与完整NE汇总。</p></details>')
    review=folder/'manual-review.json'
    if review.exists():
        content.append('<details><summary>人工逐要点评分与问题追踪</summary><pre>'+html.escape(review.read_text())+'</pre></details>')
    names=sorted({r['name'] for r in rows})
    content.append('<nav>'+' · '.join('<a href="#'+n+'">'+n+'</a>' for n in names)+'</nav>')
    for name in names:
        pair={r['arm']:json.loads((runs/r['arm']/(name+'.json')).read_text())
              for r in rows if r['name']==name}
        first=next(iter(pair.values()))
        content.append('<section id="'+name+'"><h2>'+name+'</h2><p class="muted">'+html.escape(first['origin'])+'</p>')
        content.append('<details><summary>原始消息（完整，按source_seq）</summary>')
        for e in first['sources']:
            content.append('<h3>'+html.escape(f"seq {e['seq']} · {e['speaker']}")+'</h3><pre>'+html.escape(e['text'])+'</pre>')
        content.append('</details><div class="pair">')
        for arm in ('baseline','candidate'):
            if arm not in pair:
                continue
            run=pair[arm];m=run['metrics']
            content.append('<article><h3>'+('基线：speaker act + target' if arm=='baseline' else '候选：独立事项')+'</h3>')
            content.append('<p class="muted">'+html.escape(f"{m['status']} · Evidence {m['evidence']} · 调用 {m['calls']} · NE_char {m['NE_char']:.3f}" if m['NE_char'] is not None else str(m))+'</p>')
            content.append('<h3>人类可读纪要</h3>'+markdown(run['final']['fixed_markdown']+run['final']['editable_markdown']))
            content.append('<details><summary>Evidence：正文、类型与引用</summary>')
            ids={e['event_id']:e['seq'] for e in run['sources']}
            for index,e in enumerate(run['evidence'],1):
                content.append('<div class="ev"><small>'+html.escape(f"#{index} · source_seq={e['source_seq']} · {e['statement_type']} · 引用 {[ids[i] for i in e['source_event_ids']]}")+'</small><p>'+html.escape(e['statement'])+'</p>'+('<p>'+html.escape(e['detail'])+'</p>' if e['detail'] else '')+'</div>')
            content.append('</details><p><a href="runs/'+arm+'/'+name+'.md">Markdown原稿</a> · <a href="runs/'+arm+'/'+name+'.json">完整请求/响应/检查点</a></p></article>')
        content.append('</div></section>')
    (folder/'index.html').write_text(''.join(content)+'</html>')
    checks={str(p.relative_to(folder)):hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob('*') if p.is_file() and p.name not in {'CHECKSUMS.json','real-model.log'}}
    (folder/'CHECKSUMS.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('folder');render(p.parse_args().folder)
