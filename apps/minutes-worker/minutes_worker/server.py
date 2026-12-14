"""Loopback-only authenticated Worker API; two bounded background processors."""
import argparse
import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from .model import Model
from .processor import Worker
from .store import Store
from . import brief

LOGGER = logging.getLogger(__name__)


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
            try:
                self.read_authorized()
            except Exception as error:
                LOGGER.error('minutes_request_failed operation=get error_type=%s',type(error).__name__)
                self.reply(500,dict(error='persistence_or_worker_failed'))

        def read_authorized(self):
            if self.path.startswith('/brief/'):
                key = self.path[len('/brief/'):]
                try:
                    brief.validate_key(key)
                except ValueError:
                    self.reply(400,dict(error='invalid_key'));return
                self.reply(200,brief.read(worker.store,key));return
            key = self.path.removeprefix('/views/')
            if not self.path.startswith('/views/') or len(key)!=64 or any(c not in '0123456789abcdef' for c in key):
                self.reply(404,dict(error='not_found'));return
            self.reply(200,worker.store.response(key))

        def do_POST(self):
            if not self.authorized():
                self.reply(401,dict(error='unauthorized'));return
            try:
                length = int(self.headers.get('Content-Length','0'))
                if self.path not in ('/ingest','/retry','/brief') or not 0 < length <= 786432:
                    raise ValueError('Invalid request')
                page = json.loads(self.rfile.read(length))
                if self.path == '/brief':
                    brief.prepare(worker.store,page)
                elif self.path == '/retry':
                    key = page['view_key']
                    if not isinstance(key,str) or len(key)!=64 or any(c not in '0123456789abcdef' for c in key):
                        raise ValueError('Invalid key')
                    worker.retry(key)
                else:
                    worker.store.ingest(page)
                if self.path != '/retry':
                    worker.wake(page['view_key'])
            except (ValueError,KeyError,TypeError):
                self.reply(400,dict(error='invalid_source_page'));return
            except Exception as error:
                operation = self.path if self.path in ('/ingest','/retry','/brief') else 'unknown'
                LOGGER.error('minutes_request_failed operation=%s error_type=%s',operation,type(error).__name__)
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
    token_name = 'BCS_MINUTES_WORKER_TOKEN'
    token = os.environ.get(token_name,'')
    if len(token)<24:
        raise ValueError('Configure a random BCS_MINUTES_WORKER_TOKEN of at least 24 characters')
    os.umask(0o077)  # New SQLite/WAL files contain private, authorized source text.
    worker = Worker(Store(args.db),Model.from_env())
    server = ThreadingHTTPServer(('127.0.0.1',args.port),handler(worker,token))
    worker.start()
    try:
        server.serve_forever()
    finally:
        server.server_close()
        worker.close()

if __name__ == '__main__':
    main()
