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
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(worker,'test-token'))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        key='c'*64
        try:
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(base+'/views/'+key)
            self.assertEqual(error.exception.code,401)
            test_token='test-token'
            headers={'Authorization':'Bearer '+test_token,'Content-Type':'application/json'}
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

    def test_source_mapped_human_writer_preserves_http_fields_and_zero_call_flush(self):
        import time
        from test_online import KEY, Script, event, extraction, page, writing
        model=Script([extraction(),writing('## 预算\n\n预算5元。')])
        worker=Worker(Store(':memory:'),model)
        test_token='test-token'
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(worker,test_token))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        headers={'Authorization':'Bearer '+test_token,'Content-Type':'application/json'}
        def post(value):
            with urllib.request.urlopen(urllib.request.Request(base+'/ingest',json.dumps(value).encode(),headers)) as response:
                self.assertEqual(response.status,202)
        def read_until(expected):
            for _ in range(100):
                with urllib.request.urlopen(urllib.request.Request(base+'/views/'+KEY,headers=headers)) as response:
                    result=json.load(response)
                if result['status']==expected:return result
                time.sleep(.01)
            self.fail('Human minutes did not reach '+expected)
        try:
            post(page([event(1)]))
            live=read_until('live')
            self.assertIn('5元',live['editable_markdown'])
            self.assertEqual(live['fixed_markdown'],'')
            post(page([],after=1,completed=True))
            final=read_until('complete')
            self.assertEqual(final['fixed_markdown'],live['editable_markdown'])
            self.assertEqual(final['editable_markdown'],'')
            self.assertEqual(final['rendered_through_seq'],1)
            self.assertEqual(set(final),set(live))
            self.assertEqual(len(model.calls),2)
        finally:
            worker.stopping.set();server.shutdown();server.server_close();thread.join();worker.pool.shutdown(wait=True)
            worker.store.db.close()


class BriefHttpTests(unittest.TestCase):
    def test_brief_job_and_source_ingest_complete_without_writer(self):
        import time
        from test_online import Script, extraction, event, page, KEY
        from test_brief import answer
        worker=Worker(Store(':memory:'),Script([extraction(),answer()]))
        test_token='test-token'
        server=ThreadingHTTPServer(('127.0.0.1',0),handler(worker,test_token))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}'
        headers={'Authorization':'Bearer '+test_token,'Content-Type':'application/json'}
        def post(path,value):
            with urllib.request.urlopen(urllib.request.Request(base+path,json.dumps(value).encode(),headers)) as response:
                self.assertEqual(response.status,202)
        try:
            post('/brief',dict(view_key=KEY,bot_id='new-bot',cutoff_seq=1))
            post('/ingest',page([event(1)],completed=True))
            for _ in range(100):
                with urllib.request.urlopen(urllib.request.Request(base+'/brief/'+KEY,headers=headers)) as response:
                    value=json.load(response)
                if value['status']=='ready':break
                time.sleep(.01)
            self.assertEqual(value['status'],'ready')
            self.assertIn('5元',value['markdown'])
            self.assertEqual(worker.store.row(KEY)['written'],0)
        finally:
            worker.stopping.set();server.shutdown();server.server_close();thread.join();worker.pool.shutdown(wait=True)
            worker.store.db.close()

    def test_ingest_wake_during_processor_exit_is_not_lost(self):
        worker=Worker(Store(':memory:'),EmptyModel())
        entered,release=threading.Event(),threading.Event()
        calls=[]
        class PausedRuntime:
            def step(self,key):
                calls.append(key)
                if len(calls)==1:
                    entered.set();release.wait(2)
                return False
        worker.runtime=PausedRuntime()
        try:
            worker.wake('key');self.assertTrue(entered.wait(2))
            worker.wake('key');release.set();worker.pool.shutdown(wait=True)
            self.assertEqual(len(calls),2)
        finally:
            worker.stopping.set();worker.store.db.close()
