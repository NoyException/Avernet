import json
from pathlib import Path
import tempfile
import unittest
from minutes_worker import brief
from minutes_worker.runtime import Runtime
from minutes_worker.store import Store
from test_online import KEY, Script, event, page, extraction


def answer(ref='S1'):
    obj = {k: [] for k in brief.SECTIONS}
    obj['results'] = [dict(text='小林报告预算为5元。', refs=[ref])]
    return json.dumps(obj, ensure_ascii=False)


class BriefTests(unittest.TestCase):
    def make(self, replies, cutoff=1):
        store = Store(':memory:')
        self.addCleanup(store.db.close)
        model = Script(replies)
        brief.prepare(store, dict(view_key=KEY, bot_id='new-bot', cutoff_seq=cutoff))
        return store, Runtime(store, model, sleep=lambda _: None), model

    def drain(self, runtime):
        for _ in range(100):
            if not runtime.step(KEY):
                return
        self.fail('brief did not settle')

    def test_extraction_then_one_shot_without_human_writer(self):
        store, runtime, model = self.make([extraction(), answer()])
        store.ingest(page([event(1)], completed=True))
        self.drain(runtime)
        result = brief.read(store, KEY)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['cutoff_seq'], 1)
        self.assertEqual(result['references'], {'S1': ['m1']})
        self.assertIn('5元', result['markdown'])
        self.assertIn('不代表对你的新指令或新增授权', result['markdown'])
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(store.response(KEY)['editable_markdown'], '')
        self.assertEqual(store.row(KEY)['written'], 0)
        self.drain(runtime)
        self.assertEqual(len(model.calls), 2)

    def test_no_summary_before_full_snapshot_and_hidden_tail_is_scanned(self):
        store, runtime, model = self.make([extraction(), answer()], cutoff=9)
        p = page([event(1)]); p['head_seq'] = 9
        store.ingest(p); self.drain(runtime)
        self.assertEqual(len(model.calls), 1)
        self.assertEqual(brief.read(store, KEY)['status'], 'pending')
        p = page([], after=1, through=9, completed=True)
        store.ingest(p); self.drain(runtime)
        self.assertEqual(brief.read(store, KEY)['status'], 'ready')
        self.assertEqual(store.row(KEY)['extracted'], 9)

    def test_empty_zero_cutoff_is_ready_without_model_call(self):
        store, runtime, model = self.make([], cutoff=0)
        store.ingest(page([], completed=True)); self.drain(runtime)
        self.assertEqual(brief.read(store, KEY)['status'], 'ready')
        self.assertEqual(len(model.calls), 0)

    def test_valid_empty_extraction_does_not_invent_open_items(self):
        store, runtime, model = self.make(['{"evidences":[]}'])
        store.ingest(page([event(1, text='好的')], completed=True)); self.drain(runtime)
        self.assertEqual(brief.read(store, KEY)['sections']['open_items'], [])
        self.assertEqual(len(model.calls), 1)

    def test_protocol_retry_is_finite_and_evidence_survives(self):
        store, runtime, model = self.make([extraction(), answer('invented'), 'bad', answer()])
        store.ingest(page([event(1)], completed=True)); self.drain(runtime)
        self.assertEqual(brief.read(store, KEY)['status'], 'ready')
        self.assertEqual(len(model.calls), 4)
        self.assertEqual(len(store.evidence(KEY)), 1)

    def test_exhaustion_does_not_publish_partial_or_restart_on_read(self):
        store, runtime, model = self.make([extraction(), 'bad', 'bad', 'bad'])
        store.ingest(page([event(1)], completed=True)); self.drain(runtime)
        result = brief.read(store, KEY)
        self.assertTrue(result['status'].startswith('failed'))
        self.assertEqual(result['markdown'], '')
        brief.prepare(store, dict(view_key=KEY, bot_id='new-bot', cutoff_seq=1))
        self.drain(runtime)
        self.assertEqual(len(model.calls), 4)

    def test_cutoff_binding_and_job_purpose_are_immutable(self):
        store, runtime, model = self.make([])
        with self.assertRaises(ValueError):
            brief.prepare(store, dict(view_key=KEY, bot_id='other', cutoff_seq=1))
        with self.assertRaises(ValueError):
            store.ingest(page([event(1), event(2)], completed=True))
        with self.assertRaises(ValueError):
            store.ingest(page([event(1)], completed=False))
        self.assertEqual(brief.read(store, KEY)['status'], 'pending')
        human = Store(':memory:'); self.addCleanup(human.db.close)
        human.ingest(page([event(1)]))
        with self.assertRaises(ValueError):
            brief.prepare(human, dict(view_key=KEY, bot_id='new-bot', cutoff_seq=1))

    def test_restart_resumes_evidence_without_reextracting(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder) / 'brief.sqlite')
            store = Store(path)
            brief.prepare(store, dict(view_key=KEY, bot_id='new-bot', cutoff_seq=1))
            store.ingest(page([event(1)], completed=True))
            Runtime(store, Script([extraction()])).step(KEY)
            store.db.close()
            store = Store(path)
            try:
                model = Script([answer()]); self.drain(Runtime(store, model))
                self.assertEqual(brief.read(store, KEY)['status'], 'ready')
                self.assertEqual(len(model.calls), 1)
            finally:
                store.db.close()

    def test_real_probe_uses_production_payload_and_preserves_all_basis(self):
        from compare_brief_status_real import load_cases
        for case in load_cases(None, 0):
            messages, refs = brief.build_messages(case['name'], case['bot_id'], case['cutoff_seq'],
                                                  case['evidence'], case['sources'])
            payload = json.loads(messages[1].content)
            self.assertEqual(messages[0].content, brief.SYSTEM)
            self.assertEqual(payload['basis'], case['basis'])
            self.assertEqual(set(refs), {e['ref'] for e in case['basis']})
            self.assertEqual(payload['cutoff_seq'], case['cutoff_seq'])
            self.assertEqual(payload['relations'], [])
            self.assertEqual(payload['role_description'], '')

    def test_chronological_packaging_changes_boundaries_not_evidence(self):
        from compare_brief_status_real import load_cases, package_messages
        case = load_cases(None, 0)[-1]
        messages, _ = brief.build_messages(case['name'], case['bot_id'], case['cutoff_seq'],
                                           case['evidence'], case['sources'])
        single = package_messages(messages, brief.SYSTEM, 'single')
        multiple = package_messages(messages, brief.SYSTEM, 'messages')
        expected = json.loads(single[1].content)
        reconstructed = json.loads(multiple[1].content)
        reconstructed['basis'] = [e for m in multiple[2:-1] for e in json.loads(m.content)['basis']]
        self.assertEqual(reconstructed, expected)
        self.assertEqual(single[0], multiple[0])
        self.assertEqual(single[-1], multiple[-1])
        self.assertTrue(all(m.role == 'user' for m in multiple[1:]))
        self.assertEqual(len(multiple), len(case['evidence']) + 3)
        self.assertEqual([e['source_seq'] for e in reconstructed['basis']],
                         sorted(e['source_seq'] for e in reconstructed['basis']))

    def test_four_array_and_source_ref_validation(self):
        self.assertTrue(brief.parse_reply(answer(), {'S1'}))
        for bad in [answer('S2'), '{}', '[]', '{"overview":[]}']:
            with self.assertRaises((ValueError, TypeError)):
                brief.parse_reply(bad, {'S1'})
