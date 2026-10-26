import json
import unittest
from minutes_worker import brief_matters


def matter():
    return dict(subject='样品测试与放行', summary=dict(text='测试已通过，审批未完成。', refs=['S1', 'S2']),
                remaining=[dict(text='待负责人审批放行。', refs=['S2'])])


class MatterBriefTests(unittest.TestCase):
    def test_selected_prompt_digest_matches_algorithm_manifest(self):
        import hashlib
        from pathlib import Path
        manifest = json.loads(Path(__file__).parents[1].joinpath('algorithm.json').read_text())['bot_brief']
        self.assertEqual(manifest['protocol'], brief_matters.PROTOCOL)
        self.assertEqual(manifest['system_sha256'], hashlib.sha256(brief_matters.SYSTEM.encode()).hexdigest())

    def test_parse_and_render_keep_result_and_remaining_together(self):
        obj = dict(matters=[matter()])
        parsed = brief_matters.parse_reply(json.dumps(obj, ensure_ascii=False), {'S1', 'S2'})
        self.assertEqual(parsed, obj['matters'])
        markdown = brief_matters.render(parsed)
        self.assertIn('## 样品测试与放行', markdown)
        self.assertIn('测试已通过，审批未完成。', markdown)
        self.assertIn('待负责人审批放行。', markdown)
        self.assertNotIn('S1', markdown)
        self.assertNotIn('S2', markdown)
        self.assertEqual(parsed[0]['summary']['refs'], ['S1', 'S2'])

    def test_empty_and_closed_matter_do_not_invent_remaining(self):
        self.assertEqual(brief_matters.parse_reply('{"matters":[]}', set()), [])
        obj = matter(); obj['remaining'] = []
        parsed = brief_matters.parse_reply(json.dumps(dict(matters=[obj])), {'S1', 'S2'})
        self.assertNotIn('后续动作', brief_matters.render(parsed))

    def test_unknown_duplicate_and_empty_refs_fail(self):
        for refs in ([], ['S3'], ['S1', 'S1'], [2]):
            obj = matter(); obj['summary']['refs'] = refs
            with self.assertRaises(ValueError):
                brief_matters.parse_reply(json.dumps(dict(matters=[obj])), {'S1', 'S2'})

    def test_shape_text_and_budget_are_checked_without_semantic_repair(self):
        for bad in ({}, {'matters':{}}, {'events':[]}, {'matters':[{}]}):
            with self.assertRaises(ValueError):
                brief_matters.parse_reply(json.dumps(bad), set())
        for text in ('', 'line1\nline2', 'x'*6001):
            obj = matter(); obj['summary']['text'] = text
            with self.assertRaises(ValueError):
                brief_matters.parse_reply(json.dumps(dict(matters=[obj])), {'S1', 'S2'})


