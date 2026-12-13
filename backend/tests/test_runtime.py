"""Readiness must detect broken setup without writing or disclosing credentials."""

import hashlib
import tempfile
import unittest
from pathlib import Path
from app.services.runtime import readiness
from scripts.helpers.sql import statements


class Cursor:
    def __init__(self, counts):
        self.counts = iter(counts)
        self.queries = []

    def __enter__(self): return self
    def __exit__(self, *args): pass
    def execute(self, sql): self.queries.append(sql)
    def fetchone(self): return next(self.counts)


class Database:
    def __init__(self, counts): self.handle = Cursor(counts)
    def __enter__(self): return self
    def __exit__(self, *args): pass
    def cursor(self): return self.handle


class RuntimeTests(unittest.TestCase):
    def test_migration_split_preserves_semicolons_inside_comments_and_quotes(self):
        sql = "-- header; comment\nCREATE TABLE t (x TEXT COMMENT 'source; never a key'); /* comment; */ SELECT 'a'';b', `a;b`;"
        self.assertEqual(statements(sql), ["CREATE TABLE t (x TEXT COMMENT 'source; never a key')", "SELECT 'a'';b', `a;b`"])

    def model(self, folder):
        models = Path(folder) / 'models'
        models.mkdir()
        (models / 'production.pkl').write_bytes(b'fixture')
        (models / 'production.sha256').write_text(hashlib.sha256(b'fixture').hexdigest())

    def test_database_check_is_read_only_and_requires_imported_registry(self):
        with tempfile.TemporaryDirectory() as folder:
            self.model(folder)
            db = Database([{'stations': 26}, {'reviews': 26}, {'available': 1}])
            result = readiness(folder, lambda: db)
            self.assertTrue(result['ready'])
            self.assertEqual(db.handle.queries[0], 'START TRANSACTION READ ONLY')
            self.assertTrue(all(q.startswith(('SELECT', 'START TRANSACTION')) for q in db.handle.queries))
            empty = Database([{'stations': 0}, {'reviews': 0}, {'available': 0}])
            self.assertFalse(readiness(folder, lambda: empty)['ready'])
            registry_only = Database([{'stations': 26}, {'reviews': 26}, {'available': 0}])
            self.assertFalse(readiness(folder, lambda: registry_only)['ready'])

    def test_login_errors_never_expose_exception_text(self):
        def denied(): raise RuntimeError(1045, 'password=private-value')
        with tempfile.TemporaryDirectory() as folder:
            self.model(folder)
            result = readiness(folder, denied)
            self.assertEqual(result['checks']['database']['status'], 'database_login_rejected')
            self.assertNotIn('private-value', str(result))

    def test_corrupt_checkpoint_is_not_ready(self):
        with tempfile.TemporaryDirectory() as folder:
            self.model(folder)
            (Path(folder) / 'models/production.pkl').write_bytes(b'changed')
            db = Database([{'stations': 26}, {'reviews': 26}, {'available': 1}])
            self.assertEqual(readiness(folder, lambda: db)['checks']['model']['status'], 'checksum_mismatch')
