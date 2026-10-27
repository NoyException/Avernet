"""History is authorized Evidence, independent of current constraint versions."""
from dataclasses import replace
import json
import sqlite3
from pathlib import Path
import tempfile
import unittest
from minutes_worker.retrieval import retrieve
from minutes_worker.retrieval_io import encode, decode
from minutes_worker.retrieval_models import Budget
from minutes_worker.store import Store
from helpers import snapshot


class HistoryTests(unittest.TestCase):
    def test_history_keeps_old_and_new_in_source_order(self):
        s=snapshot(['采购上限800元。','采购上限900元。'])
        result=retrieve(s,'采购')
        self.assertEqual(result.evidence_ids,('e1','e2'))
        self.assertLess(result.rendered_context.index('800元'),result.rendered_context.index('900元'))
        self.assertIn('来源顺序 1',result.rendered_context)
        self.assertIn('不代表当前仍有效',result.rendered_context)

    def test_permission_projection_precedes_ranking(self):
        s=replace(snapshot(['公开采购规则','秘密采购额度']),authorized_event_ids=frozenset({'m1'}))
        r=retrieve(s,'采购')
        self.assertEqual(r.evidence_ids,('e1',))
        self.assertNotIn('秘密',r.rendered_context)
        hidden=replace(s,evidence=(replace(s.evidence[0],context_event_ids=('m2',)),s.evidence[1]))
        self.assertEqual(retrieve(hidden,'采购').status,'empty')

    def test_cutoff_and_contiguous_watermark(self):
        s=replace(snapshot(['采购旧规则','采购新规则']),processed_through_seq=1)
        r=retrieve(s,'采购')
        self.assertEqual(r.status,'incomplete');self.assertEqual(r.evidence_ids,('e1',))
        self.assertNotIn('新规则',r.rendered_context)
        self.assertEqual(retrieve(replace(s,cutoff_seq=1),'采购').status,'ok')

    def test_details_and_whole_record_budget(self):
        s=snapshot(['采购条件'])
        s=replace(s,evidence=(replace(s.evidence[0],detail='必须含税，运费上限40元。'),))
        self.assertIn('40元',retrieve(s,'含税').rendered_context)
        r=retrieve(s,'采购',Budget(max_chars=30))
        self.assertEqual(r.status,'incomplete');self.assertEqual(r.evidence_ids,())
        self.assertNotIn('采购条件',r.rendered_context)
        self.assertEqual(retrieve(s,'采购',Budget(max_chars=1)).rendered_context,'')

    def test_current_context_is_not_injected_again(self):
        s=replace(snapshot(['采购上限800元。']),context_evidence_ids=frozenset({'e1'}))
        self.assertEqual(retrieve(s,'采购').status,'empty')

    def test_single_schema_roundtrip_rejects_other_fields(self):
        value=encode(snapshot(['采购条件']))
        self.assertEqual(encode(decode(json.loads(json.dumps(value)))),value)
        self.assertEqual(value['schema'],'minutes-evidence-v2')
        with self.assertRaises(ValueError):decode(dict(value,facts=[]))
        with self.assertRaises(ValueError):decode(dict(value,schema='unsupported'))

    def test_snapshot_validation_and_query_budget(self):
        s=snapshot(['采购条件'])
        for invalid in (replace(s,authorized_event_ids=frozenset({'unknown'})),replace(s,processed_through_seq=2),
                        replace(s,sources=(s.sources[0],s.sources[0])),replace(s,evidence=(s.evidence[0],s.evidence[0]))):
            with self.assertRaises(ValueError):retrieve(invalid,'采购')
        for query in ('',None,'x'*16001):
            with self.assertRaises(ValueError):retrieve(s,query)
        for chars in (0,-1,True,100001):
            with self.assertRaises(ValueError):retrieve(s,'采购',Budget(chars))


class StateSchemaTests(unittest.TestCase):
    def test_fresh_state_reopens_without_migrations(self):
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/'state.sqlite')
            for _ in range(2):
                store=Store(path)
                self.assertEqual(store.db.execute('PRAGMA user_version').fetchone()[0],2)
                self.assertNotIn('extraction_policy',{r[1] for r in store.db.execute('PRAGMA table_info(views)')})
                store.db.close()

    def test_old_state_is_rejected_without_rewriting_it(self):
        with tempfile.TemporaryDirectory() as temp:
            path=str(Path(temp)/'old.sqlite')
            with sqlite3.connect(path) as db:db.execute('CREATE TABLE existing(value TEXT)')
            with self.assertRaisesRegex(ValueError,'new state database'):Store(path)
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0],0)
                self.assertEqual(db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall(),[('existing',)])


if __name__=='__main__':unittest.main()
