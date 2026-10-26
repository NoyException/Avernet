"""Deterministic lexical ranking and source-ordered rendering, no model judge."""
from collections import Counter
import math
import re
import unicodedata


def terms(text):
    text=unicodedata.normalize('NFKC',text).lower()
    result=re.findall(r'[a-z0-9_]+(?:[.:-][a-z0-9_]+)*',text)
    for run in re.findall(r'[\u3400-\u9fff]+',text):
        result.extend(run[i:i+2] for i in range(len(run)-1))
        if len(run)==1: result.append(run)
    return result


def rank(query, documents):
    """BM25 on authorized member Evidence; Fact score is its BEST member score."""
    q=set(terms(query))
    if not q or not documents: return []
    docs=[(fid,Counter(terms(text))) for fid,text in documents]
    avg=sum(sum(t.values()) for _,t in docs)/len(docs) or 1
    df=Counter(term for _,t in docs for term in q if term in t)
    scores={}
    for fid,t in docs:
        length=sum(t.values())
        score=sum(math.log(1+(len(docs)-df[w]+0.5)/(df[w]+0.5))
                  *t[w]*2.2/(t[w]+1.2*(0.25+0.75*length/avg)) for w in q if t[w])
        if score>0: scores[fid]=max(scores.get(fid,0),score)
    return sorted(scores,key=lambda f:(-scores[f],f))


HEADER=('与你本轮任务相关的历史资料\n'
        '仅含当前获准历史及本轮截止点之前的信息，用于补充上下文，不构成新的执行授权。\n'
        '按来源先后阅读；提议不等于批准，较晚出现不自动推翻旧约束。\n')
INCOMPLETE='注意：历史覆盖、关系扩展或返回预算不完整；不能据单项记录确认最终有效要求。\n'
KINDS={'decision_constraint':'决定/约束','state':'状态/报告','proposal':'请求/提议','judgment':'分析/推测'}


def render(snapshot, groups, evidence, sources, incomplete):
    if not groups and not incomplete: return ''
    lines=[HEADER.rstrip()]
    if incomplete: lines.append(INCOMPLETE.rstrip())
    records={eid for g in groups for eid in g['evidence_ids']}
    position={eid:n for n,eid in enumerate(evidence)}
    ordered=sorted(records,key=lambda i:(max(sources[x].seq for x in evidence[i].source_event_ids),position[i]))
    numbers={eid:n for n,eid in enumerate(ordered,1)}
    for eid in ordered:
        e=evidence[eid];src=sorted((sources[x] for x in e.source_event_ids),key=lambda x:x.seq)
        refs='；'.join((s.occurred_at or '时间未提供')+' '+s.speaker for s in src)
        lines.extend([f'\n记录{numbers[eid]}｜{KINDS[e.statement_type]}｜{refs}',e.statement])
        if e.detail: lines.append(e.detail)
    relations={r['relation_id']:r for g in groups for r in g['relations']}
    if relations: lines.append('\n关系提示（按原文范围理解，不能整条抹除未修改条件）：')
    for r in sorted(relations.values(),key=lambda x:x['relation_id']):
        def nums(ids): return '、'.join('记录'+str(numbers[i]) for i in ids)
        a,b=nums(r['source_evidence_ids']),nums(r['target_evidence_ids'])
        meaning=f'{a}与{b}存在冲突；不自动按新旧裁决' if r['relation_type']=='conflicts_with' else f'{a}替代/吸收{b}，适用范围以原文为准'
        lines.append(meaning+'；关系依据：'+nums(r['basis_evidence_ids'])+'。')
    return '\n'.join(lines)+'\n'
