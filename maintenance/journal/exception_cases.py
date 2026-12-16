"""Open, assign, supplement, independently check and close local journal cases."""

from __future__ import annotations
import argparse
import csv
import json
from pathlib import Path
import sqlite3
import sys
from zoneinfo import ZoneInfoNotFoundError

from .case_checks import ROUTES
from .case_store import initialize, process
from .replay_thesis_evidence import _MAX_BYTES, _read_object
from .review_bundle import _publish_new_file


def _read(path: Path) -> bytes:
    with path.open("rb") as f:
        data = f.read(_MAX_BYTES + 1)
    if len(data) > _MAX_BYTES:
        raise ValueError("input exceeds 16 MiB")
    return data


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    init = commands.add_parser("init", help="Create a new private local workspace and role keys")
    init.add_argument("root", type=Path)
    init.add_argument("--members", type=Path, help="Optional JSON mapping member names to roles")
    for name in ("open", "assign", "submit", "return", "approve", "close", "show", "list"):
        sub = commands.add_parser(name)
        sub.add_argument("root", type=Path)
        sub.add_argument("--key", required=True, type=Path)
        if name == "list":
            continue
        sub.add_argument("case_id")
        if name != "open":
            sub.add_argument("--head", required=name != "show", help="Expected current event SHA256")
        if name == "show":
            sub.add_argument("--output-html", type=Path)
            sub.add_argument(
                "--export", type=Path, help="Recover the verified source and revisions in a new directory"
            )
            continue
        sub.add_argument("--request", required=True, help="Stable ID for this action and its retries")
        sub.add_argument("--note", required=True)
        if name in ("open", "submit"):
            sub.add_argument("--evidence", type=Path, required=True)
            sub.add_argument("--snapshot", type=Path)
        if name == "open":
            sub.add_argument("--kind", choices=sorted(ROUTES), required=True)
            sub.add_argument("--source", type=Path, required=True, help="Fixed CSV or independent calendar")
            sub.add_argument("--source-sha256", required=True)
            sub.add_argument("--as-of")
            sub.add_argument("--time-zone")
        if name == "assign":
            sub.add_argument("--owner", required=True)
        if name == "approve":
            sub.add_argument("--minutes", required=True, type=int, help="Approval validity in minutes")
    opts = vars(parser.parse_args())
    root = opts.pop("root")
    action = opts.pop("action")
    try:
        if action == "init":
            members = opts["members"]
            initialize(root, _read_object(_read(members), "members") if members else None)
            result = dict(status="initialized")
        else:
            key = _read(opts.pop("key"))
            case_id = opts.pop("case_id", None)
            head = opts.pop("head", None)
            if action == "list":
                result = process(root, key, None, "list")
            elif action == "show":
                result = process(root, key, case_id, head=head, export=opts["export"])
                if opts["output_html"]:
                    from .case_receipt import render

                    output = opts["output_html"]
                    if output.suffix.lower() != ".html":
                        raise ValueError("expected a new .html output")
                    _publish_new_file(output, render(result))
            else:
                request, note = opts.pop("request"), opts.pop("note")
                objects = {}
                for name in ("source", "evidence", "snapshot"):
                    path = opts.pop(name, None)
                    if path is not None:
                        objects[name] = _read(path)
                if action == "open":
                    opts["options"] = {k: opts.pop(k) for k in ("as_of", "time_zone")}
                    opts["options"] = {k: v for k, v in opts["options"].items() if v is not None}
                result = process(
                    root,
                    key,
                    case_id,
                    action,
                    head=head,
                    request=request,
                    note=note,
                    args=opts,
                    objects=objects,
                )
        print(json.dumps(result, indent=2))
    except (
        OSError,
        ValueError,
        ArithmeticError,
        sqlite3.Error,
        csv.Error,
        RecursionError,
        ZoneInfoNotFoundError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
