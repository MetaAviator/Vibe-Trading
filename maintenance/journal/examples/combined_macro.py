"""Verify eight synthetic UNRATE archives against the current brief and authorized P3 executions."""

import argparse
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

from . import combined_p3, macro_trial
from .cross_market_trial import sample as market_feed
from .. import (
    brief_receipt,
    cross_market_receipt,
    preference_store,
    trader_brief,
    world_monitor,
)
from ..cross_market import _compare
from ..review_bundle import _read_bounded
from ..strategy_card import digest, encode

# Original eight inputs, eight market reports and eight macro sections of the pilot briefs.
FIXED_PILOT = "42bd102a1f573a4bc06754888a01b4fe380765f2bcc72eb191731236a09c3e56"
BRIEF = "baseline/market/scope/venue/brief"


def _brief(store, folder, original, archive):
    samples = Path(__file__).parent
    report = trader_brief.build(
        store,
        original["profile"]["trader"],
        _read_bounded(folder / "simulation/baseline/portfolio/index.input.json"),
        (samples / "strategy_fills.csv").read_bytes(),
        (samples / "strategy_allocations.json").read_bytes(),
        as_of=original["risk"]["as_of"],
        opening_flat=True,
        macro=archive,
    )
    if report != original | {"macro": report["macro"]}:
        raise ValueError("macro overlay changed the original brief")
    return report


def _trace(key, report, original, routes):
    # Remove only the macro overlay when comparing every original field, including trade context.
    base = dict(report)
    base.pop("macro")
    base["evidence"] = {i: e for i, e in report["evidence"].items() if e["kind"] != "macro"}
    base["fills"] = []
    result = {}
    for row in report["fills"]:
        ident = row["id"]
        ctx = dict(row["context"])
        gaps = ctx.pop("macro_gaps")
        events = [i for i in ctx["events"] if i not in base["evidence"]]
        ctx["events"] = [i for i in ctx["events"] if i in base["evidence"]]
        base["fills"].append(row | {"context": ctx})
        citations = {}
        for event in events:
            ref = report["evidence"][event]["ref"]
            citations[event] = dict(
                source=f"{key}-market.html#source-{event}",
                release=f'/releases/{ref["release"]["index"]}',
                body=f'/attempts/{ref["attempt"]}/body',
                point=ref["point"]["pointer"],
            )
        result[ident] = dict(
            at=row["executed_at"],
            fill=f"{key}-market.html#fill-{ident}",
            original=f"baseline/index.html#trade-{ident}",
            version=routes[ident]["version"],
            events=citations,
            gaps=gaps,
        )
    if base != original or result.keys() != routes.keys():
        raise ValueError("macro overlay changed the original executions or research")
    return result


def _reports(root, store):
    folder = root / BRIEF
    brief = json.loads(_read_bounded(folder / "index.json"))
    profile = brief["profile"]
    preference_store.initialize(store)
    for entry in profile["entries"]:
        preference_store.change(
            store,
            profile["trader"],
            "add",
            **(entry | {"revision": entry["revision"] - 1}),
        )
    ledger = json.loads(_read_bounded(root / "index/scope.json"))
    market = json.loads(_read_bounded(root / "index/market.json"))
    routes = json.loads(_read_bounded(root / "trace.json"))["fills"]
    files, pins, traces, rows = {}, {}, {}, []
    for key, label in macro_trial.CASES.items():
        raw = encode(macro_trial.sample(key))
        pin = digest(raw)
        archive = world_monitor.Archive(raw, pin)
        files[f"{key}.json"] = raw
        files[f"{key}.sha256"] = (pin + "\n").encode()
        current = _brief(store, folder, brief, archive)
        report = _compare(ledger, market_feed("index"), macro=archive)
        view = current["macro"]
        pins[f"{key}.json"] = pin
        pins[f"{key}-brief.json"] = digest(encode(view))
        pins[f"{key}-market.json"] = digest(encode(report))
        fills = _trace(key, report, market, routes)
        traces[key] = dict(
            archive=f"{key}.json",
            sha256=pin,
            brief=dict(
                at=view["as_of"],
                link=f"{key}-brief.html#macro",
                events=list(view["events"]),
                gaps=view["gaps"],
            ),
            market=dict(
                at=report["macro"]["as_of"],
                link=f"{key}-market.html#macro",
                events=list(report["macro"]["events"]),
                gaps=report["macro"]["gaps"],
            ),
            fills=fills,
        )
        pages = {
            "index": "全部场景",
            key + "-brief": label + " · 交易员简报",
            key + "-market": label + " · 成交时点",
            "baseline/" + BRIEF + "/index": "原组合简报",
            "baseline/index": "原组合逐笔证据",
        }
        for suffix, data, render, options in [
            ("brief", current, brief_receipt.render, {}),
            ("market", report, cross_market_receipt.render, {"owner": True}),
        ]:
            name = f"{key}-{suffix}"
            files[name + ".json"] = encode(data) + b"\n"
            files[name + ".html"] = render(data, name, pages, archive=key, **options)
        rows.append(macro_trial.case_card(key, label, view, report))
    if digest(encode(pins)) != FIXED_PILOT:
        raise ValueError("original macro evidence changed")
    files["index.html"] = macro_trial._index(rows, integrated=True)
    files["trace.json"] = encode(traces) + b"\n"
    return files


def _run(root, *, verify):
    if not verify:
        root.mkdir(mode=0o700, parents=True, exist_ok=False)
    parent = root / "baseline"
    if parent.is_symlink():
        raise ValueError("linked baseline")
    baseline = (combined_p3.verify if verify else combined_p3.trial)(parent)
    with TemporaryDirectory() as tmp:
        expected = _reports(parent, Path(tmp) / "profile")
    if not verify:
        for name, raw in expected.items():
            with (root / name).open("xb") as output:
                output.write(raw)
    if {p.name for p in root.iterdir()} != expected.keys() | {"baseline"}:
        raise ValueError("missing or extra macro evidence")
    files = {"baseline/" + k: v for k, v in baseline["files"].items()}
    for name, raw in expected.items():
        path = root / name
        if path.is_symlink() or not path.is_file() or _read_bounded(path) != raw:
            raise ValueError(f"macro evidence differs from replay: {name}")
        files[name] = digest(raw)
    return dict(p3_sha256=baseline["p3_sha256"], macro_sha256=digest(encode(files)), files=files)


def trial(root: Path):
    return _run(root, verify=False)


def verify(root: Path):
    return _run(root, verify=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--verify", action="store_true", help="recompute without modifying the evidence")
    args = parser.parse_args()
    try:
        result = _run(args.directory, verify=args.verify)
    except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
        print(f"macro trial: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
