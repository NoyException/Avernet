import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from minutes_worker import writer
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store, encode
from test_online import KEY, Script, page
from writer_helpers import RollingModel, block, evidence, reply, seed


class WriterRuntimeTests(unittest.TestCase):
    def make(self):
        store = Store(':memory:')
        self.addCleanup(store.db.close)
        return store

    def test_ten_thousand_evidence_advance_without_cumulative_support_growth(self):
        store = self.make()
        seed(store,[evidence(i) for i in range(1,10005)])
        model = RollingModel()
        runtime = Runtime(store,model,sleep=lambda _:None)
        statements = []
        for index in range(5002):
            if index == 5001:
                store.db.set_trace_callback(statements.append)
            self.assertTrue(runtime.step(KEY),store.row(KEY)['status'])
        store.db.set_trace_callback(None)
        # Same bounded hot-path access after ten thousand historical records.
        self.assertLessEqual(len([q for q in statements if q.startswith('SELECT')]),11)
        row = store.row(KEY)
        doc = json.loads(row['document'])
        self.assertEqual(row['written'],10004)
        self.assertEqual(row['rendered'],10004)
        self.assertLessEqual(len(doc['active']),4)
        self.assertLess(len(row['document'].encode()),4096)
        self.assertGreater(doc['fixed_count'],9990)
        self.assertLessEqual(model.max_request_bytes,writer.MESSAGE_BYTES)
        self.assertNotIn('fixed',doc)
        self.assertNotIn('e1',doc['active'])
        calls = model.calls
        store.ingest(page([],after=10004,completed=True))
        self.assertFalse(runtime.step(KEY))
        final = store.response(KEY)
        self.assertEqual(final['status'],'complete')
        self.assertEqual(final['editable_markdown'],'')
        self.assertEqual(final['fixed_markdown'].count('## 事项'),10004)
        self.assertEqual(model.calls,calls)
        self.assertFalse(runtime.step(KEY))
        self.assertEqual(store.response(KEY)['revision'],final['revision'])

    def test_missing_boundary_newlines_are_rendered_committed_and_flushed_without_retry(self):
        store = self.make()
        seed(store,[evidence(1),evidence(2)])
        model = Script([reply(block('第一段。','e1'),block('第二段。','e2'))])
        runtime = Runtime(store,model,sleep=lambda _:None)
        self.assertTrue(runtime.step(KEY))
        self.assertEqual(len(model.calls),1)
        self.assertEqual(store.row(KEY)['written'],2)
        before = store.response(KEY)
        self.assertEqual(before['editable_markdown'],'第一段。\n\n第二段。')
        store.ingest(page([],after=2,completed=True))
        self.assertFalse(runtime.step(KEY))
        after = store.response(KEY)
        self.assertEqual(after['status'],'complete')
        self.assertEqual(after['fixed_markdown'],before['editable_markdown'])
        self.assertEqual(len(model.calls),1)
        self.assertFalse(runtime.step(KEY))
        self.assertEqual(store.response(KEY),after)

    def test_writer_model_call_does_not_hold_a_database_transaction(self):
        store = self.make()
        seed(store,[evidence(1)])
        test = self
        class CheckedModel(RollingModel):
            def complete(self,messages):
                test.assertFalse(store.db.in_transaction)
                return super().complete(messages)
        self.assertTrue(Runtime(store,CheckedModel()).step(KEY))

    def test_very_old_evidence_is_loaded_by_exact_id_not_recent_history(self):
        store = self.make()
        seed(store,[evidence(i) for i in range(1,1503)],written=1501)
        doc = json.loads(store.row(KEY)['document'])
        doc.update(tail_blocks=[block('长期条件800元。\n\n','e1')],active=['e1'])
        with store.db:
            store.db.execute('UPDATE views SET document=? WHERE view_key=?',(encode(doc),KEY))
        model = Script([reply(block('长期条件800元。\n\n','e1'),block('新结果。','e1502'))])
        self.assertTrue(Runtime(store,model).step(KEY))
        payload = json.loads(model.calls[0][1].content)
        self.assertEqual([e['evidence_id'] for e in payload['TAIL_SUPPORT']],['e1'])
        self.assertEqual(store.row(KEY)['written'],1502)

    def test_fixed_archive_is_immutable_when_new_updates_revisit_an_old_matter(self):
        store = self.make()
        seed(store,[evidence(i) for i in range(1,11)])
        runtime = Runtime(store,RollingModel())
        for _ in range(4):
            self.assertTrue(runtime.step(KEY))
        prefix = store.response(KEY)['fixed_markdown']
        self.assertTrue(prefix)
        row = store.row(KEY)
        tail = json.loads(row['document'])['tail_blocks']
        model = Script([reply(*tail,block('后续更正：事项1的金额应为900元。','e9','e10'))])
        self.assertTrue(Runtime(store,model).step(KEY))
        response = store.response(KEY)
        self.assertTrue(response['fixed_markdown'].startswith(prefix))
        self.assertIn('900元',response['editable_markdown'])

    def test_failed_writer_does_not_commit_archive_or_checkpoint_and_can_resume(self):
        store = self.make()
        seed(store,[evidence(i) for i in range(1,9)])
        self.assertTrue(Runtime(store,RollingModel()).step(KEY))
        before = store.row(KEY)
        archive = store.response(KEY)['fixed_markdown']
        model = Script(['BODY:\n旧协议']*3)
        self.assertFalse(Runtime(store,model,sleep=lambda _:None).step(KEY))
        after = store.row(KEY)
        for field in ('document','written','rendered','revision'):
            self.assertEqual(before[field],after[field])
        self.assertEqual(store.response(KEY)['fixed_markdown'],archive)
        self.assertEqual(len(model.calls),3)
        with store.db:
            store.db.execute("UPDATE views SET status='pending' WHERE view_key=?",(KEY,))
        self.assertTrue(Runtime(store,RollingModel()).step(KEY))
        self.assertEqual(store.row(KEY)['written'],4)

    def test_archive_and_tail_checkpoint_roll_back_together_on_write_failure(self):
        store = self.make()
        seed(store,[evidence(i) for i in range(1,7)])
        runtime = Runtime(store,RollingModel())
        for _ in range(2):
            self.assertTrue(runtime.step(KEY))
        before = store.row(KEY)
        archive = store.response(KEY)['fixed_markdown']
        store.db.execute("CREATE TRIGGER fail_checkpoint BEFORE UPDATE OF document ON views BEGIN SELECT RAISE(ABORT,'synthetic write failure'); END")
        store.db.commit()
        self.assertFalse(runtime.step(KEY))
        after = store.row(KEY)
        for field in ('document','written','rendered','revision'):
            self.assertEqual(before[field],after[field])
        self.assertEqual(store.response(KEY)['fixed_markdown'],archive)
        self.assertEqual(after['status'],'retry_wait')

    def test_shared_support_survives_freeze_and_is_released_only_after_last_tail_use(self):
        store = self.make()
        seed(store,[evidence(i) for i in range(1,9)],written=5)
        blocks = [block(f'## 事项{i}\n\n结果{i}。\n\n',f'e{i}') for i in range(1,7)]
        blocks[-1]['evidence_ids'].append('e1')
        row = store.row(KEY)
        doc = json.loads(row['document'])
        doc.update(tail_blocks=blocks[:5],active=writer.support(blocks[:5]))
        with store.db:
            store.db.execute('UPDATE views SET document=? WHERE view_key=?',(encode(doc),KEY))
        self.assertTrue(Runtime(store,Script([reply(*blocks,block('新事项。','e7'))])).step(KEY))
        doc = json.loads(store.row(KEY)['document'])
        self.assertIn('e1',doc['active'])
        self.assertNotIn('e2',doc['active'])
        self.assertTrue(any('e1' in json.loads(r[0]) for r in store.db.execute(
            'SELECT evidence_ids FROM fixed_sections WHERE view_key=?',(KEY,))))
        revised = [block('合并结果，仅保留仍有依据的正文。','e8')]
        self.assertTrue(Runtime(store,Script([reply(*revised)])).step(KEY))
        self.assertEqual(json.loads(store.row(KEY)['document'])['active'],['e8'])

    def test_archive_insert_and_final_flush_failures_never_report_success(self):
        for during_flush in (False,True):
            with self.subTest(flush=during_flush):
                store = self.make()
                count = 4 if during_flush else 6
                seed(store,[evidence(i) for i in range(1,count+1)])
                runtime = Runtime(store,RollingModel())
                for _ in range(2):
                    self.assertTrue(runtime.step(KEY))
                if during_flush:
                    store.ingest(page([],after=count,completed=True))
                before = store.row(KEY)
                archive = store.response(KEY)['fixed_markdown']
                with store.db:
                    store.db.execute("CREATE TRIGGER fail_archive BEFORE INSERT ON fixed_sections BEGIN SELECT RAISE(ABORT,'synthetic archive failure'); END")
                self.assertFalse(runtime.step(KEY))
                after = store.row(KEY)
                for field in ('document','written','extracted','rendered','revision'):
                    self.assertEqual(before[field],after[field])
                self.assertEqual(store.response(KEY)['fixed_markdown'],archive)
                self.assertEqual(after['status'],'retry_wait')

    def test_restart_retains_archive_and_resumes_only_pending_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder)/'state.sqlite')
            store = Store(path)
            seed(store,[evidence(i) for i in range(1,9)])
            runtime = Runtime(store,RollingModel())
            for _ in range(3):
                self.assertTrue(runtime.step(KEY))
            before = store.response(KEY)
            store.db.close()
            store = Store(path)
            try:
                self.assertEqual(store.response(KEY),before)
                model = RollingModel()
                self.assertTrue(Runtime(store,model).step(KEY))
                self.assertEqual(store.row(KEY)['written'],8)
                self.assertEqual(model.calls,1)
                self.assertTrue(store.response(KEY)['fixed_markdown'].startswith(before['fixed_markdown']))
            finally:
                store.db.close()

    def test_schema2_is_rejected_without_migration_or_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder)/'old.sqlite')
            with sqlite3.connect(path) as db:
                db.execute('CREATE TABLE retained(value TEXT)')
                db.execute("INSERT INTO retained VALUES('keep')")
                db.execute('PRAGMA user_version=2')
            with self.assertRaisesRegex(ValueError,'new state database'):
                Store(path)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],2)
                self.assertEqual(db.execute('SELECT value FROM retained').fetchone()[0],'keep')
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='fixed_sections'").fetchone())


if __name__ == '__main__':
    unittest.main()
