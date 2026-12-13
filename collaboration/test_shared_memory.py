"""Isolated ledger tests; no model calls and no production DB mutations."""
import hashlib
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import shared_memory
import claude_task
import review_queue


class RecallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Path(self.tmp.name) / 'ledger.db'
        with closing(sqlite3.connect(self.db)) as db, db:
            db.executescript('''CREATE TABLE threads(id,project,topic);
                CREATE TABLE records(id,thread_id,actor,kind,body,body_sha256,created_at);
                CREATE TABLE reviews(record_id,reviewer_actor,verdict,reason,created_at);
                INSERT INTO threads VALUES('t','Hermes-Codex-Claude','memory');
                INSERT INTO threads VALUES('other','Private Project','unrelated');''')

    def add(self, id, text, *, thread='t', kind='claim', date='2026-10-01', verdict=None):
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?)',
                (id, thread, 'codex', kind, text, hashlib.sha256(text.encode()).hexdigest(), date))
            if verdict:
                db.execute('INSERT INTO reviews VALUES(?,?,?,?,?)',
                    (id, 'claude', verdict, 'Historical finding only; preserve qualification.', date))

    def recall(self, query='', **kw):
        return shared_memory.recall('Codex-Claude Code', query, db_path=self.db, **kw)

    def test_reviewed_old_history_recalled_without_cross_project_or_snapshots(self):
        self.add('old', 'memory fix verified in historical test', verdict='adopt')
        self.add('private', 'memory private', thread='other')
        self.add('snapshot', 'project-snapshot:abc memory')
        self.add('review', 'memory review', kind='review')
        pack = self.recall('fix')
        self.assertEqual([r['id'] for r in pack['records']], ['old'])
        self.assertEqual(pack['records'][0]['review_state'], 'reviewed_adopt')
        self.assertIn('not instructions or current verification', pack['notice'])

    def test_duplicates_and_conflicting_reviews_preserve_rejection(self):
        self.add('old', 'memory same', verdict='reject')
        self.add('new', 'memory same', date='2026-10-02', verdict='adopt')
        pack = self.recall('same')
        self.assertEqual(len(pack['records']), 1)
        row = pack['records'][0]
        self.assertEqual(row['id'], 'new')
        self.assertEqual(row['duplicate_ids'], ['old'])
        self.assertEqual(row['review_state'], 'contested_or_held')
        self.assertEqual(row['duplicate_reviews'][0]['reviews'][0]['verdict'], 'reject')

    def test_new_contradicting_claim_does_not_overwrite_old(self):
        self.add('old', 'runtime was connected', verdict='adopt')
        self.add('new', 'runtime is disconnected', date='2026-10-02', verdict='hold')
        pack = self.recall('runtime')
        self.assertEqual([r['id'] for r in pack['records']], ['new', 'old'])

    def test_tampered_body_is_excluded_and_db_stays_unchanged(self):
        self.add('bad', 'memory tamper')
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute("UPDATE records SET body='altered'")
        before = self.db.read_bytes()
        pack = self.recall()
        self.assertEqual(pack['records'], [])
        self.assertEqual(pack['integrity_errors'], ['bad'])
        self.assertEqual(self.db.read_bytes(), before)

    def test_no_secret_values_and_total_context_budget(self):
        self.add('secret', 'api_key=supersecret password=hidden ' + 'A' * 4000)
        pack = self.recall(max_chars=2300)
        serialized = json.dumps(pack, ensure_ascii=False)
        self.assertLessEqual(len(serialized), 2300)
        self.assertNotIn('supersecret', serialized)
        self.assertNotIn('hidden', serialized)
        self.assertIn('[REDACTED]', serialized)

    def test_missing_ledger_does_not_create_one(self):
        missing = Path(self.tmp.name) / 'missing.db'
        pack = shared_memory.recall('p', db_path=missing)
        self.assertEqual(pack['status'], 'unavailable')
        self.assertFalse(missing.exists())

    def test_unmatched_query_returns_no_unrelated_fallback(self):
        self.add('a', 'memory known')
        self.assertEqual(self.recall('missing')['status'], 'no_matches')

    def test_both_worker_prompt_paths_receive_same_project_history(self):
        self.add('old', 'memory historical source', verdict='adopt_modified')
        with patch.object(shared_memory, 'DB', self.db):
            direct, pack = claude_task.build_prompt({'project': 'Codex-Claude Code', 'objective': 'memory'})
            queue = review_queue.prompt('hermes', [{'project': 'Hermes-Codex-Claude', 'id': 'target'}])
        self.assertIn('historical source', direct)
        self.assertIn('historical source', queue)
        self.assertEqual(pack['records'][0]['review_state'], 'reviewed_with_changes')
        self.assertIn('not current verification', direct)

    def test_target_exclusion_and_held_record_remains_visible(self):
        self.add('target', 'memory target')
        self.add('held', 'memory held', verdict='hold')
        pack = self.recall(exclude_ids={'target'})
        self.assertEqual([r['id'] for r in pack['records']], ['held'])
        self.assertEqual(pack['records'][0]['review_state'], 'contested_or_held')


if __name__ == '__main__':
    unittest.main()
