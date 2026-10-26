"""Audit and render the frozen budget ablation; never infer semantic grades."""
import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
from html import escape
import json
from pathlib import Path

from compare_retrieval_real import BOT_SYSTEM, digest
from minutes_worker.prompts import Message
from minutes_worker.retrieval import RetrievalTurn
from minutes_worker.retrieval_io import decode, encode
from minutes_worker.retrieval_models import Budget

GRAINS = {'atomic': '原有原子化', 'matter': '独立事项 v1'}
POLICIES = {'five': 5, 'chars': None}
LABELS = ('pass', 'partial', 'missing', 'wrong', 'unassessed')


def load(path):
    return json.loads(path.read_text())


def counts(grades):
    result = Counter(grades)
    if set(result) - set(LABELS):
        raise ValueError('Unknown grade')
    return {label: result[label] for label in LABELS}


def validate_reviews(gold, reviews, snapshots):
    """Fail closed on missing/duplicate grading; never fill an empty cell with pass."""
    expected = {(case, grain, p['id']) for case, c in gold['cases'].items()
                for grain in GRAINS for p in c['points']}
    found = {}
    for entry in reviews['entries']:
        key = entry['case'], entry['grain'], entry['point_id']
        if key in found or key not in expected:
            raise ValueError('Duplicate or unknown manual point')
        if set(entry['policies']) != set(POLICIES):
            raise ValueError('Missing policy grade')
        cells = [entry['evidence']]
        for policy in POLICIES:
            if set(entry['policies'][policy]) != {'memory', 'answer'}:
                raise ValueError('Missing layer grade')
            cells.extend(entry['policies'][policy].values())
        for cell in cells:
            if cell['grade'] not in LABELS or not cell['note'].strip():
                raise ValueError('Invalid manual grade or reason')
        ids = {e['evidence_id'] for e in snapshots[key[:2]]['evidence']}
        if not set(entry['corpus_evidence_ids']) <= ids:
            raise ValueError('Manual Evidence pointer outside corpus')
        found[key] = entry
    if set(found) != expected:
        raise ValueError('Missing manual point')
    return found


def audit(folder):
    manifest = load(folder / 'manifest.json')
    gold = load(folder / 'query-points.json')
    reviews = load(folder / 'manual-grades.json')
    checksum = hashlib.sha256((folder / 'query-points.json').read_bytes()).hexdigest()
    if checksum != manifest['gold_sha256'] or checksum != reviews['gold_sha256']:
        raise ValueError('Frozen point hash differs')
    if checksum != (folder / 'query-points.sha256').read_text().strip():
        raise ValueError('Frozen point sidecar differs')
    if len(gold['cases']) != 9 or sum(len(c['points']) for c in gold['cases'].values()) != 29:
        raise ValueError('Unexpected experiment denominator')
    if manifest['bot_prompt_sha256'] != digest(BOT_SYSTEM):
        raise ValueError('Prompt hash differs')
    if (folder / 'bot-system.txt').read_text() != BOT_SYSTEM:
        raise ValueError('Prompt artifact differs')
    core = Path(__file__).parents[1] / 'minutes_worker'
    for name, expected in manifest['implementation_sha256'].items():
        if hashlib.sha256((core / name).read_bytes()).hexdigest() != expected:
            raise ValueError('Frozen implementation changed: ' + name)
    runner = Path(__file__).with_name('compare_retrieval_budget_real.py')
    if hashlib.sha256(runner.read_bytes()).hexdigest() != manifest['runner_sha256']:
        raise ValueError('Frozen runner changed')
    snapshots = {}
    for case, annotation in gold['cases'].items():
        for grain in GRAINS:
            snap = load(folder / 'inputs' / f'{case}-{grain}.json')
            if digest(snap) != manifest['inputs_sha256'][case + '-' + grain]:
                raise ValueError('Snapshot hash differs')
            if digest(snap['sources']) != annotation['source_sha256']:
                raise ValueError('Source hash differs')
            sources = {s['seq'] for s in snap['sources']}
            if not all(set(p['source_seqs']) <= sources for p in annotation['points']):
                raise ValueError('Missing original source anchor')
            snapshots[case, grain] = snap
    grades = validate_reviews(gold, reviews, snapshots)
    results = load(folder / 'results.json')
    expected = {(c, g, p) for c in gold['cases'] for g in GRAINS for p in POLICIES}
    runs = {}
    for run in results:
        key = run['case'], run['grain'], run['policy']
        if key in runs or key not in expected:
            raise ValueError('Duplicate or unexpected run')
        if run != load(folder / 'runs' / ('-'.join(key) + '.json')):
            raise ValueError('Run/index differs')
        case, grain, policy = key
        snapshot = decode(snapshots[case, grain])
        query = gold['cases'][case]['question']
        memory = RetrievalTurn(snapshot, Budget(max_chars=3000, max_groups=POLICIES[policy])).automatic(query)
        if digest(memory.payload()) != digest(run['memory']) or len(memory.rendered_context) > 3000:
            raise ValueError('Actual memory/budget differs')
        messages = [Message('system', BOT_SYSTEM)]
        if memory.rendered_context:
            messages.append(Message('user', memory.rendered_context))
        messages.append(Message('user', query))
        bound = dict(snapshot_sha256=digest(encode(snapshot)), policy=policy,
                     max_groups=POLICIES[policy], max_chars=3000,
                     implementation_sha256=manifest['implementation_sha256'],
                     messages=[asdict(m) for m in messages])
        if run['query'] != query or digest(bound) != run['input_sha256']:
            raise ValueError('Request fingerprint differs')
        if run['snapshot_sha256'] != bound['snapshot_sha256']:
            raise ValueError('Run snapshot differs')
        if not 1 <= len(run['calls']) <= 3:
            raise ValueError('Retry count outside bound')
        for call in run['calls']:
            if call['messages'] != bound['messages']:
                raise ValueError('Actual model request differs')
        if run['status'] == 'complete' and run['answer'] != run['calls'][-1].get('response'):
            raise ValueError('Answer differs from captured response')
        if run['status'] != 'complete':
            for point in gold['cases'][case]['points']:
                if grades[case, grain, point['id']]['policies'][policy]['answer']['grade'] != 'unassessed':
                    raise ValueError('Failed answer cannot be graded')
        runs[key] = run
    if set(runs) != expected:
        raise ValueError('Missing run')
    return manifest, gold, reviews, grades, snapshots, runs


