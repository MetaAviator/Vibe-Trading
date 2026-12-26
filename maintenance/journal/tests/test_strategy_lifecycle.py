"""Paper-only strategy version, execution, retry and independent verification contracts."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import sqlite3
import subprocess
import sys

import pytest

from maintenance.journal.examples.lifecycle_trial import DATES, INTENT, SNAPSHOT, trial
from maintenance.journal.strategy_card import digest, draft, encode, parse_intent, validate
from maintenance.journal.strategy_history import initialize, read, write
from maintenance.journal.strategy_receipt import render
from maintenance.journal.strategy_simulation import Run


def inputs(intent=INTENT, snapshot=SNAPSHOT, dates=DATES):
    snap, calendar = encode(snapshot), encode(dates)
    card = draft(
        parse_intent(intent, snap), calendar, account_id="demo", portfolio_id="main", strategy_id="s"
    )
    return dict(card=encode(card), snapshot=snap, calendar=calendar)


def spec(**options):
    files = inputs(**options)
    return validate(files["card"], files["snapshot"], files["calendar"])


class Desk:
    def __init__(self, root):
        self.root = root
        self.head = None
        self.n = 0
        initialize(root)

    def act(self, action, **args):
        self.n += 1
        if action not in ("retire", "confirm"):
            args.setdefault("run", "r")
        out = write(
            self.root, action, head=self.head, request=f"q{self.n}", actor="local", note="test", **args
        )
        self.head = out["head"]
        return out

    def confirm(self, **options):
        files = inputs(**options)
        v = digest(files["card"])
        self.act("confirm", files=files, version=v)
        return v

    def report(self, run="r"):
        return read(self.root, self.head).report(run)


@pytest.fixture
def desk(tmp_path):
    d = Desk(tmp_path / "desk")
    d.v = d.confirm()
    d.act("start", version=d.v)
    return d


@pytest.mark.parametrize("change", ["实盘", "含附加条件", "止损", "symbol", "cutoff", "empty"])
def test_no_partial_language_matches(change):
    text = {
        "实盘": "实盘" + INTENT,
        "含附加条件": INTENT + "，同时卖出另一个标的",
        "止损": INTENT.replace("98.00", "97.00"),
        "symbol": INTENT.replace("AAA", "BBB"),
        "cutoff": INTENT.replace("-05", "-06"),
        "empty": "AAA 看涨",
    }[change]
    with pytest.raises(ValueError):
        inputs(text)


def test_missing_parameters_do_not_start(tmp_path):
    files = inputs()
    doc = json.loads(files["card"])
    del doc["decision"]["sessions"], doc["decision"]["trade_stop"]
    files["card"] = encode(doc)
    d = Desk(tmp_path / "d")
    with pytest.raises(ValueError, match=r"decision.sessions.*decision.trade_stop"):
        d.act("confirm", version=digest(files["card"]), files=files)
    assert not read(d.root).versions
    with pytest.raises(ValueError, match="unknown"):
        d.act("start", version=digest(files["card"]))


@pytest.mark.parametrize(
    "key,value",
    [
        ("mode", "live"),
        ("mode", "backtest"),
        ("rules", {}),
        ("strategy_id", "../a"),
        ("broker", "x"),
        ("account_id", True),
    ],
)
def test_card_contract(key, value):
    files = inputs()
    card = json.loads(files["card"])
    card[key] = value
    with pytest.raises(ValueError):
        validate(encode(card), files["snapshot"], files["calendar"])


def test_inspected_version_required_and_stable(tmp_path):
    d = Desk(tmp_path / "db")
    files = inputs()
    v = digest(files["card"])
    files["card"] = json.dumps(json.loads(files["card"]), indent=2).encode()
    assert validate(files["card"], files["snapshot"], files["calendar"]).version == v
    with pytest.raises(ValueError, match="inspected"):
        d.act("confirm", files=inputs(INTENT.replace("99.00", "99.50")), version=v)
    d.act("confirm", files=files, version=v)
    with pytest.raises(ValueError, match="already"):
        d.confirm()
    altered = json.loads(files["card"])
    altered["portfolio_id"] = "other"
    files["card"] = encode(altered)
    with pytest.raises(ValueError, match="scope"):
        d.act("confirm", files=files, version=digest(files["card"]))


@pytest.mark.parametrize("key", ["calendar", "snapshot"])
def test_original_digests_checked(key):
    files = inputs()
    files[key] += b" "
    with pytest.raises(ValueError, match="SHA256"):
        validate(files["card"], files["snapshot"], files["calendar"])


def test_gaps_truncation_and_duplicate_dates():
    with pytest.raises(ValueError, match="expected trading session"):
        spec(dates=[DATES[0], DATES[2], "2026-01-08", "2026-01-09"])
    with pytest.raises(ValueError, match="all sessions"):
        spec(snapshot=dict(SNAPSHOT, bars=SNAPSHOT["bars"][:-1]))
    with pytest.raises(ValueError, match="duplicate"):
        spec(snapshot=dict(SNAPSHOT, bars=SNAPSHOT["bars"] + [SNAPSHOT["bars"][-1]]))
    with pytest.raises(ValueError, match="strictly increase"):
        spec(dates=DATES + DATES)


def test_pause_resume_finish_and_attribution(desk):
    assert desk.act("step")["runs"][0]["simulation"]["shares_at_horizon"] == 50
    desk.act("pause")
    old = desk.report()
    with pytest.raises(ValueError, match="paused"):
        desk.act("step")
    assert desk.report() == old
    assert not {"snapshot.json", "review.json"} & old[1].keys()
    assert old[0]["run"]["next_session"] == DATES[2]
    assert old[0]["run"]["next_checks"] == ["trade_stop", "close_invalidation", "mark_close"]
    assert old[0]["run"]["last_close_cents"] == 10100
    desk.act("resume")
    assert desk.act("step")["runs"][0]["last_session"] == DATES[2]
    desk.act("step")
    desk.act("archive")
    r, files = desk.report()
    assert r["run"]["outcome"] == "completed"
    assert r["run"]["simulation"]["pnl_cents"] == "-15000"
    assert r["run"]["invalidated_on"] == DATES[-1]
    assert json.loads(files["review.json"])["simulation"] == r["run"]["simulation"]
    manifest = json.loads(files["allocations.json"])
    assert manifest["runs"] == [dict(strategy_id="s", version=desk.v, run_id="r")]
    assert manifest["allocations"][0]["decision_id"] == digest(files["decision.json"])
    assert json.loads(files["attribution.json"])["account"]["history"]["net_usd"] == "-150.00"
    assert [e["command"]["action"] for e in r["events"]] == [
        "confirm",
        "start",
        "step",
        "pause",
        "resume",
        "step",
        "step",
        "archive",
    ]


def test_early_termination_retains_shares_and_old_run_replays(desk):
    desk.act("step")
    desk.act("pause")
    desk.act("terminate")
    with pytest.raises(ValueError, match="archive"):
        desk.act("retire", version=desk.v)
    desk.act("archive")
    original = desk.report()
    r, files = original
    assert r["run"]["outcome"] == "terminated" and r["run"]["simulation"]["shares_at_horizon"] == 50
    assert json.loads(files["attribution.json"])["account"]["history"]["count"] == 0
    assert "review.json" not in files
    desk.act("retire", version=desk.v)
    with pytest.raises(ValueError, match="retired"):
        desk.act("start", version=desk.v, run="next")
    version = desk.confirm(intent=INTENT.replace("次日开盘做多", "仅观察"))
    assert version != desk.v
    desk.act("start", run="other", version=version)
    for i in range(3):
        desk.act("step", run="other")
    assert "fills.csv" not in desk.report("other")[1]
    assert original == desk.report()


def test_revise_mid_run_and_start_second_task(desk):
    desk.act("step")
    v = desk.confirm(intent=INTENT.replace("3 个", "1 个"))
    desk.act("start", run="new", version=v)
    desk.act("step", run="new")
    assert desk.report("new")[0]["run"]["status"] == "completed"
    assert desk.report()[0]["run"]["status"] == "running"
    assert desk.report()[0]["run"]["version"] == desk.v
    with pytest.raises(ValueError, match="duplicate"):
        desk.act("start", version=v)


@pytest.mark.parametrize(
    "before,invalid",
    [
        ([], "archive"),
        ([], "resume"),
        (["pause"], "pause"),
        (["terminate"], "step"),
        (["terminate"], "resume"),
        (["step"] * 3, "terminate"),
        (["step"] * 3, "step"),
        (["terminate", "archive"], "resume"),
        (["terminate", "archive"], "archive"),
    ],
)
def test_forbidden_transitions(desk, before, invalid):
    for action in before:
        desk.act(action)
    with pytest.raises(ValueError, match="cannot"):
        desk.act(invalid)
    assert read(desk.root).head == desk.head


@pytest.mark.parametrize(
    "opening,low,close,expected",
    [(98, 97, 98, []), (100, 98, 99, ["BUY", "SELL"]), (100, 99, 101, ["BUY"]), (500, 499, 500, [])],
)
def test_stop_entry_and_rejection(opening, low, close, expected):
    snapshot = deepcopy(SNAPSHOT)
    snapshot["bars"][1].update(open=opening, low=low, close=close, high=max(opening, close))
    run = Run("test", spec(snapshot=snapshot))
    run.transition("step")
    assert [f["side"] for f in run.fills] == expected
    assert run.rejected == (not expected)
    run.artifacts()


def test_concurrent_retry_and_changed_payload(desk):
    params = dict(run="r", head=desk.head, request="step", actor="op", note="go")

    def step(_):
        return write(desk.root, "step", **params)

    with ThreadPoolExecutor(2) as pool:
        responses = list(pool.map(step, range(2)))
    assert sorted(r["retry"] for r in responses) == [False, True]
    desk.head = responses[0]["head"]
    desk.act("pause")
    again = step(0)
    assert again["retry"] and again["head"] == desk.head and again["runs"][0]["sessions_seen"] == 1
    with pytest.raises(ValueError, match="different input"):
        write(desk.root, "pause", **params)
    with pytest.raises(ValueError, match="stale"):
        write(desk.root, "step", **dict(params, request="other"))


def test_concurrent_distinct_advances(desk):
    def step(q):
        try:
            write(desk.root, "step", head=desk.head, run="r", request=q, actor="op", note="go")
            return "ok"
        except ValueError as error:
            return str(error)

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(step, ["a", "b"])) == ["ok", "stale history head"]
    assert read(desk.root).runs["r"].cursor == 1


@pytest.mark.parametrize("damage", ["object", "event", "result", "truncate"])
def test_tampering_and_external_pin(desk, damage):
    desk.act("step")
    with sqlite3.connect(desk.root / "strategy.sqlite") as db:
        if damage == "object":
            db.execute("UPDATE objects SET payload=x'20'")
        elif damage == "event":
            db.execute("UPDATE events SET payload=x'20' WHERE seq=1")
        elif damage == "truncate":
            db.execute("DELETE FROM events WHERE seq=3")
        else:
            obj = json.loads(db.execute("SELECT payload FROM events WHERE seq=3").fetchone()[0])
            obj["result"]["simulation"]["shares_at_horizon"] = 0
            data = encode(obj)
            db.execute("UPDATE events SET payload=?,digest=? WHERE seq=3", (data, digest(data)))
    with pytest.raises(ValueError):
        read(desk.root, desk.head)
    with pytest.raises(ValueError):
        desk.act("step")


def test_scriptless_escaped_output(desk):
    report, _ = desk.report()
    report["card"]["decision"]["reason"] = "<script>failure()</script>"
    page = render(report).decode()
    assert "<script" not in page and "&lt;script&gt;" in page and "default-src 'none'" in page


def test_subprocess_trial(tmp_path):
    root = tmp_path / "trial"
    status = trial(root)
    assert [r["outcome"] for r in status["runs"]] == ["terminated", "completed"]
    log = json.loads(
        subprocess.check_output(
            [
                sys.executable,
                "-BS",
                "-m",
                "maintenance.journal.strategy_lifecycle",
                "log",
                str(root / "desk"),
                "--head",
                status["head"],
            ]
        )
    )
    (retired,) = [e for e in log["events"] if e["command"]["action"] == "retire"]
    assert retired["at"] and retired["command"]["actor"] and retired["command"]["note"]
    assert (root / "full.html").is_file() and (root / "full" / "review.json").is_file()
    cmd = [
        sys.executable,
        "-BS",
        "-m",
        "maintenance.journal.strategy_lifecycle",
        "show",
        str(root / "desk"),
        "--run",
        "full",
        "--output-html",
        str(root / "full.html"),
    ]
    assert subprocess.run(cmd, capture_output=True).returncode == 2
