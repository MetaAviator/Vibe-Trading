"""Point-in-time UNRATE evidence must never change financial or permission decisions."""

import json

import pytest

from maintenance.journal import world_monitor as wm
from maintenance.journal.cross_market import _compare
from maintenance.journal.examples.cross_market_trial import sample as feed
from maintenance.journal.examples.macro_trial import CASES, MONTH, sample, trial
from maintenance.journal.examples.portfolio_trial import AS_OF
from maintenance.journal.examples.scope_trial import _demo
from maintenance.journal.strategy_card import digest, encode


def archive(doc):
    raw = encode(doc)
    return wm.Archive(raw, digest(raw))


def test_revision_visibility_and_no_retroactive_overwrite():
    a = archive(sample("revision"))
    initial = a.at("2026-01-05T13:31:00Z")
    assert initial == archive(sample("normal")).at(initial["as_of"])
    assert len(initial["attempts"]) == len(initial["releases"]) == 1
    assert b"5.2" not in encode(initial)
    assert a.at("2026-01-06T13:30:01Z")["gaps"] == {MONTH: "no_point"}
    current = a.at("2026-01-06T13:31:00Z")
    assert len(current["events"]) == 1
    assert not initial["events"].keys() & current["events"].keys()
    event = next(iter(current["events"].values()))
    assert event["ref"]["point"]["value"] == "5.2"
    assert event["obtained_at"] == current["as_of"]


def test_earliest_joint_receipt_and_replay():
    single = archive(sample("normal")).at(AS_OF)
    for name in ("duplicate", "offline"):
        view = archive(sample(name)).at(AS_OF)
        assert view["events"] == single["events"]
        assert view["duplicates"] == int(name == "duplicate")
    doc = sample("normal")
    doc["releases"][0]["obtained_at"] = "2026-01-07T12:00:00Z"
    a = archive(doc)
    assert not a.at("2026-01-07T11:59:59Z")["events"]
    assert next(iter(a.at(AS_OF)["events"].values()))["obtained_at"] == "2026-01-07T12:00:00Z"


@pytest.mark.parametrize("field", ["occurred_at", "published_at", "obtained_at"])
def test_missing_clocks(field):
    doc = sample("normal")
    doc["releases"][0][field] = None
    view = archive(doc).at(AS_OF)
    assert not view["events"] and view["gaps"][MONTH] in ("no_release", "unknown_time")
    assert all("value" not in r for r in view["releases"])
    assert b"5.1" not in encode(view)


def test_conflicting_versions_and_old_snapshot():
    doc = sample("normal")
    doc["releases"][0]["value"] = 5.3
    assert archive(doc).at(AS_OF)["gaps"] == {MONTH: "mismatch"}
    doc["releases"].append(sample("normal")["releases"][0])
    assert archive(doc).at(AS_OF)["gaps"] == {MONTH: "conflict"}
    doc = sample("normal")
    doc["attempts"][0]["at"] = "2026-01-05T13:29:59Z"
    assert archive(doc).at(AS_OF)["gaps"] == {MONTH: "no_point"}


def test_retry_window():
    doc = sample("limit")
    doc["attempts"].append(sample("normal")["attempts"][0])
    doc["attempts"][1]["at"] = "2026-01-05T13:32:59Z"
    with pytest.raises(ValueError):
        archive(doc)
    doc["attempts"][1]["at"] = "2026-01-05T13:33:00Z"
    a = archive(doc)
    view = a.at("2026-01-05T13:32:59Z")
    assert not view["events"] and view["attempts"][0]["retry_after"] == 120
    assert a.at(AS_OF)["events"]


@pytest.mark.parametrize(
    "old,new",
    [
        ("UNRATE", "CPIAUCSL"),
        ("Monthly", "Weekly"),
        ("Percent", "Index"),
        ("5.1", "true"),
        ("5.1", "NaN"),
        ("5.1", "101"),
        ("5.1", "5.19"),
        ("5.1", '5.1,"value":5.1'),
        ("2025-12-01", "2025-12-31"),
        ("2025-12-01", "2026-01-01"),
    ],
)
def test_reject_bad_provider_record(old, new):
    doc = sample("normal")
    a = doc["attempts"][0]
    a["body"] = a["body"].replace(old, new)
    with pytest.raises(ValueError):
        archive(doc)


