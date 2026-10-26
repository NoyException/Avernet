"""Audited P0-P2 report. Semantic grades must be explicit human review, never inferred."""
from collections import Counter
from dataclasses import asdict
from html import escape
import hashlib
from itertools import combinations
import json
from pathlib import Path
import argparse

from compare_retrieval_real import digest, synthetic
from minutes_worker.fact_relations import (visible_snapshot, messages, parse_merges, parse_relations,
    encode_candidate, decode_candidate)
from minutes_worker.retrieval_io import encode, decode


def read(path):
    return json.loads(path.read_text())


def pair_key(pair):
    return tuple(sorted(pair))


def predicted_pairs(stage):
    if stage['status'] != 'complete':
        return set()
    s, _ = decode_candidate(stage['result'])
    return {pair_key(p) for f in s.facts for p in combinations(f.evidence_ids, 2)}


def audit(folder):
    manifest = read(folder/'manifest.json'); reference = read(folder/'reference.json')
    expected_hash = hashlib.sha256((folder/'reference.json').read_bytes()).hexdigest()
    if expected_hash != manifest['reference_sha256'] or expected_hash != (folder/'reference.sha256').read_text().strip():
        raise ValueError('Frozen reference differs')
    core = Path(__file__).parents[1]/'minutes_worker'
    for name, sha in manifest['implementation'].items():
        path = core/name if (core/name).exists() else Path(__file__).with_name(name)
        if hashlib.sha256(path.read_bytes()).hexdigest() != sha:
            raise ValueError('Implementation differs: '+name)
    inputs = {}
    for item in reference['items']:
        name = item['case']+'-'+item['grain']; path = folder/'frozen-inputs'/(name+'.json')
        if hashlib.sha256(path.read_bytes()).hexdigest() != item['snapshot_sha256']:
            raise ValueError('Original reference input differs')
        inputs[name] = decode(read(path))
    inputs.update({name:s for name,_,s in synthetic()})
    if {name:digest(encode(s)) for name,s in inputs.items()} != manifest['inputs']:
        raise ValueError('Manifest input differs')
    runs = read(folder/'results.json')
    if {r['name'] for r in runs} != set(inputs) or len(runs) != len(inputs):
        raise ValueError('Run count/keys differ')
    for run in runs:
        base = visible_snapshot(inputs[run['name']]); merged = None
        if digest(read(folder/'inputs'/(run['name']+'.json'))) != digest(encode(base)):
            raise ValueError('Projected input differs')
        for stage in ('merge','relation_single','relation_merged'):
            record = run[stage]
            if record != read(folder/'runs'/run['name']/(stage+'.json')):
                raise ValueError('Run index differs')
            if stage == 'relation_merged' and merged is None:
                if record['status'] != 'blocked_by_merge_failure' or record['calls']:
                    raise ValueError('Merge failure hidden')
                continue
            s = merged if stage == 'relation_merged' else base
            ms = messages(s,'merge' if stage == 'merge' else 'relation')
            bound = dict(snapshot=encode(s), stage=stage, messages=[asdict(m) for m in ms],
                         implementation=manifest['implementation'],model=manifest['model'])
            if digest(bound) != record['input_sha256'] or not 1<=len(record['calls'])<=3:
                raise ValueError('Request hash or retries differ')
            if any(c['messages'] != bound['messages'] for c in record['calls']):
                raise ValueError('Actual model messages differ')
            if record['status'] == 'complete':
                raw = record['calls'][-1]['response']
                if stage == 'merge':
                    merged = parse_merges(s,raw); expected = encode_candidate(merged,())
                    if merged.evidence != base.evidence:
                        raise ValueError('Evidence mutated')
                    if sorted(i for f in merged.facts for i in f.evidence_ids) != sorted(e.evidence_id for e in base.evidence):
                        raise ValueError('Lost/duplicate member')
                else:
                    expected = encode_candidate(s,parse_relations(s,raw))
                if digest(expected) != digest(record['result']):
                    raise ValueError('Captured output differs from accepted result')
                decode_candidate(record['result'])
            elif record['status'] != 'failed_model_or_protocol' or record['result'] is not None:
                raise ValueError('Failure not explicit')
    return manifest,reference,runs


def validate_reviews(runs, reviews):
    if len(reviews['streams']) != len(runs) or set(reviews['streams']) != {r['name'] for r in runs}:
        raise ValueError('Missing manual stream')
    for run in runs:
        review = reviews['streams'][run['name']]
        pairs = predicted_pairs(run['merge']); found = set()
        for p in review['merge_pairs']:
            key = pair_key(p['evidence_ids'])
            if key in found or key not in pairs or p['grade'] not in {'pass','wrong','uncertain'} or not p['note']:
                raise ValueError('Invalid merge review')
            found.add(key)
        if pairs != found:
            raise ValueError('Missing predicted merge review')
        for arm in ('relation_single','relation_merged'):
            n = len(run[arm]['result']['scoped_relations']) if run[arm]['status']=='complete' else 0
            cells = review[arm]
            if len(cells) != n or {c['index'] for c in cells} != set(range(n)):
                raise ValueError('Missing/duplicate relation review')
            if any(c['grade'] not in {'pass','partial','wrong','uncertain'} or not c['note'] for c in cells):
                raise ValueError('Invalid relation review')


