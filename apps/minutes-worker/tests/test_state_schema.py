"""Only the current Minutes state can be reopened; no replay of old Evidence JSON."""
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest

from minutes_worker.store import Store


class StateSchemaTests(unittest.TestCase):
    def test_empty_database_initializes_and_reopens_at_schema4(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'state.sqlite'
            for _ in range(2):
                with closing(Store(path).db) as db:
                    self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 4)
                    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    self.assertEqual(tables, {'views', 'sources', 'evidence', 'fixed_sections',
                                              'brief_jobs', 'work_queue', 'retry_state'})

    def test_old_state_is_rejected_before_ddl(self):
        with tempfile.TemporaryDirectory() as folder:
            for version in (0, 2, 3):
                with self.subTest(version=version):
                    path = Path(folder) / f'old-{version}.sqlite'
                    with closing(sqlite3.connect(path)) as db, db:
                        db.execute('CREATE TABLE evidence(data TEXT)')
                        db.execute('INSERT INTO evidence VALUES(?)', ('{"subject":"x","relation":"y","value":"z"}',))
                        db.execute(f'PRAGMA user_version={version}')
                    before = path.read_bytes()
                    with self.assertRaisesRegex(ValueError, 'schema4 requires a new state database'):
                        Store(path)
                    self.assertEqual(path.read_bytes(), before)

    def test_even_empty_database_marked_schema3_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'old.sqlite'
            with closing(sqlite3.connect(path)) as db:
                db.execute('PRAGMA user_version=3')
            with self.assertRaisesRegex(ValueError, 'schema4 requires a new state database'):
                Store(path)
