import json
import unittest
from analyze_reference_pipeline import snapshots, measure
from minutes_worker.runtime import WRITER_SYSTEM


def run(texts):
    calls=[dict(messages=[dict(content=WRITER_SYSTEM),dict(content=json.dumps(dict(FIXED_SECTIONS=[])))],
                response='BODY:\n'+text) for text in texts]
    return dict(calls=calls,final=dict(status='complete',fixed_markdown=texts[-1],editable_markdown=''),
                sources=[],evidence=[],metrics={})


class ReferenceReportTests(unittest.TestCase):
    def test_ne_is_suffix_erasure_not_edit_distance(self):
        value=measure(run(['abcdef','abXdef']))
        self.assertEqual(value['erasure_characters'],4)
        self.assertAlmostEqual(value['NE_char'],4/6)

    def test_append_and_end_flush_do_not_erase(self):
        self.assertEqual(measure(run(['甲','甲乙']))['NE_char'],0)

    def test_other_stage_invalid_body_is_not_a_committed_writer_frame(self):
        value=run(['甲']);value['calls'].insert(0,dict(messages=[dict(content='extract'),dict(content='not json')],response='BODY:\ninvalid'))
        self.assertEqual(snapshots(value),['甲','甲'])

    def test_final_mismatch_fails_instead_of_grading_uncommitted_draft(self):
        value=run(['甲']);value['final']['fixed_markdown']='乙'
        with self.assertRaises(ValueError):snapshots(value)
