"""Append-only strategy workspace with local replay and optimistic concurrency."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3

from .replay_thesis_evidence import _read_object
from .strategy_card import Version, digest, encode, validate
from .strategy_simulation import Run

ACTIONS = ("confirm", "start", "step", "pause", "resume", "terminate", "fail", "archive", "retire")


def _need(ok, msg):
    if not ok:
        raise ValueError(msg)


def _identifier(value):
    _need(
        isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}", value),
        "invalid identifier",
    )


def _blob(db, key):
    row = db.execute("SELECT payload FROM objects WHERE digest=?", (key,)).fetchone()
    _need(row and digest(row[0]) == key, "missing or changed version evidence")
    return row[0]


class History:
    def __init__(self):
        self.head = None
        self.at = None
        self.scope = None
        self.versions: dict[str, Version] = {}
        self.retired = set()
        self.runs: dict[str, Run] = {}
        self.events = {}

    def apply(self, db, cmd, at):
        _need(cmd["prior"] == self.head, "stale history head")
        stamp = datetime.fromisoformat(at)
        _need(stamp.tzinfo is not None and (self.at is None or self.at <= stamp), "invalid chronology")
        self.at = stamp
        action = cmd["action"]
        run = cmd["run"]
        key = cmd["version"]
        refs = cmd["refs"]
        _need(action in ACTIONS, "unknown operation")
        _identifier(cmd["actor"])
        _identifier(cmd["request"])
        note = cmd["note"]
        _need(isinstance(note, str) and note.strip() and len(note) <= 512, "supply a short audit note")
        _need(cmd["request"] not in self.events, "duplicate request")
        if action in ("confirm", "retire"):
            _need(run is None, "unexpected run")
        else:
            _identifier(run)
        if action == "confirm":
            _need(set(refs) == {"card", "snapshot", "calendar"}, "supply card, snapshot and calendar")
            spec = validate(*(_blob(db, refs[k]) for k in ("card", "snapshot", "calendar")))
            _need(key == spec.version, "confirm the inspected version SHA256")
            _need(key not in self.versions, "version already confirmed")
            scope = {k: spec.card[k] for k in ("account_id", "portfolio_id", "strategy_id")}
            _need(self.scope in (None, scope), "strategy scope changed")
            self.scope = scope
            self.versions[key] = spec
            return dict(version=key, status="confirmed")
        _need(not refs, "unexpected evidence")
        if action in ("start", "retire"):
            _need(key in self.versions and key not in self.retired, "unknown or retired version")
            if action == "retire":
                _need(
                    all(r.status == "archived" or r.spec.version != key for r in self.runs.values()),
                    "archive all runs of this version first",
                )
                self.retired.add(key)
                return dict(version=key, status="retired")
            _need(run not in self.runs, "duplicate run")
            self.runs[run] = Run(run, self.versions[key])
        else:
            _need(key is None and run in self.runs, "supply an existing run only")
            self.runs[run].transition(action)
        return self.runs[run].summary()

    def record(self, cmd, result, at, head):
        self.head = head
        self.events[cmd["request"]] = dict(command=cmd, result=result, at=at, head=head)

    def summary(self):
        return dict(
            scope=self.scope,
            head=self.head,
            versions=[
                dict(
                    version=k,
                    status="retired" if k in self.retired else "confirmed",
                    decision_sha256=digest(encode(v.decision)),
                )
                for k, v in self.versions.items()
            ],
            runs=[r.summary() for r in self.runs.values()],
        )

    def report(self, run):
        _need(run in self.runs, "unknown run")
        selected = self.runs[run]
        files = selected.artifacts()
        events = [
            e
            for e in self.events.values()
            if e["command"]["run"] == run
            or (e["command"]["action"] == "confirm" and e["command"]["version"] == selected.spec.version)
        ]
        return (
            dict(
                card=selected.spec.card,
                run=selected.summary(),
                events=events,
                artifacts={name: digest(raw) for name, raw in files.items()},
            ),
            files,
        )


def _load(db):
    hist = History()
    for seq, payload, head in db.execute("SELECT seq,payload,digest FROM events ORDER BY seq"):
        _need(seq == len(hist.events) + 1 and digest(payload) == head, "changed event history")
        event = _read_object(payload, "strategy event")
        cmd = event["command"]
        result = hist.apply(db, cmd, event["at"])
        _need(encode(result) == encode(event["result"]), "recorded result differs from replay")
        hist.record(cmd, result, event["at"], head)
    return hist


def initialize(root: Path):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    with closing(sqlite3.connect(root / "strategy.sqlite")) as db:
        db.executescript("""
            CREATE TABLE objects (digest TEXT PRIMARY KEY, payload BLOB NOT NULL);
            CREATE TABLE events (seq INTEGER PRIMARY KEY, payload BLOB NOT NULL, digest TEXT NOT NULL);
        """)


def _connect(root, mode):
    return sqlite3.connect((root / "strategy.sqlite").resolve().as_uri() + "?mode=" + mode, uri=True)


def read(root: Path, head: str | None = None) -> History:
    with closing(_connect(root, "ro")) as db, db:
        db.execute("BEGIN")
        hist = _load(db)
        _need(head is None or head == hist.head, "unexpected history head")
        return hist


def write(
    root: Path,
    action: str,
    *,
    request: str,
    actor: str,
    note: str,
    head: str | None = None,
    run: str | None = None,
    version: str | None = None,
    files: dict[str, bytes] | None = None,
):
    files = files or {}
    refs = {k: digest(v) for k, v in files.items()}
    cmd = dict(
        action=action,
        request=request,
        actor=actor,
        note=note,
        prior=head,
        run=run,
        version=version,
        refs=refs,
    )
    with closing(_connect(root, "rw")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        hist = _load(db)
        if request in hist.events:
            old = hist.events[request]
            _need(encode(cmd) == encode(old["command"]), "request already used for different input")
            return dict(retry=True, applied_head=old["head"], **hist.summary())
        for name, raw in files.items():
            db.execute("INSERT OR IGNORE INTO objects VALUES(?,?)", (refs[name], raw))
        at = datetime.now(timezone.utc).isoformat()
        result = hist.apply(db, cmd, at)
        payload = encode(dict(command=cmd, at=at, result=result))
        new = digest(payload)
        db.execute("INSERT INTO events VALUES(?,?,?)", (len(hist.events) + 1, payload, new))
        hist.record(cmd, result, at, new)
        return dict(retry=False, applied_head=new, **hist.summary())
