"""Immutable constraint versions and authorized projection. No model, transport or storage."""
from dataclasses import dataclass, replace
from .retrieval_models import Snapshot
from .retrieval_text import rank


@dataclass(frozen=True)
class Version:
    version_id: str
    subject: str
    text: str
    basis_evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class Revision:
    revision_id: str
    target_ids: tuple[str, ...]
    replacement_id: str  # Empty string means explicit withdrawal, not unknown replacement.
    basis_evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class Ledger:
    session_id: str
    through_seq: int
    versions: tuple[Version, ...] = ()
    revisions: tuple[Revision, ...] = ()


def position(snapshot, ids):
    evs={e.evidence_id:e for e in snapshot.evidence};sources={s.event_id:s for s in snapshot.sources}
    return max(sources[m].seq for i in ids for m in evs[i].source_event_ids)


def validate(ledger: Ledger, snapshot: Snapshot):
    snapshot.validate()
    if ledger.session_id != snapshot.session_id or type(ledger.through_seq) is not int or not 0 <= ledger.through_seq <= max((s.seq for s in snapshot.sources),default=0):
        raise ValueError('Constraint ledger scope/watermark mismatch')
    evs={e.evidence_id:e for e in snapshot.evidence};vs={v.version_id:v for v in ledger.versions}
    if len(vs)!=len(ledger.versions) or any(not isinstance(k,str) or not k for k in vs):
        raise ValueError('Invalid version IDs')
    def basis(ids):
        if not ids or len(set(ids))!=len(ids) or not set(ids)<=evs.keys():
            raise ValueError('Missing constraint basis')
        if position(snapshot,ids)>ledger.through_seq:raise ValueError('Basis beyond ledger watermark')
    for v in ledger.versions:
        if not all(isinstance(x,str) and x.strip() for x in (v.subject,v.text)):
            raise ValueError('Empty constraint')
        basis(v.basis_evidence_ids)
    seen=set()
    for r in ledger.revisions:
        if not r.revision_id or r.revision_id in seen:raise ValueError('Invalid revision ID')
        seen.add(r.revision_id);basis(r.basis_evidence_ids)
        if (not r.target_ids or len(set(r.target_ids))!=len(r.target_ids) or not set(r.target_ids)<=vs.keys()
                or r.replacement_id in r.target_ids or (r.replacement_id and r.replacement_id not in vs)):
            raise ValueError('Invalid revision endpoints')
        for target in r.target_ids:
            if position(snapshot,r.basis_evidence_ids)<=position(snapshot,vs[target].basis_evidence_ids):
                raise ValueError('Revision must follow old basis')
        if r.replacement_id:
            new=vs[r.replacement_id]
            if position(snapshot,new.basis_evidence_ids)!=position(snapshot,r.basis_evidence_ids):
                raise ValueError('Revision and replacement must share source position')
            # New version cannot hide a premise needed to derive it, or vice versa.
            if set(new.basis_evidence_ids)!=set(r.basis_evidence_ids):
                raise ValueError('Replacement and revision require identical explicit basis')


def project(ledger: Ledger, snapshot: Snapshot):
    validate(ledger,snapshot)
    ss={s.event_id:s for s in snapshot.sources};boundary=min(snapshot.cutoff_seq,snapshot.processed_through_seq)
    allowed={i for i in snapshot.authorized_event_ids if ss[i].seq<=boundary}
    safe={e.evidence_id for e in snapshot.evidence if set(e.source_event_ids+e.context_event_ids)<=allowed}
    visible={v.version_id:v for v in ledger.versions if set(v.basis_evidence_ids)<=safe}
    edges=tuple(replace(r,target_ids=tuple(i for i in r.target_ids if i in visible))
                for r in ledger.revisions if set(r.basis_evidence_ids)<=safe
                and any(i in visible for i in r.target_ids) and (not r.replacement_id or r.replacement_id in visible))
    retired={i for r in edges for i in r.target_ids}
    active=tuple(v for v in visible.values() if v.version_id not in retired)
    return active,tuple(visible.values()),edges


def retrieve(ledger: Ledger, snapshot: Snapshot, query: str, max_chars: int = 3000):
    if not isinstance(query,str) or not query.strip() or len(query)>16000:
        raise ValueError('Invalid constraint query')
    if type(max_chars) is not int or not 1<=max_chars<=100000:raise ValueError('Invalid budget')
    active,_,_=project(ledger,snapshot);vs={v.version_id:v for v in active}
    ids=rank(query,[(v.version_id,v.subject+'\n'+v.text) for v in active])
    header='当前获准历史所支持的相关要求；不是新增执行授权，也不保证已解决所有分歧。\n'
    warning='注意：覆盖或正文预算受限；不能据此认定要求已完整列出。\n'
    incomplete=ledger.through_seq<snapshot.cutoff_seq;chosen=[]
    def render(items,limited):
        return header+(warning if limited else '')+'\n'.join('- '+v.text for v in sorted(items,key=lambda v:(position(snapshot,v.basis_evidence_ids),v.version_id)))
    for i in ids:
        # Reserve warning from the start; never emit a partial requirement.
        if len(render(chosen+[vs[i]],True))>max_chars:incomplete=True
        else:chosen.append(vs[i])
    text=render(chosen,incomplete) if chosen or incomplete else ''
    if len(text)>max_chars:text='';chosen=[];incomplete=True
    return dict(status='incomplete' if incomplete else 'ok' if chosen else 'empty',
                session_id=ledger.session_id,view_id=snapshot.view_id,permission_version=snapshot.permission_version,
                through_seq=min(ledger.through_seq,snapshot.processed_through_seq),cutoff_seq=snapshot.cutoff_seq,
                versions=tuple(chosen),rendered_context=text)
