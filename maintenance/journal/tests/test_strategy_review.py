"""Data minimization, tamper checks and offline review on synthetic AAA evidence."""

from fractions import Fraction
from io import BytesIO
import json
import re
import subprocess
import sys
from zipfile import ZipFile

import pytest

from maintenance.journal.examples.deviation_trial import OPTIONS, trial
from maintenance.journal.examples.lifecycle_trial import SNAPSHOT, DATES, INTENT
from maintenance.journal.overview_receipt import render
from maintenance.journal.review_verifier import portable
from maintenance.journal.strategy_card import digest, draft, encode, parse_intent
from maintenance.journal.strategy_history import initialize, write, read
from maintenance.journal.strategy_review import export_bundle, verify_bundle, _zip, main


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    root = tmp_path_factory.mktemp("review") / "aaa"
    summary = trial(root)
    desk = root / "review"
    base = dict(opening_flat=True, lifecycle=[root / "desk", root / "beta"], **OPTIONS)
    case = dict(
        desk=desk,
        case_id="allocation-aaa",
        key=(desk / "keys/check.key").read_bytes(),
        head=summary["comparison"]["head"],
    )
    options = dict(
        source=(root / "observed.csv").read_bytes(),
        manifest=(root / "deviation.json").read_bytes(),
        **base,
        **case,
    )
    return root, options, export_bundle(**options)


def unpack(data):
    with ZipFile(BytesIO(data)) as z:
        return {n: z.read(n) for n in z.namelist()}


def repack(files):
    meta = json.loads(files["manifest.json"])
    meta["sha256"] = {k: digest(v) for k, v in files.items() if k != "manifest.json"}
    files["manifest.json"] = encode(meta)
    return _zip(files)


def test_closed_case_exact_independent_replay_and_privacy(demo):
    root, options, data = demo
    assert data == export_bundle(**options)
    view = verify_bundle(data, digest(data))
    files = unpack(data)
    page = render(view)
    assert all(b'id="' + link + b'"' in page for link in re.findall(rb'href="#([^"]+)"', page))
    assert b"vV1" not in page and b">V1</small>" in page
    assert len(files) == 9 and not any(k.endswith((".html", ".sqlite", ".py", ".key")) for k in files)
    assert len(json.loads(files["strategies.json"])["runs"]) == 1
    assert view["deviation"]["counts"] == dict(matched=1, deviated=1, pending=0)
    item = view["deviation"]["items"][0]
    assert item["legs"][1]["impact"] == Fraction("-9.45") and item["position"]["observed"] == 5
    assert view["record"]["state"]["status"] == "closed" and len(view["record"]["events"]) == 5
    assert view["affected"] == {"F1", "F2", "F3"}
    assert "分配复核" in page.decode() and "查看运行记录" not in page.decode()
    assert view["report"]["account"]["history"]["count"] == 0
    secrets = [
        str(root).encode(),
        options["key"],
        options["head"].encode(),
        digest(options["source"]).encode(),
        digest(options["manifest"]).encode(),
        read(root / "desk").head.encode(),
        json.loads(options["manifest"])["runs"][0]["version"].encode(),
        b"allocation-aaa",
        b"A03",
        b"14:30:",
        b"alpha",
        b"beta",
        b"fixture-1",
        b"AAA",
        b'"ops"',
        b'"check"',
        b'"lead"',
        b'"sample"',
        "未豁免".encode(),
        "启动独立模拟".encode(),
    ]
    assert not [token for token in secrets if token in data or token in page]


