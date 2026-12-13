import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path
from contextlib import closing


def module(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).parent / (name + '.py'))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class ContractTests(unittest.TestCase):
    def test_review_queue_filters_self_and_duplicate_but_tracks_each_reviewer(self):
        mod = module('review_queue')
        with tempfile.TemporaryDirectory() as tmp:
            mod.DB = Path(tmp) / 'test.db'
            with closing(sqlite3.connect(mod.DB)) as db:
                db.executescript('''CREATE TABLE threads(id,project,topic);
                    CREATE TABLE records(id,actor,kind,thread_id,body);
                    CREATE TABLE reviews(record_id,reviewer_actor);
                    INSERT INTO threads VALUES('t','p','topic');
                    INSERT INTO records VALUES('r1','codex','claim','t','verified claim');
                    INSERT INTO records VALUES('r2','claude','claim','t','verified claim');
                    INSERT INTO records VALUES('r3','codex','decision','t','decision');
                    INSERT INTO reviews VALUES('r1','hermes');''')
            self.assertEqual([r['id'] for r in mod.pending('claude', ['p'])], ['r1'])
            self.assertEqual([r['id'] for r in mod.pending('hermes', ['p'])], ['r2'])
            self.assertEqual([r['id'] for r in mod.pending('codex', ['p'])], ['r2'])
            self.assertEqual(mod.pending('claude', ['another']), [])

    def test_snapshot_changes_with_content_and_does_not_copy_secret_or_contents(self):
        mod = module('snapshot_projects')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'PROJECT_CONTEXT.md').write_text('first', encoding='utf-8')
            (root / 'secret.md').write_text('do-not-share', encoding='utf-8')
            (root / '.env').write_text('TOKEN=do-not-share', encoding='utf-8')
            (root / 'backups').mkdir()
            (root / 'backups' / 'old.md').write_text('old', encoding='utf-8')
            first = mod.snapshot(root)
            self.assertEqual(len(first['documents']), 1)
            self.assertNotIn('first', str(first))
            self.assertNotIn('do-not-share', str(first))
            (root / 'PROJECT_CONTEXT.md').write_text('second', encoding='utf-8')
            self.assertNotEqual(first['fingerprint'], mod.snapshot(root)['fingerprint'])


if __name__ == '__main__':
    unittest.main()
