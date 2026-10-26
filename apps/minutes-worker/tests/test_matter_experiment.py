import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from compare_matter_extraction_real import replay
from test_online import Script, event, extraction


class MatterExperimentTests(unittest.TestCase):
    def test_paired_replay_changes_only_system_prompt_and_preserves_flush(self):
        item = dict(name='fixture', session_id='fixture', head=1,
                    origin='unit fixture, not semantic quality evidence', sources=[event(1)])
        saved = []
        with tempfile.TemporaryDirectory() as output:
            for arm, system in [('baseline','old extraction'),('candidate','new extraction')]:
                model = Script([extraction('m1'), 'BODY:\n## 进展\n预算为5元'])
                with patch('compare_matter_extraction_real.Model', return_value=model):
                    row = replay(item, arm, system, ('unused','unused','unused'), output)
                self.assertEqual(row['metrics']['status'], 'complete')
                run = json.loads((Path(output)/arm/'fixture.json').read_text())
                self.assertEqual(run['final']['editable_markdown'], '')
                self.assertEqual(model.calls[0][0].content, system)
                self.assertTrue(row['metrics']['fixed_prefix_monotonic'])
                self.assertTrue(row['metrics']['source_order_monotonic'])
                saved.append((model.calls,run))
            self.assertEqual(saved[0][0][0][1],saved[1][0][0][1])
            self.assertEqual(saved[0][0][1],saved[1][0][1])
            self.assertEqual(saved[0][1]['evidence'],saved[1][1]['evidence'])
            with self.assertRaisesRegex(ValueError,'another experiment'):
                replay(item,'candidate','changed prompt',('unused','unused','unused'),output)

    def test_candidate_is_bounded_and_retains_unchanged_output_fields(self):
        text = Path(__file__).parents[1].joinpath('minutes_worker/extract_source_complete.txt').read_text()
        self.assertLess(len(text), 3000)
        for field in ('statement:', 'detail:', 'statement_type:', 'source_event_ids:'):
            self.assertIn(field, text)
        for word in ('decision_constraint','state','proposal','judgment'):
            self.assertIn(word,text)
        for case_word in ('星河','山海','S型','世界杯','BCS-'):
            self.assertNotIn(case_word,text)
