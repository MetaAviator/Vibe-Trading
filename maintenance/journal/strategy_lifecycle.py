"""CLI for confirmed, local paper strategies. All inputs are local files."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sqlite3
import sys

from .replay_thesis_evidence import _MAX_BYTES, _read_object
from .review_bundle import _publish_new_file
from .strategy_card import draft, encode, parse_intent, validate
from .strategy_history import ACTIONS, initialize, read, write


def _load(path):
    with path.open("rb") as stream:
        raw = stream.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("strategy input exceeds 16 MiB")
    return raw


def _args():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="action", required=True)
    for action in ("draft", "inspect", "init", "status", "log", "show", "open-case", *ACTIONS):
        op = sub.add_parser(action, allow_abbrev=False)
        if action == "open-case":
            op.add_argument("root", type=Path)
            for name in ("desk", "key", "evidence"):
                op.add_argument("--" + name, type=Path, required=True)
            for name in ("head", "run", "case-id", "request", "note"):
                op.add_argument("--" + name, required=True)
            continue
        if action == "draft":
            group = op.add_mutually_exclusive_group(required=True)
            group.add_argument("--intent")
            group.add_argument("--decision", type=Path)
            for name in ("account", "portfolio", "strategy"):
                op.add_argument("--" + name, required=True)
            op.add_argument("--output", required=True, type=Path)
        if action not in ("draft", "inspect"):
            op.add_argument("root", type=Path)
        if action in ("inspect", "confirm", "draft"):
            for name in ("snapshot", "calendar") + (("card",) if action != "draft" else ()):
                op.add_argument("--" + name, type=Path, required=True)
        if action not in ("init", "draft", "inspect"):
            op.add_argument("--head", required=action in ACTIONS and action != "confirm")
        if action in ACTIONS:
            for name in ("request", "actor", "note"):
                op.add_argument("--" + name, required=True)
        if action in ("confirm", "start", "retire"):
            op.add_argument("--version", required=True)
        if action == "show" or (action in ACTIONS and action not in ("confirm", "retire")):
            op.add_argument("--run", required=True)
        if action == "show":
            op.add_argument("--export", type=Path)
            op.add_argument("--output-html", type=Path)
    return p.parse_args()


def execute(a):
    if a.action == "open-case":
        from .strategy_case import open_case

        return open_case(
            a.root, a.head, a.run, a.desk, _load(a.key), a.case_id, _load(a.evidence), a.request, a.note
        )
    if a.action == "init":
        initialize(a.root)
        return dict(head=None)
    files = {}
    if a.action in ("draft", "inspect", "confirm"):
        snapshot = _load(a.snapshot)
        calendar = _load(a.calendar)
        if a.action == "draft":
            d = (
                parse_intent(a.intent, snapshot)
                if a.intent is not None
                else _read_object(_load(a.decision), "decision")
            )
            card = draft(d, calendar, strategy_id=a.strategy, portfolio_id=a.portfolio, account_id=a.account)
            raw = (json.dumps(card, ensure_ascii=False, indent=2) + "\n").encode()
        else:
            raw = _load(a.card)
        if a.action != "confirm":
            spec = validate(raw, snapshot, calendar)
            if a.action == "draft":
                _publish_new_file(a.output, raw)
            return dict(card=spec.card, version=spec.version, confirmed=False)
        files = dict(card=raw, snapshot=snapshot, calendar=calendar)
    if a.action in ("status", "log", "show"):
        hist = read(a.root, a.head)
        if a.action == "status":
            return hist.summary()
        if a.action == "log":
            return dict(head=hist.head, events=list(hist.events.values()))
        report, artifacts = hist.report(a.run)
        if a.export:
            a.export.mkdir(mode=0o700, parents=True, exist_ok=False)
            for name, payload in {**artifacts, "run.json": encode(report)}.items():
                _publish_new_file(a.export / name, payload)
        if a.output_html:
            from .strategy_receipt import render

            _publish_new_file(a.output_html, render(report))
        return dict(head=hist.head, report=report)
    return write(
        a.root,
        a.action,
        request=a.request,
        actor=a.actor,
        note=a.note,
        head=a.head,
        run=getattr(a, "run", None),
        version=getattr(a, "version", None),
        files=files,
    )


def main():
    try:
        result = execute(_args())
        sys.stdout.buffer.write((json.dumps(result, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
        return 0
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, OverflowError, RecursionError) as err:
        print(f"strategy: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
