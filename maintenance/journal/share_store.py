"""Local owner-operated grants. Serialize admission, revocation and audit in one database."""

from contextlib import closing
import hmac
import json
import re
import secrets
import sqlite3

from . import p3_pipeline
from .portfolio_limits import _utc
from .review_bundle import _publish_new_file
from .share_snapshot import snapshot
from .strategy_card import digest, encode
from .venue_access import _now

NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}")
FIELDS = {
    "grant": {"grant_id", "recipient", "strategy", "version", "starts", "expires"},
    "read": {"grant_id", "strategy", "version"},
    "revoke": {"grant_id"},
    "audit": set(),
}


def _seal(secret, policy, head):
    return hmac.digest(secret, encode([policy, head]), "sha256")


def initialize(root, recipients):
    members = ["owner", "unknown", *recipients]
    if (
        not recipients
        or not all(NAME.fullmatch(r) for r in recipients)
        or len(set(r.lower() for r in members)) != len(members)
    ):
        raise ValueError("supply distinct recipient aliases")
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    secret = secrets.token_bytes(32)
    _publish_new_file(root / "seal.key", secret)
    policy = {}
    for actor in ["owner", *recipients]:
        token = secrets.token_hex(32).encode()
        _publish_new_file(root / "keys" / (actor + ".key"), token)
        policy[actor] = digest(token)
    with closing(sqlite3.connect(root / "sharing.sqlite")) as db, db:
        db.executescript("""
            CREATE TABLE state(singleton INTEGER PRIMARY KEY CHECK(singleton=1), policy BLOB NOT NULL, seal BLOB NOT NULL);
            CREATE TABLE events(seq INTEGER PRIMARY KEY, payload BLOB NOT NULL);
            CREATE TABLE objects(hash TEXT PRIMARY KEY, payload BLOB NOT NULL);
        """)
        db.execute("INSERT INTO state VALUES(1,?,?)", (encode(policy), _seal(secret, policy, None)))


def _history(db, secret):
    row = db.execute("SELECT policy,seal FROM state WHERE singleton=1").fetchone()
    if not row or not all(isinstance(v, bytes) for v in row):
        raise ValueError("invalid audit state")
    policy = json.loads(row[0])
    history = []
    head = None
    for seq, payload in db.execute("SELECT seq,payload FROM events ORDER BY seq"):
        if not isinstance(payload, bytes) or seq != len(history) + 1:
            raise ValueError("missing audit record")
        event = json.loads(payload)
        if not isinstance(event, dict) or event.get("seq") != seq or event.get("previous") != head:
            raise ValueError("broken audit chain")
        head = digest(payload)
        history.append(event | dict(hash=head))
    if not hmac.compare_digest(row[1], _seal(secret, policy, head)):
        raise ValueError("invalid audit seal")
    return policy, history


def _put(db, data):
    raw = encode(data)
    key = digest(raw)
    db.execute("INSERT OR IGNORE INTO objects VALUES(?,?)", (key, raw))
    return key


def _get(db, key):
    row = db.execute("SELECT payload FROM objects WHERE hash=?", (key,)).fetchone()
    if not row or not isinstance(row[0], bytes) or digest(row[0]) != key:
        raise ValueError("missing or changed evidence")
    return json.loads(row[0])


def _request(action, fields):
    if action not in FIELDS or set(fields) != FIELDS[action]:
        return None
    for name, value in fields.items():
        if name in ("starts", "expires"):
            try:
                _utc(value)
            except ValueError:
                return None
        elif not isinstance(value, str) or not NAME.fullmatch(value):
            return None
    return fields


