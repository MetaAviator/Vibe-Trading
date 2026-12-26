"""Status snapshots use the immutable lifecycle evidence, not performance inferences."""

import json
import sqlite3

import pytest

from maintenance.journal.examples.lifecycle_trial import DATES, INTENT, SNAPSHOT
from maintenance.journal.examples.monitor_trial import trial
from maintenance.journal.overview_receipt import render
from maintenance.journal.strategy_card import digest, draft, encode, parse_intent
from maintenance.journal.strategy_history import initialize, read, write
from maintenance.journal.strategy_overview import build
from maintenance.journal.strategy_receipt import render as receipt


def confirm(path, **changes):
    initialize(path)
    snapshot, calendar = encode(SNAPSHOT), encode(DATES)
    decision = parse_intent(INTENT, snapshot)
    decision.update(changes)
    card = encode(draft(decision, calendar, account_id="paper", portfolio_id="sample", strategy_id="alpha"))
    files = dict(snapshot=snapshot, calendar=calendar, card=card)
    write(path, "confirm", request="confirm", actor="test", note="confirm", version=digest(card), files=files)
    return digest(card)


def act(path, action, **kwargs):
    hist = read(path)
    return write(
        path,
        action,
        request=f"req{len(hist.events)}",
        head=hist.head,
        actor="test",
        run=None if action == "retire" else "demo",
        note=kwargs.pop("note", "test"),
        **kwargs,
    )


def row(path):
    return build(lifecycle=[path])["monitor"]["rows"][0]


def test_unstarted_retired_has_no_fake_checks_or_positions(tmp_path):
    path = tmp_path / "desk"
    v = confirm(path)
    assert row(path)["status"] == "unstarted"
    act(path, "retire", version=v)
    data = row(path)
    assert data["retired"] and data["shares"] is None and data["checked_at"] is None
    assert not data["checks"] and data["next_session"] is None
    page = render(build(lifecycle=[path])).decode()
    assert "已停用" in page and "尚未检查" in page and "0 股" not in page
    assert 'id="comparison"' not in page and str(path) not in page


@pytest.mark.parametrize("paused", [True, False])
def test_failure_freezes_run_and_survives_retirement(tmp_path, paused):
    path = tmp_path / "desk"
    v = confirm(path)
    act(path, "start", version=v)
    assert row(path)["checks"][0] == "next_open_entry" and not row(path)["checked_at"]
    act(path, "step")
    checked = list(read(path).events.values())[-1]["at"]
    if paused:
        act(path, "pause")
        with pytest.raises(ValueError, match="paused"):
            act(path, "step")
        assert row(path)["status"] == "paused"
    with pytest.raises(ValueError, match="note"):
        act(path, "fail", note=" ")
    before = read(path)
    note = "<script>bad</script>"
    out = act(path, "fail", note=note)
    retry = write(
        path,
        "fail",
        actor="test",
        head=before.head,
        run="demo",
        note=note,
        request=f"req{len(before.events)}",
    )
    assert retry["retry"] and retry["head"] == out["head"]
    assert row(path)["status"] == "failed"
    for action in ("step", "pause", "resume", "terminate", "fail"):
        with pytest.raises(ValueError, match="failed"):
            act(path, action)
    act(path, "archive")
    act(path, "retire", version=v)
    data = row(path)
    assert (data["status"], data["outcome"], data["retired"]) == ("archived", "failed", True)
    assert data["checked_at"] == checked and data["last_session"] == DATES[1]
    assert data["shares"] == 50 and not data["checks"] and not data["next_session"]
    report, files = read(path).report("demo")
    assert files["fills.csv"] == before.report("demo")[1]["fills.csv"]
    assert "review.json" not in files
    for html in (receipt(report), render(build(lifecycle=[path]))):
        assert "已失败" in html.decode() and b"&lt;script&gt;" in html and note.encode() not in html