def summarize(reference, runs, reviews):
    ref = {r['case']+'-'+r['grain']:r for r in reference['items']}
    groups = {}
    for label,selected in [('atomic',[r for r in runs if r['name'].endswith('-atomic')]),
                           ('matter',[r for r in runs if r['name'].endswith('-matter')]),
                           ('synthetic',[r for r in runs if r['name'].startswith('synthetic-')])]:
        d = dict(streams=len(selected),facts_before=0,facts_after=0,merge_pairs=Counter(),anchor_positive_hit=0,
                 anchor_positive_total=0,negative_pair_violations=0,negative_pair_total=0,
                 relations={a:Counter() for a in ('relation_single','relation_merged')},
                 relation_anchor_hit={a:0 for a in ('relation_single','relation_merged')},relation_anchor_total=0,
                 calls=0,statuses=Counter())
        for run in selected:
            review=reviews['streams'][run['name']]
            single=run['relation_single']; merged=run['merge']
            if single['status']=='complete':d['facts_before']+=len(single['result']['snapshot']['facts'])
            if merged['status']=='complete':d['facts_after']+=len(merged['result']['snapshot']['facts'])
            d['merge_pairs'].update(p['grade'] for p in review['merge_pairs'])
            good={pair_key(p['evidence_ids']) for p in review['merge_pairs'] if p['grade']=='pass'}
            pairs=predicted_pairs(merged)
            annotation=ref.get(run['name'],{'pairs':[],'relation_anchors':[]})
            for p in annotation['pairs']:
                if p['expected']=='equivalent':
                    d['anchor_positive_total']+=1;d['anchor_positive_hit']+=pair_key(p['evidence_ids']) in good
                else:
                    d['negative_pair_total']+=1;d['negative_pair_violations']+=pair_key(p['evidence_ids']) in pairs
            d['relation_anchor_total']+=len(annotation['relation_anchors'])
            for arm in ('relation_single','relation_merged'):
                d['relations'][arm].update(c['grade'] for c in review[arm])
                if run[arm]['status']!='complete':continue
                s,edges=decode_candidate(run[arm]['result']);facts={f.fact_id:set(f.evidence_ids)for f in s.facts}
                correct={c['index']for c in review[arm]if c['grade']=='pass'}
                for anchor in annotation['relation_anchors']:
                    hit=any(i in correct and edge.relation_type==anchor['kind']
                            and facts[edge.source_fact_id]&set(anchor['new_evidence_ids'])
                            and facts[edge.target_fact_id]&set(anchor['old_evidence_ids']) for i,edge in enumerate(edges))
                    d['relation_anchor_hit'][arm]+=bool(hit)
            for stage in ('merge','relation_single','relation_merged'):
                d['calls']+=len(run[stage]['calls']);d['statuses'][run[stage]['status']]+=1
        groups[label]=d
    return dict(groups=groups,scope='P0-P2 only; selected anchor recall, all predicted pair/edge precision manually reviewed; no Bot quality claim')


def pre(value):
    if not isinstance(value,str):value=json.dumps(value,ensure_ascii=False,indent=2)
    return '<pre>'+escape(value)+'</pre>'


def fold(title,body):
    return '<details><summary>'+escape(title)+'</summary>'+body+'</details>'