def summarize(gold, grades, snapshots, runs):
    summary = {}
    for grain in GRAINS:
        corpus = [g['evidence']['grade'] for (c, gname, p), g in grades.items() if gname == grain]
        summary[grain] = {'evidence': counts(corpus), 'policies': {}}
        for policy in POLICIES:
            subset = [r for (c, g, p), r in runs.items() if (g, p) == (grain, policy)]
            entries = [e for (c, g, p), e in grades.items() if g == grain]
            conditional = [e for e in entries if e['evidence']['grade'] == 'pass']
            summary[grain]['policies'][policy] = dict(
                memory=counts(e['policies'][policy]['memory']['grade'] for e in entries),
                answer=counts(e['policies'][policy]['answer']['grade'] for e in entries),
                memory_given_evidence_pass=counts(e['policies'][policy]['memory']['grade'] for e in conditional),
                conditional_denominator=len(conditional),
                complete_answers=sum(r['status'] == 'complete' for r in subset),
                calls=sum(len(r['calls']) for r in subset),
                average_chars=round(sum(len(r['memory']['rendered_context']) for r in subset) / len(subset), 1),
                maximum_chars=max(len(r['memory']['rendered_context']) for r in subset),
                average_groups=round(sum(len(r['memory']['groups']) for r in subset) / len(subset), 2),
                average_evidence=round(sum(len({e for g in r['memory']['groups'] for e in g['evidence_ids']}) for r in subset) / len(subset), 2),
                limits=dict(Counter(l for r in subset for l in r['memory']['limits'])))
    return dict(denominator_per_condition=29, cases=9, conditions=summary,
                relation_edges=sum(len(s['relations']) for s in snapshots.values()),
                complete_answers=sum(r['status'] == 'complete' for r in runs.values()),
                actual_calls=sum(len(r['calls']) for r in runs.values()))


def pre(value):
    if not isinstance(value, str):
        value = json.dumps(value, ensure_ascii=False, indent=2)
    return '<pre>' + escape(value) + '</pre>'


def fold(title, body):
    return '<details><summary>' + escape(title) + '</summary>' + body + '</details>'


