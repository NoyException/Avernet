"""Loopback-only authenticated Worker API; two bounded background processors."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
from .model import Model
from .runtime import Runtime
from .store import Store


class Worker:
    def __init__(self,store,model):
        self.store,self.runtime = store,Runtime(store,model)
        self.pool = ThreadPoolExecutor(max_workers=2,thread_name_prefix='minutes')
        self.lock,self.running = threading.Lock(),set()
        self.stopping = threading.Event()

    def wake(self,key):
        with self.lock:
            if key in self.running:
                return
            if len(self.running) >= 16:
                raise ValueError('Worker capacity exceeded')
            self.running.add(key)
        def work():
            try:
                while not self.stopping.is_set() and self.runtime.step(key):
                    pass
            finally:
                with self.lock:
                    self.running.discard(key)
        self.pool.submit(work)

    def recover(self):
        with self.store.lock:
            keys = [r[0] for r in self.store.db.execute("SELECT view_key FROM views v WHERE status NOT LIKE 'failed%' AND (observed>extracted OR EXISTS (SELECT 1 FROM evidence e WHERE e.view_key=v.view_key AND e.ordinal>v.written) OR (completed=1 AND status!='complete')) LIMIT 16")]
        for key in keys:
            self.wake(key)


def handler(worker,token):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass  # URLs, source IDs and auth headers do not belong in access logs.

        def reply(self,status,value):
            data = json.dumps(value,ensure_ascii=False).encode()
            self.send_response(status)
            self.send_header('Content-Type','application/json; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('Content-Length',str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def authorized(self):
            return hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+token)

        def do_GET(self):
            if not self.authorized():
                self.reply(401,dict(error='unauthorized'));return
            key = self.path.removeprefix('/views/')
            if not self.path.startswith('/views/') or len(key)!=64 or any(c not in '0123456789abcdef' for c in key):
                self.reply(404,dict(error='not_found'));return
            self.reply(200,worker.store.response(key))

        def do_POST(self):
            if not self.authorized():
                self.reply(401,dict(error='unauthorized'));return
            try:
                length = int(self.headers.get('Content-Length','0'))
                if self.path not in ('/ingest','/retry') or not 0 < length <= 786432:
                    raise ValueError('Invalid request')
                page = json.loads(self.rfile.read(length))
                if self.path == '/retry':
                    key = page['view_key']
                    if not isinstance(key,str) or len(key)!=64 or any(c not in '0123456789abcdef' for c in key):
                        raise ValueError('Invalid key')
                    with worker.store.lock,worker.store.db:
                        worker.store.db.execute("UPDATE views SET status='pending' WHERE view_key=? AND status LIKE 'failed%'",(key,))
                else:
                    worker.store.ingest(page)
                worker.wake(page['view_key'])
            except (ValueError,KeyError,TypeError):
                self.reply(400,dict(error='invalid_source_page'));return
            except Exception:
                self.reply(500,dict(error='persistence_or_worker_failed'));return
            self.reply(202,dict(accepted=True))
    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--db',required=True)
    parser.add_argument('--port',type=int,required=True)
    parser.add_argument('--env-file')
    args = parser.parse_args()
    if args.env_file:
        from pathlib import Path
        for line in Path(args.env_file).read_text().splitlines():
            key,sep,value = line.strip().removeprefix('export ').partition('=')
            if sep and key in {'OPENCLAW_OPENAI_BASE_URL','OPENCLAW_OPENAI_API_KEY','OPENCLAW_OPENAI_MODEL_ID'}:
                os.environ.setdefault(key,value.strip().strip('"').strip("'"))
    token = os.environ.get('BCS_MINUTES_WORKER_TOKEN','')
    if len(token)<24:
        raise ValueError('Configure a random BCS_MINUTES_WORKER_TOKEN of at least 24 characters')
    os.umask(0o077)  # New SQLite/WAL files contain private, authorized source text.
    worker = Worker(Store(args.db),Model.from_env())
    server = ThreadingHTTPServer(('127.0.0.1',args.port),handler(worker,token))
    worker.recover()
    try:
        server.serve_forever()
    finally:
        worker.stopping.set()
        server.server_close()
        worker.pool.shutdown(wait=True)

if __name__ == '__main__':
    main()
