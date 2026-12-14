"""The delivery branch exposes exactly one selected scheme and pinned prompts."""
import hashlib
import inspect
import json
from pathlib import Path
import unittest
from minutes_worker import brief_matters, processor, recovery, reference, writer
from minutes_worker.runtime import Runtime, WRITER_SYSTEM
from minutes_worker.store import STATE_SCHEMA


class DefaultSchemeTests(unittest.TestCase):
    def test_manifest_matches_selected_prompts(self):
        root=Path(__file__).parents[1];m=json.loads((root/'algorithm.json').read_text())
        self.assertEqual(m['id'],'minutes-v2')
        self.assertEqual(set(m), {'id', 'specification', 'extraction', 'writer', 'bot_brief', 'recovery', 'state_schema'})
        for config,text in [('extraction',reference.SYSTEM),('writer',WRITER_SYSTEM),
                            ('bot_brief',brief_matters.SYSTEM)]:
            self.assertEqual(m[config]['system_sha256'],hashlib.sha256(text.encode()).hexdigest())
        self.assertEqual(m['extraction']['history_only_candidates'],'warning-discard-after-validation')
        self.assertEqual(m['recovery']['strategy'],'durable-stage-backoff')
        self.assertEqual(m['recovery']['base_delay_seconds'],recovery.BASE_DELAY)
        self.assertEqual(m['recovery']['max_delay_seconds'],recovery.MAX_DELAY)
        self.assertEqual(m['recovery']['poll_seconds'],processor.POLL_SECONDS)
        self.assertEqual(m['recovery']['capacity'],'blocked-explicit-resume')
        self.assertEqual(m['recovery']['max_steps_per_dispatch'],processor.MAX_STEPS)
        self.assertEqual(m['state_schema'],STATE_SCHEMA)
        self.assertEqual(m['writer']['window_lines'],12)
        self.assertEqual(m['writer']['strategy'],'source-mapped-full-tail')
        self.assertEqual(m['writer']['protocol'],writer.PROTOCOL)
        self.assertEqual(m['writer']['block_spacing'],'program-owned-minimum-blank-line')
        self.assertEqual(m['writer']['message_bytes'],writer.MESSAGE_BYTES)
        self.assertEqual(m['writer']['fixed_window_bytes'],writer.FIXED_BYTES)
        self.assertEqual(m['writer']['fixed_candidates'],writer.FIXED_CANDIDATES)
        self.assertEqual(m['writer']['markdown_units_sha256'],
                         hashlib.sha256((root/'minutes_worker/markdown_units.py').read_bytes()).hexdigest())
        self.assertTrue((root.parents[1]/m['specification']).is_file())

    def test_no_alternate_implementations_or_selection_switch(self):
        self.assertNotIn('extraction_policy',inspect.signature(Runtime).parameters)
        root=Path(__file__).parents[1]/'minutes_worker'
        for name in ('constraints.py','constraint_updates.py','fact_relations.py','evidence_relations.py',
                     'constraint_states.py','constraint_state_aligned.py','constraint_state_current.py','brief_system.txt',
                     'constraint_items.py','constraint_item_updates.py','retrieval_cli.py','retrieval.py','evidence_coordinates.py'):
            self.assertFalse((root/name).exists(),name)
        for name in ('CANDIDATE','LEGACY','CONTIGUOUS'):
            self.assertFalse(hasattr(reference,name))


if __name__=='__main__':unittest.main()
