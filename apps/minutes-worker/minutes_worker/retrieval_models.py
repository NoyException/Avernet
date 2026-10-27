"""Versioned, host-authorized retrieval snapshot. No permission inference or storage."""
from dataclasses import dataclass

TYPES = {'decision_constraint', 'state', 'proposal', 'judgment'}


@dataclass(frozen=True)
class Source:
    event_id: str
    seq: int
    speaker: str
    text: str
    occurred_at: str


@dataclass(frozen=True)
class Evidence:
    evidence_id: str
    statement: str
    detail: str
    statement_type: str
    source_event_ids: tuple[str, ...]
    context_event_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class Snapshot:
    session_id: str
    view_id: str
    permission_version: str
    cutoff_seq: int
    processed_through_seq: int
    authorized_event_ids: frozenset[str]
    sources: tuple[Source, ...]
    evidence: tuple[Evidence, ...]
    # These mean fully present in THIS model request, not previously delivered.
    context_evidence_ids: frozenset[str] = frozenset()

    def validate(self):
        if not all(isinstance(v, str) and v.strip() for v in (
                self.session_id, self.view_id, self.permission_version)):
            raise ValueError('Host must bind session, view and permission version')
        if (type(self.cutoff_seq) is not int or type(self.processed_through_seq) is not int
                or not 0 <= self.processed_through_seq <= self.cutoff_seq):
            raise ValueError('Invalid contiguous processing/cutoff positions')
        def index(items, key):
            result = {getattr(i, key): i for i in items}
            if len(result) != len(items) or any(not isinstance(k,str) or not k for k in result):
                raise ValueError('Duplicate or invalid snapshot IDs')
            return result
        sources=index(self.sources,'event_id');evs=index(self.evidence,'evidence_id')
        if (len({s.seq for s in self.sources}) != len(self.sources)
                or any(type(s.seq) is not int or s.seq <= 0 or not all(isinstance(v,str)
                       for v in (s.speaker,s.text,s.occurred_at)) for s in self.sources)):
            raise ValueError('Invalid source order or content')
        if not self.authorized_event_ids <= sources.keys():
            raise ValueError('Authorized sources missing from snapshot')
        for e in self.evidence:
            if (not e.source_event_ids or len(set(e.source_event_ids)) != len(e.source_event_ids)
                    or not set(e.source_event_ids + e.context_event_ids) <= sources.keys()
                    or e.statement_type not in TYPES or not isinstance(e.statement,str)
                    or not e.statement.strip() or not isinstance(e.detail,str)):
                raise ValueError('Invalid Evidence content/dependencies')
        if not self.context_evidence_ids <= evs.keys():
            raise ValueError('Unknown current-context reference')


@dataclass(frozen=True)
class Budget:
    max_chars: int = 3000

    def validate(self):
        if type(self.max_chars) is not int or not 1 <= self.max_chars <= 100000:
            raise ValueError('Character budget must be 1..100000')