def test_partial_run_with_private_fields_and_future_rows(tmp_path):
    private = "PRIVATE_CANARY_743"
    d = tmp_path / private
    initialize(d)
    snap = encode(dict(SNAPSHOT, source=private, snapshotId=private, extra=private))
    dates = encode(DATES)
    decision = dict(parse_intent(INTENT, snap), reason=private)
    card = encode(draft(decision, dates, account_id=private, portfolio_id=private, strategy_id=private))
    version = digest(card)
    head = None
    for i, action in enumerate(("confirm", "start", "step", "step")):
        result = write(
            d,
            action,
            request=f"{private}{i}",
            head=head,
            note=private,
            actor=private,
            version=version if i < 2 else None,
            run=private if i else None,
            files=dict(snapshot=snap, calendar=dates, card=card) if not i else None,
        )
        head = result["head"]
    files = read(d).report(private)[1]
    raw = files["fills.csv"] + b"FUTURE_SECRET,2026-01-10 11:20:00,AAA,sell,50,97,4850,0,USD\n"
    manifest = json.loads(files["allocations.json"])
    manifest["source_sha256"] = digest(raw)
    data = export_bundle(
        raw, encode(manifest), opening_flat=True, lifecycle=[d], as_of="2026-01-06 23:59:59", time_zone="UTC"
    )
    view = verify_bundle(data)
    for secret in (
        private.encode(),
        b"FUTURE_SECRET",
        version.encode(),
        head.encode(),
        digest(snap).encode(),
        b"2026-01-07",
        b"2026-01-08",
        b"2026-01-10",
    ):
        assert secret not in data and secret not in render(view)
    assert view["deviation"]["counts"]["matched"] == 1
    assert view["record"] is None


@pytest.mark.parametrize("gap", [True, False])
def test_original_and_missing_evidence(demo, gap):
    root, _, _ = demo
    raw = (root / ("observed.csv" if gap else "full/fills.csv")).read_bytes()
    doc = (root / ("gap.json" if gap else "full/allocations.json")).read_bytes()
    data = export_bundle(raw, doc, lifecycle=[root / "desk"], opening_flat=True, **OPTIONS)
    view = verify_bundle(data)
    if gap:
        assert view["deviation"]["counts"] == dict(matched=0, pending=1, deviated=0)
        assert view["gaps"]["F3"]["missing"] == "25"
        html = render(view).decode()
        assert "原记录保管人" in html and "<form" not in html and " --key " not in html
    else:
        assert view["report"]["attributed"]["history"]["net_usd"] == "-150.00"
        assert view["report"]["attributed"]["recent_30_days"]["count"] == 1
        assert view["deviation"]["counts"]["matched"] == 2


@pytest.mark.parametrize(
    "member",
    [
        "performance.json",
        "deviation.json",
        "review-results.json",
        "strategies.json",
        "review.json",
        "allocations.json",
        "fills.csv",
        "extra",
        "trailer",
        "comment",
    ],
)
def test_modified_evidence_even_after_updating_manifest(demo, member):
    _, _, data = demo
    files = unpack(data)
    if member == "extra":
        files["../outside"] = b"unsafe"
    elif member == "strategies.json":
        files[member] = files[member].replace(b'"trade_stop":98.0', b'"trade_stop":99.5')
    elif member == "allocations.json":
        files[member] = files[member].replace(b'"hidden"', b'"secret"')
    elif member == "review.json":
        doc = json.loads(files[member])
        doc["events"][3], doc["events"][4] = doc["events"][4], doc["events"][3]
        files[member] = encode(doc)
    elif member == "fills.csv":
        files[member] = files[member].replace(b"0.25,USD", b"0.35,USD")
    elif member not in ("trailer", "comment"):
        files[member] = b"{}"
    changed = repack(files)
    if member == "trailer":
        changed += b"private"
    if member == "comment":
        stream = BytesIO(changed)
        with ZipFile(stream, "a") as z:
            z.comment = b"private"
        changed = stream.getvalue()
    with pytest.raises(ValueError):
        verify_bundle(changed)


@pytest.mark.parametrize("change", ["approval", "actor", "expired", "prior", "extra"])
def test_role_separation_chronology_and_bound_revisions(demo, change):
    files = unpack(demo[2])
    doc = json.loads(files["review.json"])
    events = doc["events"]
    if change == "approval":
        del events[3]
    elif change == "actor":
        events[3]["actor"] = events[2]["actor"]
    elif change == "expired":
        events[-1]["elapsed_us"] = events[3]["elapsed_us"] + 1800 * 1000000
    elif change == "prior":
        events[0]["revision"] = events[2]["revision"]
    else:
        events[-1]["note"] = "undeclared"
    files["review.json"] = encode(doc)
    with pytest.raises(ValueError):
        verify_bundle(repack(files))


