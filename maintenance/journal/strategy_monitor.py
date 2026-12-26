"""Project verified paper histories onto the overview without changing any performance totals."""

from collections import defaultdict
from datetime import datetime, timezone

from .strategy_history import read
from .strategy_deviation import benchmark


def _audit(event):
    cmd = event["command"]
    at = datetime.fromisoformat(event["at"]).astimezone(timezone.utc)
    return dict(
        action=cmd["action"],
        actor=cmd["actor"],
        note=cmd["note"],
        at=at.isoformat(),
        head=event["head"],
        session=event["result"].get("last_session") if cmd["action"] == "step" else None,
    )


def _rows(hist):
    # Index by run, never by the most recent operation across a whole strategy.
    events = defaultdict(list)
    versions = defaultdict(list)
    by_version = defaultdict(list)
    for event in hist.events.values():
        cmd = event["command"]
        if cmd["run"] is None:
            versions[cmd["version"]].append(_audit(event))
        else:
            events[cmd["run"]].append(_audit(event))
    for run in hist.runs.values():
        by_version[run.spec.version].append(run)
    for version, spec in hist.versions.items():
        d = spec.decision
        for run in by_version[version] or [None]:
            log = events[run.run_id] if run else []
            last = next((e for e in reversed(log) if e["action"] == "step"), None)
            summary = run.summary() if run else None
            yield dict(
                strategy_id=hist.scope["strategy_id"],
                version=version,
                head=hist.head,
                symbol=d["case_id"],
                retired=version in hist.retired,
                run_id=run.run_id if run else None,
                status=run.status if run else "unstarted",
                outcome=run.outcome if run else None,
                shares=run.shares if run else None,
                checked_at=last["at"] if last else None,
                last_session=summary["last_session"] if run else None,
                next_session=summary["next_session"] if run else None,
                checks=summary["next_checks"] if run else [],
                direction=d["direction"],
                stop=d["trade_stop"],
                threshold=d["invalidation_cents"],
                events=versions[version][:1] + log + versions[version][1:],
                verified_fills=[],
            )


def monitor(paths, heads, report=None, fills=None):
    if heads and len(heads) != len(paths):
        raise ValueError("supply one lifecycle head per directory")
    if not paths:
        return None
    if report and (report["mode"] != "paper" or report["account"]["time_zone"] != "UTC"):
        raise ValueError("lifecycle requires paper mode and UTC simulation timestamps")
    scope = report
    rows = []
    anchors = {}
    # A run ID is local to a history. Only point to an included row with matching
    # original CSV, strategy, version, decision, order, quantity and allocation.
    for path, head in zip(paths, heads or [None] * len(paths), strict=True):
        hist = read(path, head)
        if not hist.scope:
            raise ValueError("empty strategy history")
        scope = scope or hist.scope
        if any(scope[k] != hist.scope[k] for k in ("account_id", "portfolio_id")):
            raise ValueError("lifecycle account or portfolio mismatch")
        strategy = hist.scope["strategy_id"]
        if strategy in anchors:
            raise ValueError("duplicate lifecycle strategy")
        anchors[strategy] = hist.head
        for row in _rows(hist):
            if report and row["run_id"]:
                run = hist.runs[row["run_id"]]
                row["benchmark"] = benchmark(run, report["account"]["as_of"])
                for raw, expected in run.execution_rows():
                    fill = fills.get(expected["execution_id"]) if fills else None
                    if not fill or fill["raw"] != raw or len(fill["links"]) != 1:
                        continue
                    link = fill["links"][0]
                    if (link["strategy_id"], link["version"]) == (strategy, row["version"]) and all(
                        link[key] == value for key, value in expected.items()
                    ):
                        row["verified_fills"].append(fill["id"])
            rows.append(row)
    priority = ("running", "paused", "failed", "terminated", "completed", "unstarted", "archived")
    rows.sort(key=lambda row: (row["retired"], priority.index(row["status"]), row["strategy_id"]))
    return dict(account_id=scope["account_id"], portfolio_id=scope["portfolio_id"], heads=anchors, rows=rows)