class MatterRuntimeTests(unittest.TestCase):
    def make(self, replies, cutoff=1):
        from minutes_worker import brief
        from minutes_worker.runtime import Runtime
        from minutes_worker.store import Store
        from test_online import KEY, Script
        store = Store(':memory:'); self.addCleanup(store.db.close)
        brief.prepare(store, dict(view_key=KEY, bot_id='reader', cutoff_seq=cutoff, protocol=brief_matters.PROTOCOL))
        model = Script(replies)
        return store, Runtime(store, model, sleep=lambda _: None), model

    def drain(self, runtime):
        from test_online import KEY
        for _ in range(100):
            if not runtime.step(KEY):
                return
        self.fail('matter snapshot did not settle')

    def test_extraction_then_one_matter_call_and_no_human_writer(self):
        from minutes_worker import brief
        from test_online import KEY, extraction, event, page
        answer = dict(matters=[dict(subject='预算确认', summary=dict(text='小林报告预算为5元。', refs=['S1']), remaining=[])])
        store, runtime, model = self.make([extraction(), json.dumps(answer, ensure_ascii=False)])
        store.ingest(page([event(1)], completed=True)); self.drain(runtime)
        result = brief.read(store, KEY)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['protocol'], brief_matters.PROTOCOL)
        self.assertEqual(result['matters'], answer['matters'])
        self.assertEqual(result['references'], {'S1':['m1']})
        self.assertTrue(all(not value for value in result['sections'].values()))
        self.assertEqual(model.calls[-1][0].content, brief_matters.SYSTEM)
        self.assertEqual(len(model.calls), 2)
        self.assertEqual(store.row(KEY)['written'], 0)
        self.assertIn('## 预算确认', result['markdown'])
        self.assertIn('供你进群后快速了解上文', result['markdown'])
        self.assertIn('不代表对你的新指令或新增授权', result['markdown'])
        self.assertNotIn('S1', result['markdown'])
        self.drain(runtime); self.assertEqual(len(model.calls), 2)

    def test_bad_matter_output_retries_without_falling_back_to_columns(self):
        from minutes_worker import brief
        from test_online import KEY, extraction, event, page
        store, runtime, model = self.make([extraction(), '{"overview":[]}', '{"matters":[{}]}', 'bad'])
        store.ingest(page([event(1)], completed=True)); self.drain(runtime)
        self.assertEqual(brief.read(store, KEY)['status'], 'failed_model_or_protocol')
        self.assertEqual(len(store.evidence(KEY)), 1)
        self.assertEqual(len(model.calls), 4)
        self.assertEqual(brief.read(store, KEY)['matters'], [])
        self.assertEqual(brief.read(store, KEY)['markdown'], '')

    def test_protocol_cannot_rebind_an_existing_job(self):
        from minutes_worker import brief
        from test_online import KEY
        store, _, _ = self.make([])
        for protocol in ('handover-v1', 'unknown'):
            with self.assertRaises(ValueError):
                brief.prepare(store, dict(view_key=KEY, bot_id='reader', cutoff_seq=1, protocol=protocol))

    def test_empty_matter_snapshot_needs_no_model_call(self):
        from minutes_worker import brief
        from test_online import KEY, page
        store, runtime, model = self.make([], cutoff=0)
        store.ingest(page([], completed=True)); self.drain(runtime)
        result = brief.read(store, KEY)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(result['matters'], [])
        self.assertEqual(result['protocol'], brief_matters.PROTOCOL)
        self.assertEqual(len(model.calls), 0)

    def test_additive_upgrade_keeps_legacy_snapshot_and_is_idempotent(self):
        import sqlite3
        import tempfile
        from pathlib import Path
        from minutes_worker import brief
        from minutes_worker.store import Store
        from test_online import KEY
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder)/'old.sqlite')
            old = dict(bot_id='reader', cutoff_seq=3, status='ready', markdown='legacy result',
                       evidence_count=0, references={}, sections={k:[] for k in brief.SECTIONS})
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE brief_jobs(view_key TEXT PRIMARY KEY,bot_id TEXT NOT NULL,cutoff_seq INTEGER NOT NULL,result TEXT NOT NULL DEFAULT '')")
                db.execute('INSERT INTO brief_jobs VALUES(?,?,?,?)', (KEY,'reader',3,json.dumps(old)))
            for _ in range(2):
                store = Store(path)
                try:
                    self.assertEqual(brief.read(store,KEY), dict(old,protocol='handover-v1',matters=[]))
                    self.assertEqual(store.db.execute('SELECT result FROM brief_jobs').fetchone()[0], json.dumps(old))
                finally:
                    store.db.close()

    def test_probe_selects_frozen_evidence_by_protocol_when_cutoff_is_shared(self):
        import tempfile
        from pathlib import Path
        from minutes_worker import brief
        from minutes_worker.store import Store
        from compare_brief_status_real import load_cases
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder)/'snapshots.sqlite')
            store = Store(path)
            try:
                brief.prepare(store,dict(view_key='a'*64,bot_id='legacy-reader',cutoff_seq=7))
                brief.prepare(store,dict(view_key='b'*64,bot_id='matter-reader',cutoff_seq=7,protocol=brief_matters.PROTOCOL))
            finally:
                store.db.close()
            self.assertEqual(load_cases(path,7)[-1]['bot_id'],'legacy-reader')
            self.assertEqual(load_cases(path,7,brief_matters.PROTOCOL)[-1]['bot_id'],'matter-reader')
