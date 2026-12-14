"""Handoff probes are tested with synthetic models; no credentials or provider I/O."""
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

from minutes_worker import brief, reference, writer
from handoff_real import run_brief, run_synthetic
from test_online import event, extraction, Script


class HandoffRealTests(unittest.TestCase):
    def test_brief_probe_uses_extraction_and_matter_protocol_without_human_writer(self):
        reply = json.dumps(dict(matters=[dict(subject='采购',summary=dict(text='预算5元。',refs=['S1']),remaining=[])]))
        model = Script([extraction(),reply]); model.model = 'synthetic-model'
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()):
            result = run_brief(model,Path(folder)/'case','case',[event(1)],1)
            final = json.loads((Path(folder)/'case/result.json').read_text())
        self.assertEqual(result['status'],'ready')
        self.assertEqual((result['extraction_calls'],result['brief_calls'],result['calls']),(1,1,2))
        self.assertEqual(final['references'],{'S1':['m1']})
        self.assertTrue(result['no_human_writer'])

    def test_two_output_probe_checks_bot_readiness_and_private_source_exclusion(self):
        class SyntheticModel:
            model = 'synthetic-model'
            def complete(self,messages):
                system = messages[0].content
                if system == reference.SYSTEM:
                    import re
                    focus = messages[1].content.split('=== NEW: extract speaker acts from these messages ===\n')[1]
                    ids = re.findall(r'^\[event_id=(m\d+)\|',focus,re.M)
                    return json.dumps(dict(evidences=[dict(statement='采购事项已报告。',detail=None,
                        statement_type='state',source_event_ids=[sid]) for sid in ids]))
                payload = json.loads(messages[1].content)
                if system == writer.SYSTEM:
                    return json.dumps(dict(tail_blocks=payload['TAIL_BLOCKS'] + [dict(markdown=e['statement']+'\n\n',
                        evidence_ids=[e['evidence_id']]) for e in payload['NEW_UPDATES']]))
                if system == brief.SYSTEM:
                    return json.dumps(dict(matters=[dict(subject='采购',summary=dict(text='采购事项已报告。',
                        refs=[e['ref'] for e in payload['basis']]),remaining=[])]))
                raise AssertionError('Unexpected stage')
        with tempfile.TemporaryDirectory() as folder, redirect_stdout(io.StringIO()):
            result = run_synthetic(SyntheticModel(),Path(folder)/'synthetic')
            bot_b = json.loads((Path(folder)/'synthetic/bot-B/result.json').read_text())
            self.assertEqual(set(p.name for p in (Path(folder)/'synthetic').iterdir()),
                             {'human', 'bot-A', 'bot-B', 'sources.json', 'evidence.json', 'summary.json'})
        self.assertEqual(result['status'],'complete')
        self.assertTrue(all(result['checks'].values()))
        self.assertTrue(bot_b['references'])
        self.assertTrue(all('m2' not in ids for ids in bot_b['references'].values()))
        self.assertTrue(all(r['status']=='ready' for r in result['bot_results']))


if __name__=='__main__':
    unittest.main()
