"""Read-only protocol audit of supplementary calls; no model or credential loading."""
import argparse
import json
import logging
from pathlib import Path

from minutes_worker import brief_matters, writer
from minutes_worker.runtime import parse_evidence
from replay_extraction_requests_real import roles


def audit(root):
    logging.getLogger('minutes_worker.runtime').addHandler(logging.NullHandler())
    logging.getLogger('minutes_worker.runtime').propagate=False
    cases=list(sorted(root.glob('BCS-*'))) + [root/'synthetic/human',root/'synthetic/bot-A',root/'synthetic/bot-B']
    result=[]
    for folder in cases:
        source_file=folder/'sources.json' if (folder/'sources.json').exists() else root/'synthetic/sources.json'
        sources=json.loads(source_file.read_text())
        for p in sorted(folder.glob('call-*.json')):
            r=json.loads(p.read_text())
            item=dict(path=str(p.relative_to(root)),stage=r['stage'],message_bytes=r['message_bytes'])
            if 'response' not in r:
                item.update(status='transport_error',error_type=r['error_type']);result.append(item);continue
            user=r['messages'][1]['content']
            try:
                if r['stage']=='extraction':
                    focus,refs=roles(user,sources)
                    retained=parse_evidence(r['response'],focus,refs)
                    item.update(focus_seqs=[e['seq'] for e in focus],retained=len(retained))
                elif r['stage']=='brief':
                    payload=json.loads(user)
                    brief_matters.parse_reply(r['response'],{e['ref'] for e in payload['basis']})
                elif r['stage']=='writer':
                    payload=json.loads(user)
                    allowed={e['evidence_id'] for role in ('TAIL_SUPPORT','NEW_UPDATES','REFERENCE_ONLY') for e in payload[role]}
                    writer.parse_reply(r['response'],allowed,[e['evidence_id'] for e in payload['NEW_UPDATES']])
                else:
                    raise AssertionError('Unknown stage')
                item['status']='accepted'
            except (ValueError,TypeError,KeyError) as error:
                item.update(status='rejected',error_type=type(error).__name__)
            result.append(item)
    totals=dict(calls=len(result),accepted=sum(r['status']=='accepted' for r in result),
                rejected=sum(r['status']=='rejected' for r in result),transport_errors=sum(r['status']=='transport_error' for r in result))
    report=dict(totals=totals,calls=result)
    (root/'protocol-audit.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    return totals


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('root',type=Path)
    print(json.dumps(audit(parser.parse_args().root)))
