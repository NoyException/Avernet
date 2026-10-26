"""Audit real retrieval artifacts without calling a model; counts are not accuracy."""
import argparse
import pathlib
import json
import collections
import hashlib


def summarize(folder):
    p=pathlib.Path(folder)
    rows=json.loads((p/'answers.json').read_text());tools=json.loads((p/'tool/results.json').read_text())
    relations=[json.loads(f.read_text()) for f in sorted((p/'relations').glob('*.json'))]
    metrics={'automatic':{},'active_tool':{},'formal_calls':{},'limits':'Mechanical metrics are not semantic accuracy; manual observations are non-blind.'}
    for group in ('baseline','candidate','synthetic'):
        for arm in ('none','lexical','relations'):
            rs=[r for r in rows if r['arm']==arm and (r['name'].startswith('synthetic-') if group=='synthetic' else r['name'].endswith('-'+group))]
            metrics['automatic'][group+'-'+arm]=dict(streams=len(rs),complete=sum(r['status']=='complete' for r in rs),
                memory_status=dict(collections.Counter(r['memory']['status'] for r in rs if r['memory'])),
                memory_characters=sum(len(r['memory']['rendered_context']) for r in rs if r['memory']),
                limits=dict(collections.Counter(x for r in rs if r['memory'] for x in r['memory']['limits'])),
                calls=sum(len(r['calls']) for r in rs))
    metrics['active_tool']=dict(streams=len(tools),complete=sum(r['status']=='complete' for r in tools),
        actions=dict(collections.Counter(r['decision'].get('action','failed') for r in tools)),
        memory_status=dict(collections.Counter(r['memory']['status'] for r in tools if r['memory'])),
        calls=sum(len(r['calls']) for r in tools))
    metrics['formal_calls']=dict(relations=sum(len(r['calls']) for r in relations),automatic=sum(len(r['calls']) for r in rows),tool=sum(len(r['calls']) for r in tools))
    metrics['relations']=dict(streams=len(relations),complete=sum(r['status']=='complete' for r in relations),
        bcs_edges=sum(len(r['snapshot']['relations']) for r in relations if r['name'].startswith('bcs-')),
        synthetic_edges=sum(len(r['snapshot']['relations']) for r in relations if r['name'].startswith('synthetic-')))
    # Count unique actually captured requests over exploration + final artifacts; reused calls are byte-identical.
    seen={}
    root=p.parent
    for path in list((root/'relations').glob('*.json'))+list((root/'answers').glob('*.json'))+list((root/'tool-debug-payload-attempt').glob('*.json'))+list((p/'relations').glob('*.json'))+list((p/'answers').glob('*.json'))+list((p/'tool').glob('*.json')):
        d=json.loads(path.read_text())
        if not isinstance(d,dict):continue
        for call in d.get('calls',[]):seen[hashlib.sha256(json.dumps(call,sort_keys=True).encode()).hexdigest()]=call
    metrics['all_captured_unique_calls_including_archived_attempts']=len(seen)
    (p/'metrics.json').write_text(json.dumps(metrics,ensure_ascii=False,indent=2)+'\n')
    manifest=json.loads((p/'manifest.json').read_text());impl=pathlib.Path(__file__).parents[1]/'minutes_worker'
    checks=dict(core_hash_matches_manifest=all(hashlib.sha256((impl/n).read_bytes()).hexdigest()==v for n,v in manifest['implementation_sha256'].items()),
     auto_injection_matches_audit=all(not r['memory'] or r['calls'][0]['messages'][1]['content']==r['memory']['rendered_context'] for r in rows if r['memory'] and r['memory']['rendered_context']),
     auto_injection_within_budget=all(not r['memory'] or len(r['memory']['rendered_context'])<=3000 for r in rows),
     tool_injection_within_budget=all(not r['memory'] or len(r['memory']['rendered_context'])<=3000 for r in tools),
     tool_receives_only_rendered_context=all(not r['memory'] or r['calls'][-1]['messages'][-1]['content']==(r['memory']['rendered_context'] or r['memory']['status']) for r in tools),
     sources_ordered_in_snapshot=all([s['seq'] for s in r['snapshot']['sources']]==sorted(s['seq'] for s in r['snapshot']['sources']) for r in relations))
    if not all(checks.values()): raise ValueError('Artifact audit failed: '+json.dumps(checks))
    (p/'validation.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(metrics,ensure_ascii=False,indent=2));print(checks)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder')
    summarize(parser.parse_args().folder)
