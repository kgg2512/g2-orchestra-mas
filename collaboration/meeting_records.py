"""Offline meeting record validation. No model, Discord, credential or worker calls.

The existing Graper TaskInbox/WriteController remain the execution authority.
This supplementary ledger records supplied opinions, not independent AI runs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sqlite3

BOT = "100000000000000009"
GUILD = "100000000000000006"


class InvalidRecord(ValueError):
    pass


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def require(condition, message):
    if not condition:
        raise InvalidRecord(message)


def text(value):
    return isinstance(value, str) and bool(value.strip())


def rows(record, key):
    value = record.get(key)
    require(isinstance(value, list) and all(isinstance(x, dict) for x in value), key + " must be object array")
    ids = [x.get("id") for x in value]
    require(all(text(x) for x in ids) and len(set(ids)) == len(ids), key + " IDs must be unique")
    return value


def refs(value, known, name, nonempty=True):
    require(isinstance(value, list) and (bool(value) or not nonempty)
            and all(isinstance(x, str) and x in known for x in value), name + " contains missing references")


def validate(record, evidence_root):
    require(isinstance(record, dict), "record must be an object")
    require(record.get("schema") == "offline-meeting/1", "unsupported schema")
    for field in ("meeting_id", "project", "topic", "chair", "event_key"):
        require(text(record.get(field)), field + " required")
    binding = record.get("binding", {})
    require(isinstance(binding, dict) and binding.get("bot_id") == BOT and binding.get("guild_id") == GUILD,
            "existing Graper identity required")
    require(binding.get("verification") == "unverified_offline", "offline record cannot attest live identity")
    require(record.get("execution") == "none" and record.get("model_calls") == [],
            "offline record cannot attest model calls or execution")
    limits = record.get("limits", {})
    require(isinstance(limits, dict) and type(limits.get("budget_usd_cents")) is int
            and limits["budget_usd_cents"] == 0 and type(limits.get("max_model_calls")) is int
            and limits["max_model_calls"] == 0,
            "offline budget and model-call limit must be zero")
    require(type(limits.get("max_records")) is int and 1 <= limits["max_records"] <= 100,
            "max_records must be 1..100")
    evidence = rows(record, "evidence")
    opinions = rows(record, "opinions")
    rebuttals = rows(record, "rebuttals")
    decisions = rows(record, "decisions")
    actions = rows(record, "actions")
    require(sum(map(len, (evidence, opinions, rebuttals, decisions, actions))) <= limits["max_records"],
            "record limit exceeded")
    evidence_ids = {x["id"] for x in evidence}
    opinion_ids = {x["id"] for x in opinions}
    decision_ids = {x["id"] for x in decisions}
    root = Path(evidence_root).resolve()
    for item in evidence:
        require(text(item.get("summary")), "evidence summary required")
        if item.get("kind") == "local_file":
            require(text(item.get("path")), "evidence path required")
            path = (root / item["path"]).resolve()
            require(path.is_relative_to(root) and path.is_file(), "evidence file outside root or absent")
            require(hashlib.sha256(path.read_bytes()).hexdigest() == item.get("sha256"),
                    "evidence checksum mismatch")
        else:
            require(item.get("kind") == "reported_observation" and text(item.get("source"))
                    and item.get("verification") == "not_reverified", "unsupported evidence claim")
    require(len(opinions) >= 2 and len({x.get("role") for x in opinions if text(x.get("role"))}) == len(opinions),
            "at least two distinct roles required")
    for item in opinions:
        require(text(item.get("position")) and item.get("provenance") == "supplied_offline",
                "opinion must state supplied offline provenance")
        require(isinstance(item.get("unknowns"), list) and all(text(x) for x in item["unknowns"]), "unknowns required")
        refs(item.get("evidence_ids"), evidence_ids, "opinion evidence")
    require(bool(rebuttals), "at least one rebuttal required")
    roles = {x["role"] for x in opinions} | {record["chair"]}
    for item in rebuttals:
        require(item.get("target_opinion_id") in opinion_ids and item.get("role") in roles
                and text(item.get("argument")), "rebuttal target/role/argument required")
        target = next(x for x in opinions if x["id"] == item["target_opinion_id"])
        require(item["role"] != target["role"], "rebuttal must come from another role")
        refs(item.get("evidence_ids"), evidence_ids, "rebuttal evidence")
    require(bool(decisions), "chair decision required")
    rebuttal_ids = {x["id"] for x in rebuttals}
    for item in decisions:
        require(item.get("chair") == record["chair"] and text(item.get("conclusion"))
                and text(item.get("rationale")), "chair conclusion and rationale required")
        refs(item.get("opinion_ids"), opinion_ids, "decision opinions")
        refs(item.get("rebuttal_ids"), rebuttal_ids, "decision rebuttals")
        refs(item.get("evidence_ids"), evidence_ids, "decision evidence")
        require(isinstance(item.get("dissent"), list) and all(text(x) for x in item["dissent"]), "dissent array required")
        require(item.get("status") in ("adopt", "adopt_modified", "hold", "reject"), "decision status invalid")
    for item in actions:
        require(item.get("decision_id") in decision_ids and text(item.get("owner"))
                and text(item.get("task")) and text(item.get("acceptance")), "action owner/task/acceptance required")
        require(item.get("state") == "proposed" and item.get("execution_authorized") is False,
                "meeting action must remain a proposal")
    return {"status": "validated_offline_minutes", "record_sha256": digest(record),
            "model_calls": 0, "spent_usd_cents": 0, "execution_authorized": False}


class Ledger:
    """Separate local archive, never opens or modifies Graper operational databases."""
    def __init__(self, path):
        require(Path(path).name.endswith(".meeting.sqlite3"), "use a separate .meeting.sqlite3 archive")
        self.db = sqlite3.connect(path)
        tables = {row[0] for row in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if tables - {"minutes"}:
            self.db.close()
            raise InvalidRecord("existing database belongs to another application")
        self.db.execute("CREATE TABLE IF NOT EXISTS minutes (event_key TEXT PRIMARY KEY, meeting_id TEXT UNIQUE NOT NULL, record_hash TEXT NOT NULL, payload TEXT NOT NULL)")
        self.db.commit()

    def close(self):
        self.db.close()

    def put(self, record, evidence_root):
        receipt = validate(record, evidence_root)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            existing = self.db.execute("SELECT event_key,meeting_id,record_hash,payload FROM minutes WHERE event_key=? OR meeting_id=?",
                                       (record["event_key"], record["meeting_id"])).fetchall()
            if existing:
                require(len(existing) == 1 and existing[0][:3] == (record["event_key"], record["meeting_id"], receipt["record_sha256"]),
                        "existing event/meeting has different content; explicit new revision required")
                require(digest(json.loads(existing[0][3])) == existing[0][2], "stored record integrity failed")
                return {**receipt, "archive": "already_recorded"}
            self.db.execute("INSERT INTO minutes VALUES(?,?,?,?)",
                            (record["event_key"], record["meeting_id"], receipt["record_sha256"], canonical(record)))
        return {**receipt, "archive": "recorded"}

    def verify(self):
        values = self.db.execute("SELECT record_hash,payload FROM minutes").fetchall()
        require(all(digest(json.loads(payload)) == checksum for checksum, payload in values), "stored record integrity failed")
        return {"status": "local_archive_integrity_verified", "records": len(values)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--record", type=Path, required=True)
    parser.add_argument("--evidence-root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--ledger", type=Path, help="optional separate local SQLite archive")
    args = parser.parse_args()
    try:
        require(args.record.stat().st_size <= 256000, "record exceeds 256 KB")
        record = json.loads(args.record.read_text(encoding="utf-8-sig"))
        result = validate(record, args.evidence_root)
        if args.ledger:
            ledger = Ledger(args.ledger)
            try:
                result = ledger.put(record, args.evidence_root)
                result["integrity"] = ledger.verify()
            finally:
                ledger.close()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, TypeError, KeyError, sqlite3.Error):
        parser.exit(2, "Invalid or unreadable offline meeting record.\n")


if __name__ == "__main__":
    main()