def render(folder,reference,runs,reviews,summary):
    parts=['''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Fact归并与Relation｜两粒度基础验证</title><style>body{font:16px/1.7 system-ui;background:#f5f7fa;color:#243448;max-width:1450px;margin:30px auto;padding:0 18px}section,header,article{background:white;padding:20px;border:1px solid #dbe3ed;border-radius:10px;margin:16px 0}.grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.7 monospace;background:#f6f8fb;padding:12px}summary{cursor:pointer;font-weight:600;padding:10px}table{border-collapse:collapse;width:100%}td,th{border:1px solid #dbe3ed;padding:8px}svg{width:100%;height:auto}@media(max-width:850px){.grid{display:block}}</style>
<header><h1>Fact归并与Relation：基础验证</h1><p>两套冻结Evidence分别处理 · 同一提示词与协议 · P0-P2，不是检索或Bot回答质量实验 · 真实/合成分开。</p>
<svg viewBox="0 0 1000 120" role="img" aria-label="授权Evidence分为单成员与归并Fact两路，各自提取有范围的关系"><defs><marker id="a" markerWidth="8" markerHeight="8" refX="6" refY="3" orient="auto"><path d="M0,0 L6,3 L0,6" fill="#4a6480"/></marker></defs><g fill="#eef4fb" stroke="#8aa3c2"><rect x="10" y="35" width="210" height="50" rx="8"/><rect x="345" y="5" width="220" height="45" rx="8"/><rect x="345" y="70" width="220" height="45" rx="8"/><rect x="690" y="5" width="285" height="45" rx="8"/><rect x="690" y="70" width="285" height="45" rx="8"/></g><g stroke="#4a6480" marker-end="url(#a)"><path d="M220 55 L345 28"/><path d="M220 65 L345 92"/><path d="M565 28 L690 28"/><path d="M565 92 L690 92"/></g><g fill="#243448" text-anchor="middle" font-size="17"><text x="115" y="66">获准且有序的Evidence</text><text x="455" y="34">单成员Fact（对照）</text><text x="455" y="99">等价归并Fact（候选）</text><text x="832" y="34">时序＋原文 → 有范围Relation</text><text x="832" y="99">时序＋原文 → 有范围Relation</text></g></svg>
<p>归并保留全部Evidence，但错误归并仍可能使后续只选一个成员时丢信息；“成员未删除”不等于语义安全。图示是本地实验，不是在线接入。</p></header>''']
    parts.append('<section><h2>汇总</h2>'+pre(summary)+'</section>')
    if (folder/'结论.md').exists():parts.append('<section>'+fold('结论与下一步（人工判断）',pre((folder/'结论.md').read_text()))+'</section>')
    ref={r['case']+'-'+r['grain']:r for r in reference['items']}
    for category,selected in [('真实BCS',[r for r in runs if not r['name'].startswith('synthetic-')]),
                              ('合成安全样例（独立统计）',[r for r in runs if r['name'].startswith('synthetic-')])]:
        parts.append('<h2>'+category+'</h2>')
        for run in selected:
            name=run['name'];base=read(folder/'inputs'/(name+'.json')); lookup={e['evidence_id']:e for e in base['evidence']}
            parts.append('<section><h2>'+escape(name)+'</h2>')
            parts.append(fold('调用前冻结的选定参照（不是完整图真值）',pre(ref.get(name,'合成案例独立按原文明示关系核对'))))
            stage=run['merge'];parts.append('<h3>Fact归并</h3><p>'+escape(stage['status'])+'</p>')
            if stage['status']=='complete':
                clusters=[f for f in stage['result']['snapshot']['facts']if len(f['evidence_ids'])>1]
                for f in clusters:
                    parts.append('<article><b>'+escape(f['fact_id'])+'</b>'+pre([lookup[i]for i in f['evidence_ids']])+'</article>')
                if not clusters:parts.append('<p>未提出归并，全部保留单成员。</p>')
            parts.append(fold('所有预测归并对的人工判定',pre(reviews['streams'][name]['merge_pairs'])))
            parts.append('<div class="grid">')
            for arm,title in [('relation_single','单成员Fact → Relation'),('relation_merged','归并Fact → Relation')]:
                stage=run[arm];parts.append('<article><h3>'+title+'</h3><p>'+escape(stage['status'])+'</p>')
                if stage['status']=='complete':
                    edges=stage['result']['scoped_relations']; facts={f['fact_id']:f['evidence_ids']for f in stage['result']['snapshot']['facts']}
                    for i,r in enumerate(edges):
                        parts.append(pre(dict(index=i,relation=r,source=[lookup[e]for e in facts[r['source_fact_id']]],target=[lookup[e]for e in facts[r['target_fact_id']]])))
                    if not edges:parts.append('<p>空关系。</p>')
                parts.append(fold('逐边人工核对',pre(reviews['streams'][name][arm]))+'</article>')
            parts.append('</div>'+fold('完整Evidence、来源时序及授权快照',pre(base))+fold('实际模型请求、原始响应、全部重试',pre(run))+'</section>')
    (folder/'index.html').write_text(''.join(parts)+'</html>')


def main(folder):
    manifest,reference,runs=audit(folder);reviews=read(folder/'manual-review.json')
    if reviews['reference_sha256']!=manifest['reference_sha256']:raise ValueError('Manual reference hash differs')
    if reviews['results_sha256']!=hashlib.sha256((folder/'results.json').read_bytes()).hexdigest():raise ValueError('Reviewed run differs')
    validate_reviews(runs,reviews);summary=summarize(reference,runs,reviews)
    (folder/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    render(folder,reference,runs,reviews,summary)
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('experiment',type=Path)
    main(parser.parse_args().experiment)
