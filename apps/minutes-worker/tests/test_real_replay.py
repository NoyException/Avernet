"""Replay tooling uses synthetic inputs/config only; these tests never call a model."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from replay_selected_real import Audit, convert, erasure, load_model, replay
from minutes_worker.prompts import Message
from minutes_worker import reference


class RealReplayToolTests(unittest.TestCase):
    def fixture(self, rows):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        (root/'rows.json').write_text(json.dumps(rows,ensure_ascii=False))
        entry = dict(env='test',session_id='s',json_file='rows.json',
                     raw_record_count=len(rows),dialogue_turn_count=1)
        return root, entry

    def row(self, **changes):
        return dict(env='test',session_id='s',message_id='m1',session_seq='7',
                    status='normal',message_type='chat',sender_type='human',sender_id='h1',
                    content=json.dumps({'text':'请检查','mentions':['b1']},ensure_ascii=False),
                    audience_kind='',audience_actor_ids_json='',created_at='1790000000000') | changes

    def test_conversion_preserves_structured_content_and_filters_non_dialogue(self):
        row = self.row()
        root, entry = self.fixture([row,self.row(message_id='tool',message_type='tool_call')])
        events, digest = convert(root,entry,True)
        self.assertEqual(len(events),1)
        self.assertEqual(events[0]['seq'],1)
        self.assertEqual(events[0]['event_id'],'m1')
        self.assertEqual(json.loads(events[0]['text']),{'text':'请检查','mentions':['b1']})
        self.assertEqual(len(digest),64)

    def test_unknown_audience_requires_explicit_assumption_and_explicit_audience_is_not_widened(self):
        root, entry = self.fixture([self.row()])
        with self.assertRaisesRegex(ValueError,'assumption'):
            convert(root,entry,False)
        root, entry = self.fixture([self.row(audience_kind='directed')])
        with self.assertRaisesRegex(ValueError,'Unexpected audience'):
            convert(root,entry,True)

    def test_conflicting_copies_fail_before_model_io(self):
        root, entry = self.fixture([self.row(),self.row(content='different')])
        with self.assertRaisesRegex(ValueError,'Conflicting delivery'):
            convert(root,entry,True)

    def test_config_is_loaded_internally_without_stdout_or_arbitrary_environment_fields(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ,{},clear=True):
            path = Path(folder)/'test.env'
            path.write_text('OPENCLAW_OPENAI_BASE_URL=http://127.0.0.1:1\n'
                            'OPENCLAW_OPENAI_API_KEY=test-token\n'
                            'OPENCLAW_OPENAI_MODEL_ID=synthetic-model\n'
                            'UNRELATED_VARIABLE=must-not-load\n')
            output = io.StringIO()
            with redirect_stdout(output):
                model = load_model(path)
            self.assertEqual(output.getvalue(),'')
            self.assertEqual(model.api_key,'test-token')
            self.assertNotIn('UNRELATED_VARIABLE',os.environ)

    def test_bounded_replay_reports_retry_wait_without_claiming_flush_or_completion(self):
        from minutes_worker.runtime import Runtime
        from test_online import Script, event
        model = Script(['bad'] * 3); model.model = 'synthetic-model'
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()), \
                patch('replay_selected_real.Runtime', side_effect=lambda s,m: Runtime(s,m,sleep=lambda _:None)), \
                self.assertLogs('minutes_worker.recovery',level='ERROR'):
            result = replay(model,Path(folder),'synthetic',dict(env='test',session_id='s'),[event(i) for i in range(1,7)])
        self.assertEqual(result['status'],'retry_wait')
        self.assertEqual((result['observed'],result['extracted'],result['rendered']),(5,0,0))
        self.assertIsNone(result['flush_calls'])
        self.assertEqual(len(model.calls),3)

    def run_recovery_probe(self, replies, limit):
        from minutes_worker.runtime import Runtime
        from test_online import Script, event
        model = Script(replies); model.model = 'synthetic-model'
        clock, waits = [1000.0], []
        def sleep(delay):
            waits.append(delay)
            clock[0] += delay
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()), \
                patch('replay_selected_real.Runtime', side_effect=lambda s,m: Runtime(s,m,sleep=lambda _:None,clock=lambda:clock[0])), \
                patch('replay_selected_real.time.time', side_effect=lambda:clock[0]), \
                patch('replay_selected_real.time.sleep', side_effect=sleep), \
                self.assertLogs('minutes_worker.recovery',level='ERROR'):
            root = Path(folder)
            result = replay(model,root,'synthetic',dict(env='test',session_id='s'),
                            [event(i) for i in range(1,7)],limit)
            trace = json.loads((root/'synthetic/recovery.json').read_text())
            import sqlite3
            with sqlite3.connect(root/'synthetic/state.sqlite') as db:
                retry = db.execute('SELECT attempts,next_retry_at FROM retry_state').fetchall()
                queued = db.execute('SELECT COUNT(*) FROM work_queue').fetchone()[0]
        return result, trace, waits, retry, queued

    def test_opt_in_recovery_waits_for_durable_backoff_then_commits_and_completes(self):
        result, trace, waits, retry, queued = self.run_recovery_probe(
            ['bad'] * 6 + ['{"evidences":[]}', '{"evidences":[]}'], 2)
        self.assertEqual(waits,[5,10])
        self.assertEqual([r['stage_committed'] for r in trace],[False,True])
        self.assertEqual(trace[0]['checkpoint_before'],trace[0]['checkpoint_after'])
        self.assertEqual((result['status'],result['extracted'],result['rendered']),('complete',6,6))
        self.assertEqual(result['recovery_rounds'],2)
        self.assertEqual(result['recovery_commits'],1)
        self.assertEqual(result['calls'],8)
        self.assertEqual(result['flush_calls'],0)
        self.assertIsNone(result['stop_reason'])
        self.assertEqual(retry,[])
        self.assertEqual(queued,0)

    def test_opt_in_recovery_limit_preserves_due_retry_and_queue_without_fake_success(self):
        result, trace, waits, retry, queued = self.run_recovery_probe(['bad'] * 6,1)
        self.assertEqual(waits,[5])
        self.assertEqual(result['status'],'retry_wait')
        self.assertEqual(result['stop_reason'],'recovery_limit')
        self.assertEqual((result['extracted'],result['rendered']),(0,0))
        self.assertEqual(result['calls'],6)
        self.assertIsNone(result['flush_calls'])
        self.assertFalse(trace[0]['stage_committed'])
        self.assertEqual(retry,[(2,1015.0)])
        self.assertEqual(queued,1)

    def test_audit_does_not_copy_secret_or_stringify_provider_errors(self):
        class FailingModel:
            model = 'synthetic-model'
            api_key = 'test-token'
            def complete(self,messages):
                raise RuntimeError('test-token http://private.invalid')
        with tempfile.TemporaryDirectory() as folder:
            audit = Audit(FailingModel(),Path(folder))
            with self.assertRaises(RuntimeError):
                audit.complete([Message('system',reference.SYSTEM),Message('user','synthetic input')])
            record = (Path(folder)/'call-001.json').read_text()
            self.assertNotIn('test-token',record)
            self.assertNotIn('private.invalid',record)
            self.assertIn('RuntimeError',record)

    def test_incremental_erasure_uses_character_longest_common_prefix(self):
        self.assertEqual(erasure('已有','已有新增'),0)
        self.assertEqual(erasure('已有内容','已有修改'),2)


if __name__ == '__main__':
    unittest.main()
