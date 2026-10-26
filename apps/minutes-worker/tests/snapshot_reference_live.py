"""Read-only test-data capture; not a production Worker dependency or ingestion path.

Only a caller-selected isolated Session is read. Tool/system/run_reply bodies
are redacted. Replaying all physical positions preserves original source order.
"""
import argparse
import json
import os
from pathlib import Path
import sqlite3


def snapshot(args):
    os.umask(0o077)
    db=sqlite3.connect('file:'+str(Path(args.db).resolve())+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    session=db.execute('SELECT env,participants,participant_join_seq FROM bcs_group_sessions WHERE session_id=?',
                       (args.session,)).fetchone()
    if not session:raise ValueError('Unknown isolated Session')
    records=db.execute('SELECT * FROM bcs_messages WHERE session_id=? AND env=? ORDER BY session_seq LIMIT 2001',
                       (args.session,session['env'])).fetchall()
    if len(records)>2000:raise ValueError('Capture exceeds test capacity')
    messages=[]; originals=[]
    for expected,row in enumerate(records,1):
        if row['session_seq']!=expected:raise ValueError('Physical sequence gap; do not renumber real data')
        # Current live probe uses ManagerWorker only. Do not guess another strategy.
        if row['visibility_domain']!='manager_worker':raise ValueError('Unexpected source domain')
        if row['status']!='normal':raise ValueError('Non-normal source cannot be normalized into a replay')
        kind=row['audience_kind']
        audience=None if kind is None else dict(kind=kind)
        if kind=='directed':audience['actor_ids']=json.loads(row['audience_actor_ids_json'])
        business=row['sender_type'] in ('human','bot') and row['message_type']=='chat'
        messages.append(dict(group_id=row['group_id'],session_id=row['session_id'],sender_id=row['sender_id'],
            sender_type=row['sender_type'],message_type=row['message_type'],
            content=json.loads(row['content']) if business else dict(text=''),
            client_msg_id=row['client_msg_id'],owner_bot_id=row['owner_bot_id'],
            visibility_domain=row['visibility_domain'],audience=audience,created_at=row['created_at'],run_id=row['run_id']))
        originals.append(dict(event_id=row['message_id'],seq=expected,business=business))
    value=dict(session_id=args.session,strategy='manager_worker',participants=json.loads(session['participants']),
               participant_join_seq=json.loads(session['participant_join_seq'] or '{}'),
               messages=messages,originals=originals,
               note='Real Bot messages. Replay regenerates internal IDs; physical positions/bodies/permissions are unchanged. MW has no Chat join-window restriction.')
    Path(args.output).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
    db.close()
    print('Captured positions',len(messages),'business bodies',sum(e['business'] for e in originals),'participants',len(value['participants']))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--db',required=True);p.add_argument('--session',required=True);p.add_argument('--output',required=True)
    snapshot(p.parse_args())