def test_wrong_source_pins_and_authorization(demo):
    _, opts, data = demo
    with pytest.raises(ValueError, match="SHA256"):
        verify_bundle(data, "0" * 64)
    for change in (
        dict(head="0" * 64),
        dict(key=b"wrong"),
        dict(lifecycle_head=["0" * 64] * 2),
        dict(as_of="2026-01-08 23:59:58"),
        dict(lifecycle=[]),
        dict(opening_flat=False),
    ):
        with pytest.raises(ValueError):
            export_bundle(**{**opts, **change})


def test_standalone_cli_without_project_or_secrets(demo, tmp_path):
    _, _, data = demo
    program = tmp_path / "verify.pyz"
    program.write_bytes(portable())
    path = tmp_path / "evidence.zip"
    path.write_bytes(data)
    html = tmp_path / "checked.html"
    args = [
        sys.executable,
        "-I",
        "-S",
        program,
        path,
        "--expected-sha256",
        digest(data),
        "--output-html",
        html,
    ]
    result = subprocess.run(args, cwd=tmp_path, check=True, capture_output=True)
    assert json.loads(result.stdout)["independent_digest_checked"]
    assert "已匹配指定摘要" in html.read_text(encoding="utf-8")
    old = html.read_bytes()
    assert main(["verify", str(path), "--output-html", str(html)]) == 2
    assert html.read_bytes() == old
    wrong = tmp_path / "wrong.html"
    assert main(["verify", str(path), "--output-html", str(wrong), "--expected-sha256", "f" * 64]) == 2
    assert not wrong.exists()


def test_two_strategies_share_a_fill_without_merging_versions(demo):
    root, opts, _ = demo
    doc = json.loads(opts["manifest"])
    run = read(root / "beta").runs["daily"]
    doc["runs"].append(dict(run_id="daily", strategy_id="beta", version=run.spec.version))
    doc["allocations"].append(
        dict(doc["allocations"][0], run_id="daily", decision_id=digest(encode(run.spec.decision)))
    )
    raw = opts["source"].replace(b"buy,50,100.00,5000.00,0", b"buy,100,100.00,10000.00,0.03")
    doc["source_sha256"] = digest(raw)
    data = export_bundle(raw, encode(doc), opening_flat=True, lifecycle=opts["lifecycle"], **OPTIONS)
    view = verify_bundle(data)
    assert len(view["monitor"]["rows"]) == len(view["report"]["strategies"]) == 2
    assert len(view["fills"]["F1"]["links"]) == 2
    items = view["deviation"]["items"]
    assert {i["version"] for i in items} == {"V1", "V2"}
    assert [i["legs"][0]["actual"]["fee"] for i in items] == [Fraction(3, 200)] * 2
    assert not view["record"]


def test_only_the_closed_case_may_claim_closure(demo):
    root, opts, _ = demo
    from maintenance.journal.case_store import initialize as init_case, process

    desk = root / "pending"
    init_case(desk)
    source = opts["source"]
    evidence = (root / "gap.json").read_bytes()
    process(
        desk,
        (desk / "keys/lead.key").read_bytes(),
        "sensitive-case",
        "open",
        request="private-request",
        note="private-review-text",
        args=dict(kind="allocation", options=OPTIONS, source_sha256=digest(source)),
        objects=dict(source=source, evidence=evidence),
    )
    data = export_bundle(
        source,
        evidence,
        lifecycle=opts["lifecycle"],
        opening_flat=True,
        desk=desk,
        case_id="sensitive-case",
        key=(desk / "keys/check.key").read_bytes(),
        **OPTIONS,
    )
    view = verify_bundle(data)
    assert view["record"]["state"]["status"] == "open"
    assert view["deviation"]["counts"]["pending"] == 1
    assert b"private-" not in data and b"sensitive-case" not in data
