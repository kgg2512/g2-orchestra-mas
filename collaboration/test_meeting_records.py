import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from meeting_records import InvalidRecord, Ledger, validate


FIXTURE = Path(__file__).resolve().parents[1] / "reports/discord-ai-team-2026-10-13/meeting-example.json"


class MeetingTests(unittest.TestCase):
    def setUp(self):
        # Use the writable workspace; Windows sandbox's redirected TEMP may deny SQLite.
        self.temp = tempfile.TemporaryDirectory(prefix="meeting-test-", dir=FIXTURE.parents[2])
        self.root = Path(self.temp.name)
        self.record = json.loads(FIXTURE.read_text(encoding="utf-8"))

    def tearDown(self):
        self.temp.cleanup()

    def test_valid_record_does_not_claim_execution(self):
        result = validate(self.record, self.root)
        self.assertEqual(result["status"], "validated_offline_minutes")
        self.assertFalse(result["execution_authorized"])
        self.assertEqual(result["model_calls"], 0)

    def test_restart_deduplicates_and_refuses_changed_event(self):
        db = self.root / "archive.meeting.sqlite3"
        ledger = Ledger(db)
        self.assertEqual(ledger.put(self.record, self.root)["archive"], "recorded")
        ledger.close()
        ledger = Ledger(db)
        try:
            self.assertEqual(ledger.put(self.record, self.root)["archive"], "already_recorded")
            changed = copy.deepcopy(self.record)
            changed["topic"] = "changed content"
            with self.assertRaises(InvalidRecord):
                ledger.put(changed, self.root)
            self.assertEqual(ledger.verify()["records"], 1)
        finally:
            ledger.close()

    def test_two_connections_only_archive_once(self):
        db = self.root / "archive.meeting.sqlite3"
        Ledger(db).close()
        ready = Barrier(2)
        def worker(_):
            ledger = Ledger(db)
            try:
                ready.wait(timeout=5)
                return ledger.put(self.record, self.root)["archive"]
            finally:
                ledger.close()
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(worker, range(2))), ["already_recorded", "recorded"])

    def test_refuses_operational_database(self):
        import sqlite3
        db = self.root / "foreign.meeting.sqlite3"
        connection = sqlite3.connect(db)
        try:
            connection.execute("CREATE TABLE task_inbox (id TEXT)")
            connection.commit()
        finally:
            connection.close()
        with self.assertRaises(InvalidRecord):
            Ledger(db)
        with self.assertRaises(InvalidRecord):
            Ledger(self.root / "graper.sqlite3")

    def test_rejects_invalid_references_and_claims(self):
        changes = [
            ("binding", "bot_id", "other"),
            ("binding", "verification", "verified_live"),
            ("limits", "budget_usd_cents", 1),
            ("limits", "max_model_calls", 1),
            ("limits", "max_records", 1),
            ("actions", "execution_authorized", True),
            ("actions", "state", "completed"),
            ("actions", "owner", ""),
            ("opinions", "provenance", "independent_model"),
            ("opinions", "evidence_ids", ["absent"]),
            ("rebuttals", "target_opinion_id", "absent"),
            ("decisions", "rebuttal_ids", []),
            ("decisions", "chair", "unknown"),
        ]
        for collection, field, value in changes:
            with self.subTest(collection=collection, field=field):
                changed = copy.deepcopy(self.record)
                target = changed[collection]
                (target[0] if isinstance(target, list) else target)[field] = value
                with self.assertRaises(InvalidRecord):
                    validate(changed, self.root)

    def test_does_not_accept_missing_rebuttal_or_fake_model_receipt(self):
        for key, value in (("rebuttals", []), ("model_calls", [{"model": "fake"}]), ("execution", "done")):
            changed = copy.deepcopy(self.record)
            changed[key] = value
            with self.assertRaises(InvalidRecord):
                validate(changed, self.root)

    def test_local_evidence_requires_matching_bytes_and_stays_in_root(self):
        file = self.root / "source.md"
        file.write_bytes(b"actual evidence")
        self.record["evidence"][0] = {"id": "yong", "kind": "local_file", "path": "source.md",
                                       "sha256": hashlib.sha256(file.read_bytes()).hexdigest(), "summary": "local bytes"}
        validate(self.record, self.root)
        file.write_bytes(b"changed")
        with self.assertRaises(InvalidRecord):
            validate(self.record, self.root)
        self.record["evidence"][0]["path"] = "../outside.md"
        with self.assertRaises(InvalidRecord):
            validate(self.record, self.root)

    def test_detects_stored_payload_tampering(self):
        ledger = Ledger(self.root / "archive.meeting.sqlite3")
        try:
            ledger.put(self.record, self.root)
            ledger.db.execute("UPDATE minutes SET payload='{}'")
            ledger.db.commit()
            with self.assertRaises(InvalidRecord):
                ledger.verify()
            with self.assertRaises(InvalidRecord):
                ledger.put(self.record, self.root)
        finally:
            ledger.close()


if __name__ == "__main__":
    unittest.main()
