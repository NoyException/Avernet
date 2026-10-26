"""Strict local JSON snapshot adapter. Caller/host supplies authorization, not Bot."""
from dataclasses import asdict
from .retrieval_models import Snapshot, Source, Evidence, Fact, Relation

SCHEMA='retrieval-snapshot-v1'


def decode(value):
    if not isinstance(value,dict) or value.get('schema')!=SCHEMA:
        raise ValueError('Unsupported retrieval snapshot schema')
    data=dict(value);data.pop('schema')
    def records(name,cls,array_fields=()):
        if name not in data or not isinstance(data[name],list):raise ValueError('Missing snapshot array')
        result=[]
        for record in data[name]:
            if not isinstance(record,dict):raise ValueError('Invalid snapshot record')
            record=dict(record)
            for field in array_fields:
                if field not in record and field=='context_event_ids':record[field]=[]
                values=record.get(field)
                if not isinstance(values,list) or any(not isinstance(v,str) for v in values):
                    raise ValueError('Invalid snapshot reference list')
                record[field]=tuple(values)
            try: result.append(cls(**record))
            except TypeError as exc: raise ValueError('Unknown or missing snapshot record field') from exc
        data[name]=tuple(result)
    records('sources',Source)
    records('evidence',Evidence,('source_event_ids','context_event_ids'))
    records('facts',Fact,('evidence_ids',))
    records('relations',Relation,('basis_evidence_ids',))
    for field in ('authorized_event_ids','context_evidence_ids','context_relation_ids'):
        values=data.get(field,[]) if field!='authorized_event_ids' else data.get(field)
        if not isinstance(values,list) or any(not isinstance(v,str) for v in values) or len(set(values))!=len(values):
            raise ValueError('Missing/invalid host authorization or context list')
        data[field]=frozenset(values)
    try:
        result=Snapshot(**data);result.validate();return result
    except TypeError as exc:
        raise ValueError('Unknown or missing snapshot field') from exc


def encode(snapshot):
    snapshot.validate();value=asdict(snapshot)
    for key in ('authorized_event_ids','context_evidence_ids','context_relation_ids'):
        value[key]=sorted(value[key])
    return dict(schema=SCHEMA,**value)
