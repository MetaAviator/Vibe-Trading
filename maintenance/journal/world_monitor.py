"""Offline reader for pinned World Monitor UNRATE captures and independent BLS receipts."""

import argparse
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import json
from pathlib import Path
import re
import sys

from .exception_cases import _read
from .portfolio_limits import _utc
from .strategy_card import digest, encode

QUERY = "https://api.worldmonitor.app/api/economic/v1/get-fred-series?series_id=UNRATE&limit=24"
ARCHIVE = "https://www.bls.gov/news.release/archives/empsit_"
SCHEMA = "journal.unrate.v1"


def _check(ok):
    if not ok:
        raise ValueError("invalid UNRATE evidence or capture contract")


def _unique(pairs):
    _check(len(pairs) == len(dict(pairs)))
    return dict(pairs)


def _json(raw):
    def reject(_):
        raise ValueError("invalid number")

    try:
        return json.loads(raw, object_pairs_hook=_unique, parse_float=Decimal, parse_constant=reject)
    except (RecursionError, InvalidOperation) as exc:
        raise ValueError("invalid capture JSON") from exc


def _fields(row, keys):
    _check(isinstance(row, dict) and set(row) == set(keys.split()))


def _month(s):
    _check(isinstance(s, str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}", s))
    d = date.fromisoformat(s + "-01")
    return d.year * 12 + d.month - 1


def _rate(value):
    _check(type(value) in (int, Decimal) and 0 <= value <= 100)
    rendered = format(value, ".1f")
    _check(Decimal(rendered) == value)
    return rendered


def _points(body):
    _check(isinstance(body, str))
    data = _json(body)
    _fields(data, "series")
    series = data["series"]
    _check(isinstance(series, dict))
    key = "seriesId" if "seriesId" in series else "series_id"
    _fields(series, key + " title units frequency observations")
    _check(isinstance(series["title"], str))
    _check(series[key] == "UNRATE" and series["frequency"] == "Monthly" and series["units"] == "Percent")
    rows = series["observations"]
    _check(isinstance(rows, list) and len(rows) <= 24)
    for i, point in enumerate(rows):
        _fields(point, "date value")
        day = point["date"]
        _check(isinstance(day, str) and day.endswith("-01"))
        _month(day[:-3])
        yield day[:-3], dict(pointer=f"/series/observations/{i}", date=day, value=_rate(point["value"]))


def _release(row, mode, months):
    _fields(row, "month value source locator occurred_at published_at obtained_at")
    month = row["month"]
    _check(month in months and row["locator"] in ("headline", "Table A"))
    for name in ("occurred_at", "published_at", "obtained_at"):
        if row[name] is not None:
            _utc(row[name])
            _check(row[name][:7] > month)
    public = row["published_at"]
    if public:
        _check(not row["obtained_at"] or public <= row["obtained_at"])
        _check(not row["occurred_at"] or row["occurred_at"] <= public)
    if mode == "synthetic":
        _check(row["source"] == "fixture:bls")
    else:
        _check(isinstance(row["source"], str) and row["source"].startswith(ARCHIVE))
        suffix = row["source"][len(ARCHIVE) :]
        _check(re.fullmatch(r"[0-9]{8}\.htm", suffix))
        if public:
            _check(suffix == _utc(public).strftime("%m%d%Y.htm"))
    return row | dict(value=_rate(row["value"]))


class Archive:
    def __init__(self, raw, expected):
        _check(digest(raw) == expected)
        doc = _json(raw.decode("utf-8"))
        _fields(doc, "schema mode start end query attempts releases")
        _check(doc["schema"] == SCHEMA and doc["mode"] in ("synthetic", "recorded") and doc["query"] == QUERY)
        self.mode = doc["mode"]
        start, end = _month(doc["start"]), _month(doc["end"])
        _check(0 <= end - start < 24)
        self.months = [f"{n//12:04d}-{n%12+1:02d}" for n in range(start, end + 1)]
        _check(isinstance(doc["releases"], list) and len(doc["releases"]) <= 96)
        self.releases = [_release(row, self.mode, self.months) for row in doc["releases"]]
        self.attempts = []
        _check(isinstance(doc["attempts"], list) and len(doc["attempts"]) <= 96)
        for i, row in enumerate(doc["attempts"]):
            _check(isinstance(row, dict))
            status = row.get("status")
            _check(status == "offline" or type(status) is int and status in (200, 403, 429))
            extra = {200: " body", 429: " retry_after"}.get(status, "")
            _fields(row, "at status" + extra)
            instant = _utc(row["at"])
            receipt = dict(at=row["at"], status=status, index=i)
            if status == 429:
                delay = row["retry_after"]
                _check(type(delay) is int and 0 <= delay <= 86400)
                receipt.update(retry_after=delay)
            if status == 200:
                body = row["body"]
                points = list(_points(body))
                _check(all(month < row["at"][:7] for month, _ in points))
                receipt.update(
                    sha256=digest(body.encode()),
                    returned=len(points),
                    points=[p for m, p in points if m in self.months],
                )
            if self.attempts:
                prev = self.attempts[-1]
                _check(instant >= _utc(prev["at"]) + timedelta(seconds=prev.get("retry_after", 0)))
            self.attempts.append(receipt)

    def at(self, stamp):
        """Gate each side independently. Never infer publication from a series date."""
        _utc(stamp)
        attempts = [a for a in self.attempts if a["at"] <= stamp]
        history = [
            dict(r, index=i, sha256=digest(encode(r)))
            for i, r in enumerate(self.releases)
            if r["obtained_at"] and r["obtained_at"] <= stamp
        ]
        events = {}
        gaps = {}
        duplicates = 0
        for month in self.months:
            sources = [r for r in history if r["month"] == month]
            points = [(a, p) for a in attempts for p in a.get("points", []) if p["date"][:7] == month]
            if not sources:
                gaps[month] = "no_release"
                continue
            if any(not r["published_at"] or not r["occurred_at"] for r in sources):
                gaps[month] = "unknown_time"
                continue
            public = max(r["published_at"] for r in sources)
            latest = [r for r in sources if r["published_at"] == public]
            if len({(r["value"], r["occurred_at"]) for r in latest}) != 1:
                gaps[month] = "conflict"
                continue
            release = min(latest, key=lambda r: r["obtained_at"])
            vintage = [(a, p) for a, p in points if a["at"] >= public]
            if not vintage:
                gaps[month] = "no_point"
                continue
            # A lagging cache may return the old number just after a revision.
            # Require a later clean observation, never resolve a tied conflict by row order.
            last_bad = max((a["at"] for a, p in vintage if p["value"] != release["value"]), default="")
            clean = [(a, p) for a, p in vintage if a["at"] > last_bad]
            if not clean:
                gaps[month] = "mismatch"
                continue
            duplicates += len(clean) - 1
            attempt, point = clean[0]
            key = f"wm-{month}-{public[:10]}-{public[11:19].replace(':','')}-{attempt['index']}"
            events[key] = dict(
                event_id=key,
                kind="macro",
                target="UNRATE",
                month=month,
                occurred_at=release["occurred_at"],
                published_at=public,
                obtained_at=max(attempt["at"], release["obtained_at"]),
                detail=f'{month} 美国失业率 {release["value"]}%（季调）',
                ref=dict(
                    mode=self.mode,
                    release=release,
                    query=QUERY,
                    at=attempt["at"],
                    attempt=attempt["index"],
                    sha256=attempt["sha256"],
                    point=point,
                ),
            )
        # Keep unverified numbers in the pinned archive, outside both reports.
        audit = [{k: v for k, v in a.items() if k != "points"} for a in attempts]
        history = [{k: v for k, v in r.items() if k != "value"} for r in history]
        return dict(
            mode=self.mode,
            as_of=stamp,
            query=QUERY,
            months=self.months,
            attempts=audit,
            releases=history,
            duplicates=duplicates,
            gaps=gaps,
            events=events,
        )


def options(parser):
    parser.add_argument("--macro", type=Path, help="pinned local UNRATE archive")
    parser.add_argument("--macro-sha256")


def load(path, expected):
    if path is None and expected is None:
        return None
    if path is None or not expected:
        raise ValueError("supply both --macro and --macro-sha256")
    return Archive(_read(path), expected)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args(argv)
    try:
        report = load(args.archive, args.sha256).at(args.as_of)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 2
    print(encode(report).decode())
    return int(bool(report["gaps"]))


if __name__ == "__main__":
    sys.exit(main())
