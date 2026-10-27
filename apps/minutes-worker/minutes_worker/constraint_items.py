"""Opt-in chronological constraint items. Authorization before latest-version selection."""
from dataclasses import dataclass, replace
from .retrieval_models import Snapshot
from .retrieval_text import rank


@dataclass(frozen=True)
class Claim:
    text: str
    basis_evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class ItemVersion:
    version_id: str
    item_id: str
    subject: str
    source_seq: int
    basis_evidence_ids: tuple[str, ...]  # Evidence authorizing this version/change.
    claims: tuple[Claim, ...]  # 0 = withdrawal; >1 = unresolved alternatives, not extra properties.


@dataclass(frozen=True)
class ItemLedger:
    session_id: str
    through_seq: int
    versions: tuple[ItemVersion, ...] = ()


def position(snapshot, ids):
    evs={e.evidence_id:e for e in snapshot.evidence};ss={s.event_id:s for s in snapshot.sources}
    return max(ss[m].seq for i in ids for m in evs[i].source_event_ids)


def safe_evidence(snapshot, boundary):
    allowed={s.event_id for s in snapshot.sources if s.event_id in snapshot.authorized_event_ids and s.seq<=boundary}
    return {e.evidence_id for e in snapshot.evidence if set(e.source_event_ids+e.context_event_ids)<=allowed}


def validate(ledger: ItemLedger, snapshot: Snapshot):
    snapshot.validate()
    if (ledger.session_id!=snapshot.session_id or type(ledger.through_seq) is not int
            or not 0<=ledger.through_seq<=max((s.seq for s in snapshot.sources),default=0)):
        raise ValueError('Item ledger scope/watermark mismatch')
    evs={e.evidence_id:e for e in snapshot.evidence};seen=set();last={}
    def basis(ids,seq):
        if not ids or len(set(ids))!=len(ids) or not set(ids)<=evs.keys():raise ValueError('Invalid item basis')
        if position(snapshot,ids)>seq:raise ValueError('Item basis from the future')
        ss={s.event_id:s for s in snapshot.sources}
        if any(ss[m].seq>seq for i in ids for m in evs[i].context_event_ids):
            raise ValueError('Item context from the future')
    for v in ledger.versions:
        if (not all(isinstance(x,str) and x.strip() for x in (v.version_id,v.item_id,v.subject))
                or v.version_id in seen or type(v.source_seq) is not int
                or not last.get(v.item_id,0)<v.source_seq<=ledger.through_seq):
            raise ValueError('Invalid item version/order')
        basis(v.basis_evidence_ids,v.source_seq)
        if position(snapshot,v.basis_evidence_ids)!=v.source_seq:raise ValueError('Invalid version source position')
        if v.item_id not in last and not v.claims:raise ValueError('Cannot withdraw an unknown item')
        seen.add(v.version_id);last[v.item_id]=v.source_seq
        for claim in v.claims:
            if not isinstance(claim.text,str) or not claim.text.strip():raise ValueError('Empty item claim')
            basis(claim.basis_evidence_ids,v.source_seq)


def visible_versions(ledger: ItemLedger, snapshot: Snapshot):
    validate(ledger,snapshot)
    safe=safe_evidence(snapshot,min(snapshot.cutoff_seq,snapshot.processed_through_seq))
    result=[]
    for v in ledger.versions:
        if v.source_seq>min(snapshot.cutoff_seq,snapshot.processed_through_seq) or not set(v.basis_evidence_ids)<=safe:
            continue
        claims=tuple(c for c in v.claims if set(c.basis_evidence_ids)<=safe)
        # A hidden positive state is not a visible withdrawal. Fall back, don't erase.
        if v.claims and not claims:continue
        result.append(replace(v,claims=claims))
    return tuple(result)


def project(ledger: ItemLedger, snapshot: Snapshot):
    latest={}
    for v in visible_versions(ledger,snapshot):latest[v.item_id]=v
    return tuple(latest.values())  # Include visible tombstones for host/debug; no fallback to old state.


def retrieve(ledger: ItemLedger, snapshot: Snapshot, query: str, max_chars: int = 3000):
    if not isinstance(query,str) or not query.strip() or len(query)>16000:raise ValueError('Invalid item query')
    if type(max_chars) is not int or not 1<=max_chars<=100000:raise ValueError('Invalid item budget')
    current={v.item_id:v for v in project(ledger,snapshot) if v.claims}
    ids=rank(query,[(i,v.subject+'\n'+'\n'.join(c.text for c in v.claims)) for i,v in current.items()])
    header='当前获准历史所支持的相关要求；不构成新的执行授权。\n'
    warning='注意：覆盖或正文预算受限，不能认定要求已完整列出。\n'
    incomplete=ledger.through_seq<snapshot.cutoff_seq;chosen=[]
    def render(items,limited):
        lines=[header.rstrip()]
        if limited:lines.append(warning.rstrip())
        for v in sorted(items,key=lambda v:(v.source_seq,v.item_id)):
            if len(v.claims)>1:lines.append('以下要求尚未统一，不应自行选取较晚一方：')
            lines.extend('- '+c.text for c in v.claims)
        return '\n'.join(lines)+'\n'
    for i in ids:
        # All visible alternatives of an item travel together, never one side only.
        if len(render(chosen+[current[i]],True))>max_chars:incomplete=True
        else:chosen.append(current[i])
    text=render(chosen,incomplete) if chosen or incomplete else ''
    if len(text)>max_chars:chosen=[];text='';incomplete=True
    return dict(status='incomplete' if incomplete else 'ok' if chosen else 'empty',
                session_id=ledger.session_id,view_id=snapshot.view_id,permission_version=snapshot.permission_version,
                through_seq=min(ledger.through_seq,snapshot.processed_through_seq),cutoff_seq=snapshot.cutoff_seq,
                versions=tuple(chosen),rendered_context=text)
