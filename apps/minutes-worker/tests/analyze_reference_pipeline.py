"""Offline paired report; mechanical metrics never stand for semantic accuracy."""
import argparse
from collections import defaultdict
import html
import json
from pathlib import Path
import re
from minutes_worker.runtime import parse_evidence, WRITER_SYSTEM


def snapshots(run):
    frames=[]
    for call in run['calls']:
        text=call.get('response','')
        if (call['messages'][0]['content']==WRITER_SYSTEM and text.startswith('BODY:\n')
                and '\r' not in text and text[6:].strip()):
            payload=json.loads(call['messages'][1]['content'])
            frames.append(''.join(payload['FIXED_SECTIONS'])+text[6:].strip('\n'))
    if run['final']['status']=='complete':
        final=run['final']['fixed_markdown']+run['final']['editable_markdown']
        if frames and frames[-1]!=final:raise ValueError('Audit does not reconstruct committed final writer output')
        frames.append(final)  # END flush; normally unchanged, counts if not.
    return frames


def measure(run):
    frames=snapshots(run);old='';erased=0
    for new in frames:
        n=next((i for i,(a,b) in enumerate(zip(old,new)) if a!=b),min(len(old),len(new)))
        erased+=len(old)-n;old=new
    sources={s['event_id']:s for s in run['sources']}
    crossed=unsafe=discarded=invalid=history_citations=0
    for call in run['calls']:
        user=call['messages'][1]['content']
        marker='=== NEW:' if '=== NEW:' in user else '=== New events to analyze'
        if marker not in user:continue
        past,new=user.split(marker,1)
        refs=[sources[i] for i in re.findall(r'event_id=([^|\]]+)',past)]
        focus=[sources[i] for i in re.findall(r'event_id=([^|\]]+)',new)]
        for f in focus:
            for ref in refs:
                crossed+=ref['lane']!=f['lane']
                target=set(f.get('reference_readers',[]))
                safe=target<=set(ref.get('reference_readers',[])) if target else f['lane']==ref['lane']
                unsafe+=not safe
        text=call.get('response','').strip()
        if text.startswith('```') and text.endswith('```'):text=text.split('\n',1)[1].rsplit('```',1)[0]
        try:
            obj=json.loads(text);accepted=parse_evidence(text,focus,refs)
            discarded+=len(obj['evidences'])-len(accepted)
            history_citations+=sum(bool(set(e['source_event_ids']) & {r['event_id'] for r in refs}) for e in accepted)
        except (ValueError,KeyError,TypeError):invalid+=1
    return dict(**run['metrics'],evidence=len(run['evidence']),writer_revisions=max(0,len(frames)-1),
        status=run['final']['status'],brief_status=run.get('brief',{}).get('status','not_run'),
        erasure_characters=erased,final_characters=len(old),
        NE_char=erased/len(old) if old and run['final']['status']=='complete' else None,
        cross_lane_reference_edges=crossed,unsafe_reference_edges=unsafe,
        parser_discarded_candidates=discarded,invalid_extraction_attempts=invalid,
        evidence_with_history_citations=history_citations)


def markdown(text):
    def inline(s):return re.sub(r'\*\*(.+?)\*\*',r'<strong>\1</strong>',html.escape(s))
    result=[];table=False;code=False
    for line in text.splitlines():
        if line.startswith('```'):
            result.append('</pre>' if code else '<pre>');code=not code;continue
        if code:result.append(html.escape(line)+'\n');continue
        if line.strip().startswith('|'):
            if not table:result.append('<table>');table=True
            cells=line.strip().strip('|').split('|')
            if all(re.fullmatch(r'\s*:?-+:?\s*',c) for c in cells):continue
            result.append('<tr>'+''.join('<td>'+inline(c.strip())+'</td>' for c in cells)+'</tr>');continue
        if table:result.append('</table>');table=False
        if not line.strip():continue
        m=re.match(r'^(#{1,6}) (.*)',line)
        if m:result.append(f'<h{len(m[1])+1}>'+inline(m[2])+f'</h{len(m[1])+1}>')
        elif line.startswith(('- ','* ')):result.append('<div class="bullet">• '+inline(line[2:])+'</div>')
        else:result.append('<p>'+inline(line)+'</p>')
    if table:result.append('</table>')
    if code:result.append('</pre>')
    return ''.join(result)


