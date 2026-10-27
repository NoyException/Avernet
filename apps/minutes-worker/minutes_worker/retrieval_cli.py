"""Search host-prepared authorized history; not a remote Bot tool."""
import argparse
import json
from pathlib import Path
from .retrieval import retrieve
from .retrieval_io import decode
from .retrieval_models import Budget


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--snapshot',required=True,help='Host-prepared minutes-evidence-v2 JSON')
    p.add_argument('--query',required=True)
    p.add_argument('--max-chars',type=int,default=3000)
    args=p.parse_args()
    try:
        raw=Path(args.snapshot).read_bytes()
        if len(raw)>8*1024*1024:raise ValueError('Snapshot exceeds 8 MiB')
        result=retrieve(decode(json.loads(raw)),args.query,Budget(args.max_chars))
        print(json.dumps(result.payload(),ensure_ascii=False,indent=2))
        return 0 if result.status in ('ok','empty') else 2
    except (OSError,ValueError,TypeError,KeyError):
        print(json.dumps(dict(status='failed',error='Invalid or unreadable trusted snapshot/request')))
        return 1


if __name__=='__main__':raise SystemExit(main())
