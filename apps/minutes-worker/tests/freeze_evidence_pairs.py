"""Freeze selected non-blind pair labels BEFORE real calls. Not graph recall gold."""
import argparse
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil

from compare_reference_pipeline_real import dump
from compare_retrieval_real import synthetic
from minutes_worker.retrieval_io import encode
from minutes_worker.retrieval_models import Source, Evidence, Snapshot


def freeze(inputs, old_reference, output):
    os.umask(0o077)
    if output.exists():
        raise ValueError('Freeze requires a new directory')
    (output / 'inputs').mkdir(parents=True, mode=0o700)
    old = json.loads(old_reference.read_text()); pairs = []; hashes = {}
    for item in old['items']:
        name = item['case'] + '-' + item['grain']; src = inputs / (name+'.json')
        sha = hashlib.sha256(src.read_bytes()).hexdigest()
        if sha != item['snapshot_sha256']:
            raise ValueError('Old frozen snapshot changed')
        shutil.copyfile(src, output / 'inputs' / src.name); hashes[name] = sha
        snapshot = json.loads(src.read_text()); ev = snapshot['evidence']; seen = set()
        revisions = {frozenset((a,b)) for r in item['relation_anchors'] for a in r['old_evidence_ids'] for b in r['new_evidence_ids']}
        selected = item['pairs'] + item['no_edge_anchors']
        # Three atomic newer reports describe the SAME field correction, not independent updates.
        if name == 'bcs-05-atomic':
            selected += [dict(evidence_ids=[ev[15]['evidence_id'],ev[j]['evidence_id']],note='同一次output→result字段修订的重复报告锚点') for j in (18,19)]
            selected += [dict(evidence_ids=[ev[17]['evidence_id'],ev[18]['evidence_id']],note='字段修正与含验收/收尾的长报告部分重合，不整条等价')]
        for p in selected:
            ids = p['evidence_ids']; key = frozenset(ids)
            if key in seen:
                continue
            seen.add(key)
            # Each old distinct anchor was re-reviewed for revision/conflict, not mapped as merge gold.
            kind = 'supersedes' if key in revisions else 'duplicates' if p.get('expected') == 'equivalent' else 'none'
            pairs.append(dict(id=name+'-p'+str(len(seen)), snapshot=name, dataset='bcs', grain=item['grain'],
                              evidence_ids=ids, expected=kind, note=p['note'],
                              expected_scope='回调字段output改为result，不撤销其他条件' if kind=='supersedes' else ''))
    controls = []
    for name, _, s in synthetic():
        controls.append((name, replace(s, facts=(), relations=())))
    ss = (Source('m1',1,'负责人','负责人确认周三交稿，须附源文件。',''),
          Source('m2',2,'负责人','负责人重申周三交稿，须附源文件。',''),
          Source('m3',3,'负责人','负责人提到周三交稿。',''))
    es = tuple(Evidence('e'+str(i),s.text,'','decision_constraint', (s.event_id,)) for i,s in enumerate(ss,1))
    controls.append(('synthetic-duplicate', Snapshot('duplicate','full','v1',3,3,frozenset(s.event_id for s in ss),ss,es,(),())))
    labels = [('synthetic-correction','e1','e2','conflicts_with','800元已定约束与未获批准的1000元建议相反'),
              ('synthetic-correction','e1','e4','supersedes','800→900元，含税要求不变'),
              ('synthetic-proposal','e1','e2','conflicts_with','必须安全评审与未批准免评审建议相反'),
              ('synthetic-partial','e1','e2','supersedes','仅数量6→8，快递/运费/品质不变'),
              ('synthetic-unresolved','e1','e2','conflicts_with','同一采购额度500与700尚无共识'),
              ('synthetic-duplicate','e1','e2','duplicates','周三交稿且附源文件等价重申'),
              ('synthetic-duplicate','e1','e3','none','短表述缺源文件条件，不能等价替代')]
    for name, s in controls:
        path = output / 'inputs' / (name+'.json'); dump(path, encode(s))
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    for i,(name,a,b,kind,note) in enumerate(labels,1):
        pairs.append(dict(id='control-p'+str(i),snapshot=name,dataset='synthetic',grain='control',evidence_ids=[a,b],
                          expected=kind,note=note,expected_scope=note if kind in {'supersedes','conflicts_with'} else ''))
    reference = dict(schema='evidence-pair-reference-v1',method='人工复核的非盲选对；旧数据与旧结果已见；原子/事项非严格粒度单因子对照。不是全库图金标。真实修订仅一件事，多锚点非独立；真实冲突正例缺失，合成例单列。BCS03两粒度上游不完整排除。',
                     input_sha256=hashes,pairs=pairs)
    dump(output/'reference.json',reference)
    (output/'reference.sha256').write_text(hashlib.sha256((output/'reference.json').read_bytes()).hexdigest()+'\n')
    print('Frozen',len(pairs),'pairs',len(hashes),'snapshots')


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('inputs','old-reference','output'):p.add_argument('--'+k,required=True,type=Path)
    a=p.parse_args();freeze(a.inputs,a.old_reference,a.output)
