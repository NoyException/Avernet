"""Frozen prompt comparisons use synthetic requests only; no model/network calls."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from minutes_worker import writer
from minutes_worker.model import retry
from replay_writer_requests_real import frozen_requests, run_request, verify_parser


class FrozenWriterReplayTests(unittest.TestCase):
    def record(self, user, validation='accepted', stage='writer'):
        return dict(stage=stage, validation=validation,
                    messages=[dict(role='system',content='frozen old system'),
                              dict(role='user',content=user)])

    def test_deduplication_uses_exact_user_bytes_and_keeps_all_baseline_attempts(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            session = root/'BCS-01'
            session.mkdir()
            records = [self.record('{"value":1}', 'rejected'),
                       self.record('{"value":1}'), self.record('{"value": 1}'),
                       self.record('{"value":1}', stage='extraction')]
            for index, record in enumerate(records,1):
                (session/f'call-{index:03d}.json').write_text(json.dumps(record))
            groups = frozen_requests(root)
            self.assertEqual(len(groups),2)
            digest, attempts = groups[0]
            self.assertEqual(digest,hashlib.sha256(b'{"value":1}').hexdigest())
            self.assertEqual([x['record']['validation'] for x in attempts],['rejected','accepted'])
            self.assertNotEqual(groups[0][0],groups[1][0])

    def test_empty_or_extraction_only_baseline_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError,'No frozen'):
                frozen_requests(Path(folder))

    def test_prompt_only_comparison_rejects_changed_writer_parser_code(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder);code = root/'minutes_worker';code.mkdir()
            hashes = {}
            for name in ('writer.py','markdown_units.py','model.py'):
                (code/name).write_text('unchanged')
                hashes[name] = hashlib.sha256(b'unchanged').hexdigest()
            baseline = dict(code_sha256=hashes)
            verify_parser(baseline,root)
            (code/'writer.py').write_text('changed')
            with self.assertRaisesRegex(ValueError,'not a prompt-only'):
                verify_parser(baseline,root)

    def exercise(self, responses):
        user = json.dumps(dict(TAIL_SUPPORT=[],REFERENCE_ONLY=[],
                               NEW_UPDATES=[dict(evidence_id='e1',statement='检查通过。')]),
                          ensure_ascii=False,indent=2)
        baseline = [dict(path='BCS-01/call-002.json',record=self.record(user,'rejected')),
                    dict(path='BCS-01/call-003.json',record=self.record(user))]
        before = json.dumps(baseline,ensure_ascii=False)
        class Script:
            model = 'synthetic-model'
            def __init__(self):
                self.messages = []
            def complete(self,messages):
                self.messages.append(messages)
                return responses[len(self.messages)-1]
        model = Script()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch('replay_writer_requests_real.retry',
                       side_effect=lambda *args: retry(*args,sleep=lambda _:None)):
                result = run_request(model,root,1,hashlib.sha256(user.encode()).hexdigest(),baseline)
            records = [json.loads(p.read_text()) for p in sorted(root.glob('request-001/call-*.json'))]
        self.assertEqual(json.dumps(baseline,ensure_ascii=False),before)
        self.assertTrue(all(m[0].content==writer.SYSTEM and m[1].content==user for m in model.messages))
        self.assertEqual(len(records),result['attempts'])
        return result, records

    def test_only_system_changes_and_success_within_existing_three_attempts_is_recorded(self):
        good = json.dumps(dict(tail_blocks=[dict(markdown='检查通过。',evidence_ids=['e1'])]))
        result, records = self.exercise(['{}','not JSON',good])
        self.assertEqual(result['status'],'accepted')
        self.assertEqual(result['attempts'],3)
        self.assertTrue(result['baseline_success'])
        self.assertFalse(result['baseline_first_pass'])
        self.assertFalse(result['first_pass'])
        self.assertEqual([r['validation'] for r in records],['rejected','rejected','accepted'])

    def test_single_outer_fence_is_normalized_and_accepted(self):
        text = '```json\n{"tail_blocks":[{"markdown":"检查通过。","evidence_ids":["e1"]}]}\n```'
        result, records = self.exercise([text]*3)
        self.assertEqual(result['status'],'accepted')
        self.assertEqual(result['rejected'],0)
        self.assertEqual(result['attempts'],1)
        self.assertEqual(result['transport_errors'],0)
        self.assertEqual([r['validation'] for r in records],['accepted'])

    def test_missing_closing_fence_is_normalized_and_accepted(self):
        text = '```json\n{"tail_blocks":[{"markdown":"检查通过。","evidence_ids":["e1"]}]}'
        result, records = self.exercise([text]*3)
        self.assertEqual(result['status'],'accepted')
        self.assertEqual(result['rejected'],0)
        self.assertEqual(result['attempts'],1)
        self.assertEqual(result['transport_errors'],0)
        self.assertEqual([r['validation'] for r in records],['accepted'])

    def test_prose_around_json_still_fails_after_three_attempts(self):
        good = '{"tail_blocks":[{"markdown":"检查通过。","evidence_ids":["e1"]}]}'
        text = '说明：\n'+good
        result, records = self.exercise([text]*3)
        self.assertEqual(result['status'],'failed_after_three_attempts')
        self.assertEqual(result['rejected'],3)
        self.assertEqual(result['attempts'],3)
        self.assertEqual(result['transport_errors'],0)
        self.assertTrue(all(r['validation_error']=='JSONDecodeError' for r in records))


if __name__ == '__main__':
    unittest.main()