def analyze(folder):
    groups=defaultdict(list);metrics=[]
    for sub in ('synthetic','real'):
        p=folder/sub/'report.json'
        if not p.exists():continue
        report=json.loads(p.read_text())
        for run in report['results']:
            m=measure(run);row=dict(group=sub,name=run['name'],actor=run['actor'],policy=run['policy'],repeat=run['repeat'],**m)
            metrics.append(row);groups[(sub,run['name'],run['repeat'])].append((run,m))
    (folder/'metrics.json').write_text(json.dumps(metrics,ensure_ascii=False,indent=2)+'\n')
    summaries=[]
    for group in ('synthetic','real'):
        for policy in dict.fromkeys(m['policy'] for m in metrics):
            rows=[m for m in metrics if m['group']==group and m['policy']==policy]
            if not rows:continue
            valid=[m for m in rows if m['NE_char'] is not None]
            summaries.append(dict(group=group,policy=policy,streams=len(rows),complete=sum(m['status']=='complete' for m in rows),
                brief_ready=sum(m['brief_status']=='ready' for m in rows),
                **{k:sum(m[k] for m in rows) for k in ('calls','input_message_bytes','cross_lane_reference_edges','unsafe_reference_edges','parser_discarded_candidates','evidence_with_history_citations')},
                micro_NE_char=sum(m['erasure_characters'] for m in valid)/sum(m['final_characters'] for m in valid) if valid else None))
    (folder/'summary.json').write_text(json.dumps(summaries,ensure_ascii=False,indent=2)+'\n')
    content=['<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>可信 Reference 接入对照 · 2026-10-22</title>',
      '<style>body{font:16px/1.65 system-ui;max-width:1500px;margin:auto;padding:30px;color:#263345;background:#f6f8fb}section,article{background:white;padding:24px;border:1px solid #dce2ea;border-radius:12px;margin:16px 0}h1,h2,h3,h4{line-height:1.35}h3{border-bottom:1px solid #ddd;padding-bottom:8px}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f4f6f8;padding:14px;font-size:13px}.pair{display:grid;grid-template-columns:1fr 1fr;gap:16px}.pair article{min-width:0}summary{cursor:pointer;font-weight:600}table{border-collapse:collapse;width:100%;margin:12px 0}td,th{border:1px solid #ccd4df;padding:7px;text-align:left}small,.muted{color:#607087}.bullet{margin:5px 0 5px 12px}.ev{padding:12px 0;border-bottom:1px solid #e6ebf1}a{color:#2563eb}p{margin:9px 0}@media(max-width:900px){.pair{grid-template-columns:1fr}}</style>',
      '<h1>可信 Reference 接入与真实 Bot 对照</h1><p>新旧提示词在测试期间保持冻结，无语义修复调用。真实 Bot 对话经新版 BCS 核心权限投影后配对回放；这不等于新版服务已部署。合成权限场景与真实 Bot 结果分开呈现。</p>',
      '<p>NE_char 使用每次成功提交 writer 修订的完整 Markdown，按字符计算被擦除后缀总长 / 最终长度；不是语义质量分数，也不等于浏览器实际轮询时看到的全部帧。</p>']
    review=folder/'结论.md'
    if review.exists():content.append('<section>'+markdown(review.read_text())+'</section>')
    content.append('<details><summary>汇总指标（机械检查，不代表语义正确率）</summary><pre>'+html.escape(json.dumps(summaries,ensure_ascii=False,indent=2))+'</pre></details>')
    if (folder/'online-validation.json').exists():
        content.append('<section><h2>真实在线展示与消息截止点调试</h2><p>使用新部署的本地服务实际运行，不与离线配对请求数混算。截图可点击放大。</p><div class="pair">')
        for filename,label in [('online-minutes-final.png','在线人类纪要'),('online-preview-ready.png','给Bot的历史摘要调试')]:
            content.append('<figure><a href="online-demo/'+filename+'"><img style="width:100%" src="online-demo/'+filename+'" alt="'+label+'"></a><figcaption>'+label+'</figcaption></figure>')
        content.append('</div><p><a href="online-validation.json">在线验证元数据</a> · <a href="online-demo/realtime-samples.json">实际轮询帧</a> · <a href="验证.md">测试与验收边界</a></p></section>')

    for (sub,name,repeat),pair in sorted(groups.items()):
        pair.sort(key=lambda x:x[0]['policy']!='same-lane-v1')
        content.append('<section><h2>'+html.escape(f'{sub} · {name} · 第{repeat}轮 · '+pair[0][0]['actor'])+'</h2>')
        content.append('<details><summary>该视图获准原始信息</summary>')
        for e in pair[0][0]['sources']:
            content.append('<h4>'+html.escape(f"seq={e['seq']} · {e['speaker']}")+'</h4><pre>'+html.escape(e['text'])+'</pre>')
        content.append('</details><div class="pair">')
        for run,m in pair:
            title={'same-lane-v1':'旧默认 · 同 lane / 原提示词',
                   'balanced-source-v2':'改前主候选 v2 · 按 lane 合并 Focus',
                   'balanced-contiguous-v3':'改后主候选 v3 · 连续 Focus 小段'}.get(run['policy'],run['policy'])
            content.append('<article><h3>'+title+'</h3><p class="muted">'+html.escape(f"{m['status']} · Evidence {m['evidence']} · 调用 {m['calls']} · NE_char {m['NE_char']:.3f}" if m['NE_char'] is not None else str(m))+'</p>')
            content.append('<h3>人类可读纪要</h3>'+markdown(run['final']['fixed_markdown']+run['final']['editable_markdown']))
            content.append('<details><summary>Bot 事项摘要（同一获准 Evidence；非自动注入）</summary>'+markdown(run.get('brief',{}).get('markdown','未生成'))+'</details>')
            content.append('<details><summary>Evidence 与引用</summary>')
            ids={e['event_id']:e['seq'] for e in run['sources']}
            for e in run['evidence']:
                refs=[ids[i] for i in e['source_event_ids']]
                content.append('<div class="ev"><small>'+html.escape(f"source_seq={e['source_seq']} · 引用 seq {refs} · {e['statement_type']}")+'</small><p>'+html.escape(e['statement'])+'</p>'+('<p>'+html.escape(e['detail'])+'</p>' if e['detail'] else '')+'</div>')
            filename=f"{sub}/{name}-{run['policy']}-r{repeat}.json"
            content.append('</details><details><summary>指标详情</summary><pre>'+html.escape(json.dumps(m,ensure_ascii=False,indent=2))+'</pre></details><p><a href="'+filename+'">完整请求／响应／检查点 JSON</a></p></article>')
        content.append('</div></section>')
    (folder/'index.html').write_text(''.join(content)+'</html>')
    print(json.dumps(summaries,ensure_ascii=False,indent=2))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('folder');analyze(Path(p.parse_args().folder))
