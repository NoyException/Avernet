"""Small authorized snapshots for minutes-v2 contract tests."""
from minutes_worker.retrieval_models import Snapshot, Source, Evidence


def snapshot(texts):
    sources=tuple(Source('m'+str(i),i,'负责人',t,'') for i,t in enumerate(texts,1))
    evidence=tuple(Evidence('e'+str(i),s.text,'','decision_constraint',(s.event_id,)) for i,s in enumerate(sources,1))
    return Snapshot('session','view','grant',len(sources),len(sources),frozenset(s.event_id for s in sources),sources,evidence)
