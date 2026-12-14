"""Frozen extraction tools use current validation and finite protocol retries."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from minutes_worker import reference
from minutes_worker.model import retry
from replay_extraction_requests_real import frozen_requests, roles, run_request, validation
from test_extraction_atomicity import candidate, reply
from test_online import event


class FrozenExtractionReplayTests(unittest.TestCase):
    def request(self):
        sources = [event(0),event(1)]
        user = reference.messages('synthetic',[sources[1]],[sources[0]])[1].content
        return user,sources

    def test_roles_follow_exact_frozen_headers_and_reject_mismatches(self):
        user,sources = self.request()
        focus,refs = roles(user,sources)
        self.assertEqual(focus,[sources[1]])
        self.assertEqual(refs,[sources[0]])
        with self.assertRaisesRegex(ValueError,'header mismatch'):
            roles(user.replace('seq=1|','seq=2|'),sources)

    def test_frozen_dedup_keeps_baseline_failures_and_acceptance_without_mutating_files(self):
        user,sources = self.request()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder);case = root/'BCS-01';case.mkdir()
            (case/'sources.json').write_text(json.dumps(sources))
            for index,content in enumerate((reply(candidate('unknown')),reply(candidate('m1'))),1):
                (case/f'call-{index:03d}.json').write_text(json.dumps(dict(stage='extraction',response=content,
                    messages=[dict(role='system',content='old'),dict(role='user',content=user)])))
            groups = frozen_requests(root)
            self.assertEqual(len(groups),1)
            self.assertEqual(groups[0][0],hashlib.sha256(user.encode()).hexdigest())
            self.assertEqual([r['baseline_validation'] for r in groups[0][1]],['rejected','accepted'])
            original = json.loads((case/'call-001.json').read_text())
            self.assertNotIn('baseline_validation',original)

    def exercise(self, responses):
        user,sources = self.request();focus,refs = roles(user,sources)
        old = [dict(path='BCS-01/call-001.json',focus=focus,refs=refs,baseline_validation='rejected',
                    record=dict(messages=[dict(role='system',content='old'),dict(role='user',content=user)]))]
        class Script:
            model = 'synthetic-model'
            def __init__(self):self.calls = []
            def complete(self,messages):
                self.calls.append(messages)
                return responses[len(self.calls)-1]
        model = Script()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with patch('replay_extraction_requests_real.retry',
                       side_effect=lambda *args:retry(*args,sleep=lambda _:None)):
                result = run_request(model,root,1,hashlib.sha256(user.encode()).hexdigest(),old)
            records = [json.loads(p.read_text()) for p in sorted(root.glob('request-001/call-*.json'))]
        self.assertTrue(all(m[0].content==reference.SYSTEM and m[1].content==user for m in model.calls))
        return result,records

    def test_same_frozen_input_recovers_from_invalid_sources_on_retry(self):
        result,records = self.exercise([reply(candidate('unknown')),reply(candidate('m1'))])
        self.assertEqual(result['status'],'accepted')
        self.assertEqual(result['attempts'],2)
        self.assertFalse(result['first_pass'])
        self.assertEqual([r['validation'] for r in records],['rejected','accepted'])

    def test_unknown_source_mixed_reply_is_rejected_on_all_three_attempts(self):
        mixed = reply(candidate('m1'),candidate('unknown'))
        result,records = self.exercise([mixed]*3)
        self.assertEqual(result['status'],'failed_after_three_attempts')
        self.assertEqual(result['attempts'],3)
        self.assertEqual(result['rejected'],3)
        self.assertTrue(all(r['validation_reason']=='Invalid Evidence source references' for r in records))

    def test_history_only_mixed_reply_succeeds_without_protocol_retry(self):
        with self.assertLogs('minutes_worker.runtime', level='WARNING'):
            result,records = self.exercise([reply(candidate('m0'),candidate('m1'))])
        self.assertEqual(result['status'],'accepted')
        self.assertEqual(result['attempts'],1)
        self.assertEqual(result['rejected'],0)
        self.assertEqual(records[0]['validation'],'accepted')

    def test_protocol_errors_are_logged_by_type_not_raw_reply(self):
        result = validation('not JSON',[event(1)],[event(0)])
        self.assertEqual(result,dict(validation='rejected',validation_error='JSONDecodeError'))


if __name__ == '__main__':
    unittest.main()