def test_pin_and_cli(tmp_path, capsys):
    p = tmp_path / "sample"
    raw = encode(sample("partial"))
    p.write_bytes(raw)
    args = [str(p), "--sha256", digest(raw), "--as-of", AS_OF]
    assert wm.main(args) == 1
    view = json.loads(capsys.readouterr().out)
    assert view["gaps"] == {"2025-11": "no_release"} and len(view["events"]) == 1
    p.write_bytes(raw + b"\n")
    assert wm.main(args) == 2
    with pytest.raises(ValueError):
        wm.load(p, None)
    with pytest.raises(ValueError):
        wm.load(None, digest(raw))


def test_recorded_denial_and_source_validation():
    doc = sample("normal")
    doc["mode"] = "recorded"
    doc["attempts"] = [dict(status=403, at=AS_OF)]
    with pytest.raises(ValueError):
        archive(doc)
    receipt = doc["releases"][0]
    receipt["source"] = wm.ARCHIVE + "01052026.htm"
    view = archive(doc).at(AS_OF)
    assert not view["events"] and view["attempts"][0]["status"] == 403
    receipt["source"] = wm.ARCHIVE + "01062026.htm"
    with pytest.raises(ValueError):
        archive(doc)
    receipt["source"] = wm.ARCHIVE + "01052026.htm"
    receipt["obtained_at"] = "2026-01-05T13:29:59Z"
    with pytest.raises(ValueError):
        archive(doc)


def test_demo_financial_isolation_and_links(tmp_path):
    root = tmp_path / "demo"
    trial(root)
    original = _compare(_demo(tmp_path / "desk", "identity"), feed("index"))
    baseline = json.loads((root / "normal-brief.json").read_bytes())
    baseline.pop("macro")
    for key in CASES:
        report = json.loads((root / f"{key}-market.json").read_bytes())
        brief = json.loads((root / f"{key}-brief.json").read_bytes())
        assert brief.pop("macro")["events"] == report["macro"]["events"]
        assert brief == baseline
        for field in ("positions", "markets", "combined", "visible_fees", "native", "complete", "counts"):
            assert report[field] == original[field]
        html = (root / f"{key}-market.html").read_text(encoding="utf-8")
        for row in report["fills"]:
            refs = [i for i in row["context"]["events"] if i.startswith("wm-")]
            expected = key not in ("limit", "unknown") and not (key == "late" and row["id"] == "north-T1")
            assert len(refs) == int(expected)
            for ref in refs:
                event = report["evidence"][ref]
                assert f'href="#source-{ref}"' in html and f'id="source-{ref}"' in html
                assert event["obtained_at"] <= row["executed_at"]
                revised = key == "revision" and row["executed_at"][:10] > "2026-01-05"
                assert event["ref"]["point"]["value"] == ("5.2" if revised else "5.1")


def test_stale_response_after_revision_requires_clean_recapture():
    doc = sample("revision")
    first, second = doc["attempts"]
    doc["attempts"].insert(1, first | dict(at=second["at"]))
    a = archive(doc)
    assert a.at(AS_OF)["gaps"] == {MONTH: "mismatch"}
    doc["attempts"].append(second | dict(at="2026-01-06T13:32:00Z"))
    a = archive(doc)
    assert a.at(second["at"])["gaps"] == {MONTH: "mismatch"}
    assert next(iter(a.at(AS_OF)["events"].values()))["obtained_at"] == "2026-01-06T13:32:00Z"


def test_multiple_months_and_outside_query_range():
    doc = sample("partial")
    a = doc["attempts"][0]
    body = json.loads(a["body"])
    body["series"]["observations"][:0] = [
        dict(date="2025-10-01", value=5.8),
        dict(date="2025-11-01", value=5.4),
    ]
    a["body"] = encode(body).decode()
    doc["releases"].append(doc["releases"][0] | dict(month="2025-11", value=5.4))
    view = archive(doc).at(AS_OF)
    assert view["attempts"][0]["returned"] == 3 and not view["gaps"]
    assert [e["ref"]["point"]["pointer"] for e in view["events"].values()] == [
        "/series/observations/1",
        "/series/observations/2",
    ]
    assert b"5.8" not in encode(view)
