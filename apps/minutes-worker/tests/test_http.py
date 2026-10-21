import json
from http.server import ThreadingHTTPServer
import threading
import unittest
import urllib.request
import urllib.error
from minutes_worker.server import Worker,handler
from minutes_worker.store import Store

class EmptyModel:
    def complete(self,messages):return '{"evidences":[]}'

class HttpTests(unittest.TestCase):
    def test_authenticated_ingestion_is_persisted_and_background_processed(self):
        worker=Worker(Store(':memory:'),EmptyModel())
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(worker,'test-only-worker-token-with-enough-length'))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        key='c'*64
        try:
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(base+'/views/'+key)
            self.assertEqual(error.exception.code,401)
            headers={'Authorization':'Bearer test-only-worker-token-with-enough-length','Content-Type':'application/json'}
            page=dict(view_key=key,session_id='s',after_seq=0,scanned_through_seq=3,head_seq=3,completed=False,events=[])
            request=urllib.request.Request(base+'/ingest',json.dumps(page).encode(),headers)
            with urllib.request.urlopen(request) as response:self.assertEqual(response.status,202)
            worker.pool.shutdown(wait=True)
            with urllib.request.urlopen(urllib.request.Request(base+'/views/'+key,headers=headers)) as response:
                value=json.load(response)
            self.assertEqual(value['observed_through_seq'],3)
            self.assertEqual(value['rendered_through_seq'],3)
            self.assertEqual(value['evidence_count'],0)
        finally:
            worker.stopping.set();server.shutdown();server.server_close();thread.join()
