import json
import unittest
from unittest.mock import patch
from minutes_worker import writer
from minutes_worker.errors import CapacityError
from minutes_worker.model import Model, retry
from minutes_worker.prompts import Message
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store, encode
from test_online import KEY, Script
from writer_helpers import RollingModel, block, evidence, seed


class WriterBudgetTests(unittest.TestCase):
    def make(self, items, written=0):
        store = Store(':memory:')
        self.addCleanup(store.db.close)
        seed(store,items,written)
        return store

    def test_two_updates_reduce_to_one_complete_record_in_source_order(self):
        items = [evidence(1,detail='条款甲'*500),evidence(2,detail='条款乙'*500)]
        store = self.make(items)
        row = store.row(KEY)
        one = writer.message_bytes(writer.messages(KEY,row,json.loads(row['document']),items[:1],[],[],[]))
        with patch.object(writer,'MESSAGE_BYTES',one+10):
            _, selected, _, request = writer.prepare(store,KEY,row,items)
            self.assertEqual(selected,items[:1])
            self.assertEqual(json.loads(request[1].content)['NEW_UPDATES'],items[:1])
            model = RollingModel()
            self.assertTrue(Runtime(store,model).step(KEY))
            self.assertEqual(store.row(KEY)['written'],1)
        self.assertTrue(Runtime(store,RollingModel()).step(KEY))
        self.assertEqual(store.row(KEY)['written'],2)

    def test_mandatory_capacity_failure_is_explicit_without_call_or_progress(self):
        store = self.make([evidence(1)])
        model = Script([])
        before = store.row(KEY)
        with patch.object(writer,'MESSAGE_BYTES',100):
            self.assertFalse(Runtime(store,model).step(KEY))
        row = store.row(KEY)
        self.assertEqual(len(model.calls),0)
        self.assertEqual(row['status'],'failed_writer_capacity')
        for field in ('written','rendered','document','revision'):
            self.assertEqual(row[field],before[field])

    def test_large_required_evidence_is_rejected_before_body_reads(self):
        store = self.make([evidence(1,detail='必要条件'*2000),evidence(2)],written=1)
        doc = json.loads(store.row(KEY)['document'])
        doc.update(tail_blocks=[block('既有条件。\n\n','e1')],active=['e1'])
        store.db.execute('UPDATE views SET document=? WHERE view_key=?',(encode(doc),KEY))
        store.db.commit()
        statements = []
        store.db.set_trace_callback(statements.append)
        model = Script([])
        row = store.row(KEY)
        size = writer.message_bytes(writer.messages(KEY,row,doc,[evidence(2)],[],[],[]))
        with patch.object(writer,'MESSAGE_BYTES',size+1024):
            self.assertFalse(Runtime(store,model).step(KEY))
        self.assertFalse(any(q.startswith('SELECT data FROM evidence WHERE view_key=') and ' IN (' in q for q in statements))
        self.assertEqual(store.row(KEY)['status'],'failed_writer_capacity')
        self.assertEqual(store.row(KEY)['written'],1)
        self.assertEqual(len(model.calls),0)

    def test_optional_archive_can_be_omitted_without_dropping_required_inputs(self):
        store = self.make([evidence(i) for i in range(1,11)])
        runtime = Runtime(store,RollingModel())
        for _ in range(4):
            self.assertTrue(runtime.step(KEY))
        row = store.row(KEY)
        doc = json.loads(row['document'])
        updates = store.evidence(KEY,row['written'],2)
        active = store.evidence_by_ids(KEY,doc['active'],row['written'],writer.MESSAGE_BYTES)
        mandatory = writer.message_bytes(writer.messages(KEY,row,doc,updates,active,[],[]))
        with patch.object(writer,'MESSAGE_BYTES',mandatory):
            _, selected, provided, request = writer.prepare(store,KEY,row,updates)
        payload = json.loads(request[1].content)
        self.assertEqual(selected,updates)
        self.assertEqual(payload['TAIL_SUPPORT'],active)
        self.assertEqual(payload['READ_ONLY_WINDOW'],[])
        self.assertEqual(payload['REFERENCE_ONLY'],[])
        self.assertEqual(payload['ARCHIVE']['omitted_blocks'],doc['fixed_count'])
        self.assertEqual({e['evidence_id'] for e in provided},{e['evidence_id'] for e in active+updates})

    def test_optional_window_includes_complete_basis_and_only_current_view(self):
        store = self.make([evidence(i) for i in range(1,11)])
        runtime = Runtime(store,RollingModel())
        for _ in range(4):
            self.assertTrue(runtime.step(KEY))
        row = store.row(KEY)
        with store.db:
            store.db.execute('INSERT INTO fixed_sections VALUES(?,?,?,?,?,?)',
                             ('b'*64,1,'foreign private text','["foreign"]',20,1))
        _, _, provided, request = writer.prepare(store,KEY,row,store.evidence(KEY,row['written'],2))
        payload = json.loads(request[1].content)
        self.assertTrue(payload['READ_ONLY_WINDOW'])
        self.assertTrue(payload['REFERENCE_ONLY'])
        supplied = {e['evidence_id'] for e in provided}
        self.assertTrue(set(writer.support(payload['READ_ONLY_WINDOW'])) <= supplied)
        self.assertNotIn('foreign',request[1].content)

    def test_json_escaping_and_unicode_count_against_serialized_budget(self):
        for text in ('中'*36000, '\x00'*20000, '"\\'*20000):
            with self.subTest(kind=text[:1]):
                store = self.make([evidence(1,detail=text)])
                model = Script([])
                self.assertFalse(Runtime(store,model).step(KEY))
                self.assertEqual(len(model.calls),0)
                self.assertEqual(store.row(KEY)['status'],'failed_writer_capacity')

    def test_archive_query_count_is_bounded_and_uses_indexed_bulk_reads(self):
        store = self.make([evidence(i) for i in range(1,201)])
        runtime = Runtime(store,RollingModel())
        for _ in range(99):
            self.assertTrue(runtime.step(KEY))
        statements = []
        store.db.set_trace_callback(statements.append)
        self.assertTrue(runtime.step(KEY))
        reads = [q for q in statements if q.startswith('SELECT')]
        self.assertLessEqual(len(reads),10)
        self.assertFalse(any('OFFSET' in q or 'LIMIT 1001' in q for q in reads))
        self.assertTrue(any('SELECT ordinal,utf8_bytes,basis_bytes' in q and 'LIMIT 64' in q for q in reads))
        for query in reads:
            if 'FROM evidence' in query and ' IN (' in query:
                plans = store.db.execute('EXPLAIN QUERY PLAN '+query).fetchall()
                self.assertTrue(all('evidence_id=?' in r['detail'] for r in plans))

    def test_support_uses_chunked_exact_id_queries_not_per_id_or_history_scans(self):
        store = self.make([evidence(i) for i in range(1,401)],written=400)
        ids = [f'e{i}' for i in range(1,261)]
        statements = []
        store.db.set_trace_callback(statements.append)
        result = store.evidence_by_ids(KEY,ids,400,writer.MESSAGE_BYTES)
        queries = [q for q in statements if q.startswith('SELECT')]
        self.assertEqual([e['evidence_id'] for e in result],ids)
        self.assertEqual(len(queries),6)  # Three metadata chunks, then three body chunks.
        for query in queries:
            plans = store.db.execute('EXPLAIN QUERY PLAN '+query).fetchall()
            self.assertTrue(all('evidence_id=?' in r['detail'] for r in plans))

    def test_giant_single_tail_unit_fails_without_splitting_or_early_freezing(self):
        store = self.make([evidence(1),evidence(2)],written=1)
        row = store.row(KEY)
        doc = json.loads(row['document'])
        doc.update(tail_blocks=[block('| A | 值 |\n|---|---|\n'+'| A | 条件 |\n'*10000,'e1')],active=['e1'])
        with store.db:
            store.db.execute('UPDATE views SET document=? WHERE view_key=?',(encode(doc),KEY))
        before = store.row(KEY)
        model = Script([])
        self.assertFalse(Runtime(store,model).step(KEY))
        after = store.row(KEY)
        self.assertEqual(len(model.calls),0)
        self.assertEqual(after['status'],'failed_writer_capacity')
        for field in ('document','written','rendered','revision'):
            self.assertEqual(after[field],before[field])
        self.assertEqual(store.response(KEY)['fixed_markdown'],'')

    def test_foreign_and_future_support_is_not_resolved(self):
        store = self.make([evidence(1),evidence(2)])
        with self.assertRaises(ValueError):
            store.evidence_by_ids(KEY,['e2'],1,writer.MESSAGE_BYTES)
        with self.assertRaises(ValueError):
            store.evidence_by_ids('b'*64,['e1'],2,writer.MESSAGE_BYTES)

    def test_real_model_envelope_is_checked_before_network_and_not_retried(self):
        model = Model('http://127.0.0.1:1','synthetic-key','synthetic-model')
        messages = [Message('user','中'*50000)]
        with patch('urllib.request.build_opener') as opener, patch.object(model,'complete',wraps=model.complete) as complete:
            with self.assertRaises(CapacityError):
                retry(model,messages,lambda text:text,sleep=lambda _:None)
        self.assertEqual(complete.call_count,1)
        opener.assert_not_called()

    def test_model_envelope_capacity_has_writer_specific_failed_state(self):
        store = self.make([evidence(1)])
        model = Model('http://127.0.0.1:1','synthetic-key','x'*140000)
        with patch('urllib.request.build_opener') as opener:
            self.assertFalse(Runtime(store,model).step(KEY))
        opener.assert_not_called()
        self.assertEqual(store.row(KEY)['status'],'failed_writer_capacity')
        self.assertEqual(store.row(KEY)['written'],0)


if __name__ == '__main__':
    unittest.main()
