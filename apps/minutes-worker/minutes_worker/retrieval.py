"""History search over authorized Evidence. Current requirements live in constraint_items."""
from dataclasses import asdict, dataclass
from .retrieval_models import Snapshot, Budget
from .retrieval_text import rank

HEADER = '与你本轮查询相关的历史资料；按来源顺序阅读，不代表当前仍有效的要求。'
INCOMPLETE = '注意：历史处理或返回预算不完整，未返回不等于原记录不存在。'
KINDS = {'decision_constraint':'决定/约束','state':'状态/报告','proposal':'请求/提议','judgment':'分析/推测'}


@dataclass(frozen=True)
class Result:
    status: str
    scope: dict
    evidence_ids: tuple[str, ...]
    rendered_context: str

    def payload(self):
        return asdict(self)


def retrieve(snapshot: Snapshot, query: str, budget: Budget = Budget()) -> Result:
    snapshot.validate();budget.validate()
    if not isinstance(query,str) or not query.strip() or len(query)>16000:
        raise ValueError('Query must contain 1..16000 characters')
    sources={s.event_id:s for s in snapshot.sources}
    boundary=min(snapshot.cutoff_seq,snapshot.processed_through_seq)
    allowed={i for i in snapshot.authorized_event_ids if sources[i].seq<=boundary}
    evidence={e.evidence_id:e for e in snapshot.evidence if set(e.source_event_ids+e.context_event_ids)<=allowed}
    matches=rank(query,[(i,e.statement+'\n'+e.detail) for i,e in evidence.items()])
    order={e.evidence_id:n for n,e in enumerate(snapshot.evidence)}
    def position(i):
        return max(sources[m].seq for m in evidence[i].source_event_ids),order[i]
    def render(ids,incomplete):
        if not ids and not incomplete:return ''
        lines=[HEADER]
        if incomplete:lines.append(INCOMPLETE)
        for i in sorted(ids,key=position):
            e=evidence[i]
            refs='；'.join((s.occurred_at or '时间未提供')+' '+s.speaker+'（来源顺序 '+str(s.seq)+'）'
                          for s in sorted((sources[m] for m in e.source_event_ids),key=lambda s:s.seq))
            lines.extend(['',KINDS[e.statement_type]+'｜'+refs,e.statement])
            if e.detail:lines.append(e.detail)
        return '\n'.join(lines)+'\n'
    incomplete=snapshot.processed_through_seq<snapshot.cutoff_seq;chosen=[]
    for i in matches:
        if i in snapshot.context_evidence_ids:continue
        if len(render(chosen+[i],True))>budget.max_chars:incomplete=True
        else:chosen.append(i)
    text=render(chosen,incomplete)
    if len(text)>budget.max_chars:text='';chosen=[];incomplete=True
    scope=dict(session_id=snapshot.session_id,view_id=snapshot.view_id,permission_version=snapshot.permission_version,
               cutoff_seq=snapshot.cutoff_seq,processed_through_seq=snapshot.processed_through_seq)
    return Result('incomplete' if incomplete else 'ok' if chosen else 'empty',scope,
                  tuple(sorted(chosen,key=position)),text)