def render(folder, manifest, gold, reviews, grades, snapshots, runs, summary):
    parts = ['''<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<title>检索粒度 × 预算｜独立对照</title><meta name="viewport" content="width=device-width">
<style>body{font:16px/1.65 system-ui;margin:32px auto;padding:0 20px;max-width:1500px;color:#243448;background:#f5f7fa}
section,article,header{background:white;padding:22px;border-radius:12px;margin:18px 0;border:1px solid #dce4ec}
.grid{display:grid;grid-template-columns:1fr 1fr;gap:16px}pre{white-space:pre-wrap;overflow-wrap:anywhere;font:14px/1.7 ui-monospace,monospace;background:#f7f9fc;padding:14px}
table{border-collapse:collapse;width:100%;font-size:14px}td,th{border:1px solid #dce4ec;padding:8px;text-align:left}summary{cursor:pointer;font-weight:600;padding:10px}a{color:#2261b0}.pass{color:#187343}.partial{color:#956600}.missing,.wrong{color:#ad3232}@media(max-width:900px){.grid{grid-template-columns:1fr}body{padding:8px}}</style>
<header><h1>原有原子化 / 独立事项：检索预算对照</h1>
<p>2026-10-26 · 仅本轮36份新回答，未混入旧轮次 · 真实 Flash 模型 · 29个调用前冻结的重要要点。</p>
<p>每种粒度对照：3000字符＋最多5个依据组 → 3000字符、不设组数上限。两边都保留整组依据及安全边界，默认与线上服务不变。</p>
<p>这是冷启动/遗忘压力测试，不是连续群聊E2E。人工非盲、单次运行、9个问题，不代表通用正确率；BCS-03两套上游不完整，均排除。两套提取方案的差异不是纯粒度因果消融。</p></header>''']
    table = '<section><h2>分层重要要点保留</h2><p>表中仅完整pass；partial不折算半分。主分母始终29，不能删除上游已丢失的要点。</p><table><tr><th>Evidence方案</th><th>预算</th><th>完整语料</th><th>注入</th><th>回答</th><th>平均字符 / 组</th></tr>'
    for grain, label in GRAINS.items():
        for policy in POLICIES:
            c = summary['conditions'][grain]
            m = c['policies'][policy]
            table += f'<tr><td>{label}</td><td>{"＋5组" if policy == "five" else "仅字符"}</td><td>{c["evidence"]["pass"]}/29</td><td>{m["memory"]["pass"]}/29</td><td>{m["answer"]["pass"]}/29</td><td>{m["average_chars"]} / {m["average_groups"]}</td></tr>'
    parts.append(table + '</table><p>pass=必要含义完整；partial=必要条件/内容不完整；missing=缺失或无法回答已知历史；wrong=重要值、归属、阶段/状态错误。unassessed明确不算通过。</p>' + fold('机械指标与条件分母', pre(summary)) + '</section>')
    conclusion = folder / '结论.md'
    if conclusion.exists():
        parts.append('<section>' + fold('结论、瓶颈与下一步（人工判断）', pre(conclusion.read_text())) + '</section>')
    parts.append('<nav>' + ' · '.join(f'<a href="#{c}">{c.upper()}</a>' for c in gold['cases']) + '</nav>')
    for case, annotation in gold['cases'].items():
        parts.append(f'<section id="{case}"><h2>{case.upper()}</h2><p>{escape(annotation["question"])}</p>')
        parts.append(fold('固定的最低必要要点（未提供给模型）', pre(annotation['points'])))
        parts.append('<div class="grid">')
        for grain, label in GRAINS.items():
            for policy in POLICIES:
                run = runs[case, grain, policy]
                title = label + (' · 3000字符＋5组' if policy == 'five' else ' · 仅3000字符')
                parts.append('<article><h3>' + title + '</h3><p>' + escape(run['status']) + f' · {len(run["memory"]["rendered_context"])}字符 · {len(run["memory"]["groups"])}组 · {len(run["calls"])}次调用</p>')
                parts.append('<h4>Bot实际回答（原始Markdown）</h4>' + pre(run['answer']))
                parts.append(fold('实际注入正文（模型仅看此正文）', pre(run['memory']['rendered_context'])))
                rows = '<table><tr><th>要点</th><th>Evidence</th><th>注入</th><th>回答</th></tr>'
                for point in annotation['points']:
                    e = grades[case, grain, point['id']]
                    cells = [e['evidence'], e['policies'][policy]['memory'], e['policies'][policy]['answer']]
                    rows += '<tr><td>' + escape(point['id']) + '</td>'
                    rows += ''.join(f'<td class="{c["grade"]}">{c["grade"]}</td>' for c in cells) + '</tr>'
                parts.append(rows + '</table>')
                detail = [grades[case, grain, pt['id']] for pt in annotation['points']]
                parts.append(fold('逐点判定依据与语料Evidence指针', pre(detail)))
                parts.append('</article>')
        parts.append('</div>')
        issues = [i for i in reviews['off_checklist_issues'] if i['case'] == case]
        parts.append(fold('清单外观察（不代表穷尽所有错误）', pre(issues)))
        parts.append(fold('原始消息（两套来源已核对一致）', pre(snapshots[case, 'atomic']['sources'])))
        for grain, label in GRAINS.items():
            parts.append(fold(label + '：完整Evidence / Fact / Relation快照', pre(snapshots[case, grain])))
        parts.append('</section>')
    parts.append('<section>' + fold('复核与范围清单', pre(manifest)) + '</section></html>')
    (folder / 'index.html').write_text(''.join(parts))


def main(folder):
    manifest, gold, reviews, grades, snapshots, runs = audit(folder)
    summary = summarize(gold, grades, snapshots, runs)
    (folder / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
    render(folder, manifest, gold, reviews, grades, snapshots, runs, summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('experiment', type=Path)
    main(parser.parse_args().experiment)
