"""Opt-in retrieval over an immutable host snapshot. No routing, DB or model I/O."""
from dataclasses import asdict, dataclass
import time
from .retrieval_models import Snapshot, Budget
from .retrieval_text import rank, render


@dataclass(frozen=True)
class Result:
    status: str
    scope: dict
    groups: tuple[dict, ...]
    limits: tuple[str, ...]
    rendered_context: str

    def payload(self): return asdict(self)


def _projection(snapshot):
    sources={s.event_id:s for s in snapshot.sources}
    boundary=min(snapshot.cutoff_seq,snapshot.processed_through_seq)
    allowed={i for i in snapshot.authorized_event_ids if sources[i].seq <= boundary}
    # Context dependencies are conservative: all references may have informed text.
    evs={e.evidence_id:e for e in snapshot.evidence
         if set(e.source_event_ids+e.context_event_ids) <= allowed}
    facts={f.fact_id:tuple(i for i in f.evidence_ids if i in evs) for f in snapshot.facts}
    facts={i:members for i,members in facts.items() if members}
    rels=[r for r in snapshot.relations if r.source_fact_id in facts and r.target_fact_id in facts
          and set(r.basis_evidence_ids) <= evs.keys()]
    return sources,evs,facts,rels


def _cycle(nodes, edges):
    adj={n:[] for n in nodes}
    for r in edges:
        if r.relation_type=='supersedes': adj[r.source_fact_id].append(r.target_fact_id)
    grey=set();black=set()
    def visit(n):
        if n in grey:return True
        if n in black:return False
        grey.add(n)
        if any(visit(x) for x in adj[n]):return True
        grey.remove(n);black.add(n);return False
    return any(visit(n) for n in sorted(nodes))


def _expand(seed, adjacency, budget, deadline):
    pending=[seed];nodes=set();edges={}
    while pending:
        if time.monotonic()>deadline:return nodes,list(edges.values()),'timeout'
        n=pending.pop()
        if n in nodes:continue
        if len(nodes)>=budget.max_nodes:return nodes,list(edges.values()),'relation_limit'
        nodes.add(n)
        for r in adjacency[n]:
            edges[r.relation_id]=r
            if len(edges)>budget.max_edges:return nodes,list(edges.values()),'relation_limit'
            other=r.target_fact_id if r.source_fact_id==n else r.source_fact_id
            if other not in nodes:pending.append(other)
    values=list(edges.values())
    return nodes,values,'relation_cycle' if _cycle(nodes,values) else ''


def retrieve(snapshot: Snapshot, query: str, budget: Budget = Budget()) -> Result:
    snapshot.validate();budget.validate()
    if not isinstance(query,str) or not query.strip() or len(query)>16000:
        raise ValueError('Query must contain 1..16000 characters')
    deadline=time.monotonic()+budget.timeout_s
    sources,evs,facts,relations=_projection(snapshot)
    scope=dict(session_id=snapshot.session_id,view_id=snapshot.view_id,
               permission_version=snapshot.permission_version,cutoff_seq=snapshot.cutoff_seq,
               processed_through_seq=snapshot.processed_through_seq)
    limits=[]
    if snapshot.processed_through_seq<snapshot.cutoff_seq: limits.append('coverage_incomplete')
    documents=[(i,evs[i].statement+'\n'+evs[i].detail) for ids in facts.values() for i in ids]
    owner={i:f for f,ids in facts.items() for i in ids}
    matches=rank(query,documents)
    ordered=list(dict.fromkeys(owner[i] for i in matches))
    # A Fact's members are equivalent by the supplied contract. Pick the best
    # matching authorized member, or latest support for relation-only endpoints.
    chosen={f:max(ids,key=lambda i:(max(sources[x].seq for x in evs[i].source_event_ids),i))
            for f,ids in facts.items()}
    for i in reversed(matches):chosen[owner[i]]=i
    selected={f:(i,) for f,i in chosen.items()}
    adjacency={f:[] for f in facts}
    for r in relations:
        adjacency[r.source_fact_id].append(r);adjacency[r.target_fact_id].append(r)
    groups=[];visited=set()
    for seed in ordered:
        if seed in visited:continue
        if time.monotonic()>deadline:
            limits.append('timeout');break
        nodes,edges,problem=_expand(seed,adjacency,budget,deadline)
        visited.update(nodes)
        if problem:
            limits.append(problem)
            # Never publish one stale side of an incomplete component.
            continue
        ids={i for n in nodes for i in selected[n]}
        ids.update(i for r in edges for i in r.basis_evidence_ids)
        if ids<=snapshot.context_evidence_ids and {r.relation_id for r in edges}<=snapshot.context_relation_ids:
            continue
        group=dict(fact_ids=sorted(nodes),evidence_ids=sorted(ids),relations=[dict(
            relation_id=r.relation_id,relation_type=r.relation_type,
            source_fact_id=r.source_fact_id,target_fact_id=r.target_fact_id,
            source_evidence_ids=list(selected[r.source_fact_id]),target_evidence_ids=list(selected[r.target_fact_id]),
            basis_evidence_ids=list(r.basis_evidence_ids)) for r in sorted(edges,key=lambda x:x.relation_id)])
        if budget.max_groups is not None and len(groups)>=budget.max_groups:
            limits.append('group_limit');continue
        # Reserve the incomplete notice even when this is the first omitted group.
        prospective=render(snapshot,groups+[group],evs,sources,True)
        if len(prospective)>budget.max_chars:
            limits.append('character_limit');continue
        groups.append(group)
    limits=tuple(dict.fromkeys(limits))
    text=render(snapshot,groups,evs,sources,bool(limits))
    if len(text)>budget.max_chars:
        # Even a warning cannot fit. Return structured diagnostics, never truncate.
        groups=[];text='';limits=tuple(dict.fromkeys(limits+('character_limit',)))
    return Result('incomplete' if limits else 'ok' if groups else 'empty',scope,tuple(groups),limits,text)


class RetrievalTurn:
    """Two local caller entry points bound to the SAME trusted snapshot, no cache."""
    def __init__(self, snapshot: Snapshot, budget: Budget = Budget()):
        snapshot.validate();budget.validate()
        self.snapshot,self.budget=snapshot,budget

    def automatic(self, task: str, recent_context: tuple[str, ...] = ()) -> Result:
        if not isinstance(task,str) or not task.strip():raise ValueError('Missing current task')
        # Recent context only disambiguates; it never determines history visibility.
        if any(not isinstance(s,str) for s in recent_context):raise ValueError('Invalid recent context')
        query=task[:12000]+'\n'+'\n'.join(recent_context[-4:])[-3000:]
        return retrieve(self.snapshot,query,self.budget)

    def search_history(self, query: str) -> Result:
        return retrieve(self.snapshot,query,self.budget)