def test_pass_and_invalidated_conditions(tmp_path):
    path = tmp_path / "desk"
    v = confirm(path, decision="pass", direction="down", invalidation_cents=10100)
    act(path, "start", version=v)
    assert "收盘价 ≥ 101.00" in render(build(lifecycle=[path])).decode()
    act(path, "step")
    act(path, "pause")
    assert row(path)["checks"] == ["mark_close"]
    checked = row(path)["checked_at"]
    act(path, "resume")
    assert row(path)["next_session"] == DATES[2] and row(path)["checked_at"] == checked
    act(path, "step")
    act(path, "step")
    assert row(path)["status"] == "completed" and not row(path)["checks"]
    with pytest.raises(ValueError, match="completed"):
        act(path, "fail")


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("demo") / "trial"
    result = trial(root)
    return dict(
        source=(root / "full/fills.csv").read_bytes(),
        manifest=(root / "full/allocations.json").read_bytes(),
        lifecycle=[root / "desk", root / "beta"],
        lifecycle_head=list(result["lifecycle_heads"].values()),
        as_of="2026-01-08 23:59:59",
        time_zone="UTC",
        opening_flat=True,
    )


def test_six_histories_two_verified_fills_one_performance_sample(demo):
    view = build(**demo)
    rows = {r["run_id"]: r for r in view["monitor"]["rows"]}
    assert len(rows) == 6 and rows["full"]["verified_fills"] == ["full.1", "full.2"]
    assert rows["early"]["retired"] and rows["early"]["outcome"] == "terminated"
    assert rows["hold"]["next_session"] == DATES[2] and rows["daily"]["next_session"] == DATES[3]
    assert rows["failed"]["shares"] == rows["early"]["shares"] == 50
    plain = build(**{k: v for k, v in demo.items() if not k.startswith("lifecycle")})
    assert view["report"] == plain["report"] and plain["report"]["attributed"]["history"]["count"] == 1
    html = render(view).decode()
    assert "恢复后 · 2026-01-07" in html and "最低价 ≤ 98.00" in html and "收盘价 ≤ 99.00" in html
    assert html.count('href="#run-') == 5  # four fill links plus the rule comparison
    earlier = build(**{**demo, "as_of": "2026-01-08 00:00:01"})
    full = next(r for r in earlier["monitor"]["rows"] if r["run_id"] == "full")
    assert full["shares"] == 0 and full["verified_fills"] == ["full.1"]
    assert earlier["report"]["account"]["open"][0]["remaining_quantity_exact"] == "50"
    assert b"full.2" not in render(earlier)


@pytest.mark.parametrize("field", ["strategy_id", "version", "decision_id", "order_id", "raw", "missing"])
def test_never_link_by_run_id_alone(demo, field):
    doc = json.loads(demo["manifest"])
    source = demo["source"]
    if field in ("strategy_id", "version"):
        doc["runs"][0][field] = "other"
    elif field == "raw":
        source = source.replace(b"100.00,", b"100.000,")
        doc["source_sha256"] = digest(source)
    elif field == "missing":
        doc["allocations"].pop(0)
    else:
        doc["allocations"][0][field] = "other"
    view = build(**{**demo, "source": source, "manifest": encode(doc)})
    assert all("full.1" not in r["verified_fills"] for r in view["monitor"]["rows"])
    if field == "missing":
        assert "full.1" in view["gaps"] and b'href="#supplement"' in render(view)


@pytest.mark.parametrize(
    "field,value",
    [("mode", "synthetic"), ("mode", "backtest"), ("account_id", "other"), ("portfolio_id", "other")],
)
def test_reject_cross_scope(demo, field, value):
    doc = json.loads(demo["manifest"])
    doc[field] = value
    with pytest.raises(ValueError, match="lifecycle"):
        build(**{**demo, "manifest": encode(doc)})


def test_require_valid_inputs_and_history(demo, tmp_path):
    with pytest.raises(ValueError, match="UTC"):
        build(**{**demo, "time_zone": "Asia/Taipei"})
    with pytest.raises(ValueError, match="unexpected history head"):
        build(**{**demo, "lifecycle_head": demo["lifecycle_head"][::-1]})
    with pytest.raises(ValueError, match="one lifecycle head"):
        build(lifecycle=demo["lifecycle"], lifecycle_head=["not-enough"])
    with pytest.raises(ValueError, match="duplicate lifecycle"):
        build(lifecycle=demo["lifecycle"] * 2)
    with pytest.raises(ValueError, match="performance options"):
        build(lifecycle=demo["lifecycle"], desk=tmp_path)
    with pytest.raises(ValueError, match="opening-flat"):
        build(**{**demo, "opening_flat": False})
    path = tmp_path / "broken"
    confirm(path)
    with sqlite3.connect(path / "strategy.sqlite") as db:
        db.execute("UPDATE events SET digest='tampered'")
    db.close()
    with pytest.raises(ValueError, match="changed event history"):
        build(lifecycle=[path])
