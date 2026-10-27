"""The delivery branch exposes exactly one selected scheme and pinned prompts."""
from dataclasses import fields
import hashlib
import inspect
import json
from pathlib import Path
import unittest
from minutes_worker import brief_matters, constraint_item_updates, reference
from minutes_worker.retrieval_models import Snapshot
from minutes_worker.runtime import Runtime, WRITER_SYSTEM


class DefaultSchemeTests(unittest.TestCase):
    def test_manifest_matches_selected_prompts(self):
        root=Path(__file__).parents[1];m=json.loads((root/'algorithm.json').read_text())
        self.assertEqual(m['id'],'minutes-v2')
        for config,text in [('extraction',reference.SYSTEM),('writer',WRITER_SYSTEM),
                            ('bot_brief',brief_matters.SYSTEM),('constraints',constraint_item_updates.SYSTEM)]:
            self.assertEqual(m[config]['system_sha256'],hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual(m['writer']['window_lines'],12)
        self.assertEqual(m['history']['snapshot_schema'],'minutes-evidence-v2')
        self.assertTrue((root.parents[1]/m['specification']).is_file())

    def test_no_alternate_implementations_or_selection_switch(self):
        self.assertNotIn('extraction_policy',inspect.signature(Runtime).parameters)
        self.assertNotIn('facts',{f.name for f in fields(Snapshot)})
        self.assertNotIn('relations',{f.name for f in fields(Snapshot)})
        root=Path(__file__).parents[1]/'minutes_worker'
        for name in ('constraints.py','constraint_updates.py','fact_relations.py','evidence_relations.py',
                     'constraint_states.py','constraint_state_aligned.py','constraint_state_current.py','brief_system.txt'):
            self.assertFalse((root/name).exists(),name)
        for name in ('CANDIDATE','LEGACY','CONTIGUOUS'):
            self.assertFalse(hasattr(reference,name))


if __name__=='__main__':unittest.main()
