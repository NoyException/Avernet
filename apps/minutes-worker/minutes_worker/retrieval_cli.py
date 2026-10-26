"""Offline host simulator; not a public BCS endpoint or deployed Bot tool."""
import argparse
import json
from pathlib import Path
from .retrieval import RetrievalTurn
from .retrieval_io import decode
from .retrieval_models import Budget


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--snapshot',required=True,help='Trusted host-prepared retrieval-snapshot-v1 JSON')
    p.add_argument('--query',required=True)
    p.add_argument('--mode',choices=('automatic','tool'),default='tool')
    p.add_argument('--max-chars',type=int,default=3000)
    count=p.add_mutually_exclusive_group()
    count.add_argument('--max-groups',type=int,default=5)
    count.add_argument('--no-group-limit',action='store_true')
    args=p.parse_args()
    try:
        raw=Path(args.snapshot).read_bytes()
        if len(raw)>8*1024*1024:raise ValueError('Snapshot exceeds 8 MiB')
        turn=RetrievalTurn(decode(json.loads(raw)),Budget(max_chars=args.max_chars,max_groups=None if args.no_group_limit else args.max_groups))
        result=turn.automatic(args.query) if args.mode=='automatic' else turn.search_history(args.query)
        print(json.dumps(result.payload(),ensure_ascii=False,indent=2))
        return 0 if result.status in ('ok','empty') else 2
    except (OSError,ValueError,TypeError,KeyError):
        print(json.dumps(dict(status='failed',error='Invalid or unreadable trusted snapshot/request')))
        return 1


if __name__=='__main__':raise SystemExit(main())
