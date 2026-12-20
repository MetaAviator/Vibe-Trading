"""Fixed synthetic observations for the offline reviewer. No trained assets in tests."""

from copy import deepcopy
from datetime import date, timedelta

import pytest

from maintenance.journal import stress_paths as paths, stress_review as review
from maintenance.journal.strategy_card import digest, encode
from maintenance.journal.stress_receipt import export


def sample():
    return [
        dict(
            date=(date(2024, 1, 1) + timedelta(days=i)).isoformat(),
            **{s: ["100", "102", "98", "100", 900] for s in paths.SYMBOLS},
        )
        for i in range(51)
    ]


def capture():
    series = [{s: [100, 102, 98, 100] for s in paths.SYMBOLS} for _ in range(10)]
    groups = [
        dict(seed=seed, inference_us=10, paths=[deepcopy(series) for _ in range(8)]) for seed in paths.SEEDS
    ]
    return dict(
        spec=paths.specification(sample()),
        groups=groups,
        setup_us=200,
        peak_bytes=1000,
        environment={k: "fixture" for k in ("python", "os", "arch", "torch", "pandas", "numpy")},
    )


def test_review_without_model_dependency(tmp_path):
    a, b = capture(), capture()
    b["setup_us"] += 1
    report = review.review(sample(), a, b)
    assert report["decision"] == "hold"
    assert not report["gates"]["gain"] and report["gates"]["repeat"]
    assert report["summary"]["kronos"]["counts"] == {}
    assert all(v["valid"] == 24 for v in report["summary"].values())
    assert len(report["initial"]) == 6
    assert report["initial"]["mixed"]["unknown"] and report["initial"]["mixed"]["breaches"]
    root = tmp_path / "demo"
    export(root, report)
    assert len(list(root.iterdir())) == 146
    assert "暂不接入" in (root / "index.html").read_text(encoding="utf-8")
    with pytest.raises(FileExistsError):
        export(root, report)


def test_existing_breaches_and_missing_evidence_are_not_coverage():
    base = {case: review.mark(case) for case in review.CASES}
    steps = [{s: [p, p] for s, p in paths.BASE.items()}] * 10
    result = review.replay("test", {}, steps, base, paths.future(sample()))
    assert result["risk"] == {}
    for case in ("missing", "stale", "mixed"):
        assert result["estimates"][0][case]["unknown"] == base[case]["unknown"] > 0
    assert result["execution"]["status"] == "not_triggered"


@pytest.mark.parametrize(
    "opening,close,next_price,kind,impact",
    [
        (9700, 9800, 9900, "gap/higher", "40"),
        (9900, 9800, 9800, "cross/flat", "0"),
        (10000, 9600, 9700, "cross/lower", "-20"),
    ],
)
def test_delay(opening, close, next_price, kind, impact):
    steps = [dict(AAA=[opening, close]), dict(AAA=[next_price, 9999])]
    event = review.probe(steps, paths.future(sample()))
    assert event["key"] == "sell/" + kind
    assert event["impact_usd"] == impact
    assert "交易日" in event["changes"]
    pending = review.probe(steps[:1], paths.future(sample()))
    assert pending["status"] == "pending" and pending["key"] is None


def test_synchronized_blocks_and_rebasing():
    data = sample()
    for i, row in enumerate(data):
        for s in paths.SYMBOLS:
            row[s] = [str(100 + i), str(101 + i), str(99 + i), str(100 + i), 900]
    group = list(paths.bootstrap(data, 43))
    assert group == list(paths.bootstrap(data, 43)) != list(paths.bootstrap(data, 17))
    for origin, steps in group:
        ids = origin["indices"]
        assert len(ids) == 10 and all(1 <= i <= 50 for i in ids)
        assert all(b == a + 1 for a, b in zip(ids[::2], ids[1::2]))
        assert all(row["AAA"] == row["CCC"] for row in steps)
        assert steps[0]["AAA"][1] == round(10000 * (100 + ids[0]) / (99 + ids[0]))
    assert len(list(paths.fixed())) == 24


def test_pins_and_history_shape(tmp_path):
    path = tmp_path / "input"
    raw = encode(sample())
    path.write_bytes(raw)
    assert paths.history(path, digest(raw)) == sample()
    with pytest.raises(ValueError):
        paths.history(path, "0" * 64)
    data = sample()
    data[4]["date"] = data[3]["date"]
    path.write_bytes(encode(data))
    with pytest.raises(ValueError):
        paths.history(path, digest(encode(data)))


@pytest.mark.parametrize("action", ["seed", "spec", "invalid", "quantity", "extra", "cost", "pin"])
def test_reject_incomplete_or_tampered_capture(action):
    doc = capture()
    g = doc["groups"][0]
    if action == "seed":
        g["seed"] = 43
    elif action == "spec":
        doc["spec"]["history"] = "0" * 64
    elif action == "invalid":
        g["paths"][0][0]["AAA"][0] = True
    elif action == "quantity":
        g["paths"].pop()
    elif action == "extra":
        doc["decision"] = "extend_offline"
    elif action == "cost":
        doc["peak_bytes"] = -1
    elif action == "pin":
        doc["spec"]["pins"] = dict(doc["spec"]["pins"], extra="untrusted")
    with pytest.raises(ValueError):
        review.check_capture(sample(), doc)


def test_bad_wicks_logged_bad_open_rejected():
    data = sample()
    raw = capture()["groups"][0]["paths"][0]
    raw[0]["AAA"][1] = 95
    steps, bad = paths.generated(data, raw)
    assert paths.acceptable(steps) and bad == 1
    raw[2]["CCC"][0] = 150.01
    steps, _ = paths.generated(data, raw)
    assert not paths.acceptable(steps)
    raw[2]["CCC"][0] = 0
    assert not paths.acceptable(paths.generated(data, raw)[0])


def test_gate_requires_direct_increment_across_seeds_and_cost():
    def row(key, seed, risk, execution):
        return dict(
            id=key,
            origin=dict(seed=seed),
            risk={r: [] for r in risk},
            valid=True,
            execution=dict(status="deviated", key=execution),
        )

    runs = {m: [row(f"{m}-{i}", paths.SEEDS[i // 8], [], None) for i in range(24)] for m in review.METHODS}
    risk = "budget/Alpha@2"
    sale = "sell/gap/lower"
    runs["fixed"][0]["risk"] = {risk: []}
    runs["bootstrap"][1]["execution"]["key"] = sale
    for i in (0, 8):
        runs["kronos"][i] = row(str(i), paths.SEEDS[i // 8], [risk], sale)
    cost = dict(inference_us=review.MAX_US, peak_bytes=review.MAX_BYTES)
    decision = review.decide(runs, cost, True)
    assert decision["decision"] == "hold" and decision["new"] == dict(counts=[], pairs=[risk + "+" + sale])
    runs["kronos"][0]["risk"]["weight/Beta@1"] = []
    assert not review.decide(runs, cost, True)["gates"]["gain"]
    runs["kronos"][8]["risk"]["weight/Beta@1"] = []
    assert review.decide(runs, cost, True)["decision"] == "extend_offline"
    assert review.decide(runs, cost, False)["decision"] == "hold"
    for field in cost:
        assert review.decide(runs, cost | {field: cost[field] + 1}, True)["decision"] == "hold"
    runs["kronos"][2]["valid"] = False
    assert review.decide(runs, cost, True)["decision"] == "hold"


def test_same_capture_cannot_be_its_own_reproduction():
    doc = capture()
    with pytest.raises(ValueError):
        review.review(sample(), doc, doc)