def _decision(root, db, event, policy, history):
    actor, action, q, at = (event[k] for k in ("actor", "action", "request", "at"))
    if actor == "unknown":
        return "invalid_key", None
    if q is None:
        return "bad_request", None
    if action != "read" and actor != "owner":
        return "owner_only", None
    if action == "audit":
        traces = {}
        for e in history:
            if "trace_sha256" in e:
                try:
                    _get(db, e["snapshot_sha256"])
                    trace = _get(db, e["trace_sha256"])
                except ValueError:
                    # An object failure must not hide the denial from the audit owner.
                    trace = None
                traces[str(e["seq"])] = trace
        return "allowed", dict(schema="journal.share-audit.v1", mode="synthetic", traces=traces)
    related = [
        e for e in history if e["decision"] == "allowed" and e["request"].get("grant_id") == q["grant_id"]
    ]
    if action == "grant":
        if related:
            return "id_used", None
        if q["recipient"] == "owner" or q["recipient"] not in policy:
            return "unknown_recipient", None
        if not q["starts"] < q["expires"] or at >= q["expires"]:
            return "invalid_interval", None
        try:
            if q["strategy"] == "Blend":
                batch = p3_pipeline._review(root, at)
                event["batch_sha256"] = batch.get("batch_sha256")
                if batch["status"] != "ready":
                    return batch["status"], None
                public, trace = p3_pipeline.version_snapshot(batch, q["version"])
            else:
                public, trace = snapshot(q["strategy"], q["version"])
        except (ValueError, OSError):
            return "unavailable_version", None
        event.update(snapshot_sha256=_put(db, public), trace_sha256=_put(db, trace))
        return "allowed", dict(grant_id=q["grant_id"], issued=event["seq"])
    if not related:
        return "unknown_grant", None
    grant = related[0]
    scope = grant["request"]
    event["issued"] = grant["seq"]
    if action == "read":
        if actor != scope["recipient"]:
            return "wrong_recipient", None
        if q["strategy"] != scope["strategy"] or q["version"] != scope["version"]:
            return "outside_version", None
    revoked = next((e for e in related if e["action"] == "revoke"), None)
    if revoked:
        event["revoked_by"] = revoked["seq"]
        return "revoked", None
    if action == "revoke":
        return "allowed", dict(grant_id=q["grant_id"], revoked=event["seq"])
    if at < scope["starts"]:
        return "not_started", None
    if at >= scope["expires"]:
        return "expired", None
    # The stored target grant cannot outlive access to the bound upstream archive.
    if "batch_sha256" in grant:
        batch = p3_pipeline._review(root, at)
        event["batch_sha256"] = batch.get("batch_sha256")
        if batch["status"] != "ready":
            return batch["status"], None
        if batch["batch_sha256"] != grant["batch_sha256"]:
            return "batch_changed", None
    try:
        public = _get(db, grant["snapshot_sha256"])
        _get(db, grant["trace_sha256"])
    except ValueError:
        return "evidence_gap", None
    result = dict(
        schema="journal.share.v1",
        mode="synthetic",
        issued=grant["seq"],
        access=event["seq"],
        accessed_at=at,
        starts=scope["starts"],
        expires=scope["expires"],
        snapshot=public,
    )
    event["result_sha256"] = digest(encode(result))
    return "allowed", result


def process(root, key, action, **fields):
    """A denied request commits its audit record, then raises without disclosing the reason."""
    uri = (root / "sharing.sqlite").resolve().as_uri() + "?mode=rw"
    with closing(sqlite3.connect(uri, uri=True)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        secret = (root / "seal.key").read_bytes()
        policy, history = _history(db, secret)
        fingerprint = digest(key)
        actor = next((k for k, v in policy.items() if hmac.compare_digest(fingerprint, v)), "unknown")
        at = _now()
        _utc(at)
        if history and at < history[-1]["at"]:
            raise ValueError("local clock moved backwards")
        event = dict(
            seq=len(history) + 1,
            at=at,
            actor=actor,
            action=action if action in FIELDS else "unknown",
            request=_request(action, fields),
            previous=history[-1]["hash"] if history else None,
        )
        decision, result = _decision(root, db, event, policy, history)
        event["decision"] = decision
        raw = encode(event)
        head = digest(raw)
        db.execute("INSERT INTO events VALUES(?,?)", (event["seq"], raw))
        db.execute("UPDATE state SET seal=? WHERE singleton=1", (_seal(secret, policy, head),))
        if decision == "allowed" and action == "audit":
            result.update(events=history + [event | dict(hash=head)], head=head)
    if decision != "allowed":
        raise PermissionError("access denied")
    return result
