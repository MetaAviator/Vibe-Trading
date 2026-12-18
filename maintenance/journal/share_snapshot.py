"""Build an immutable, version-only performance view and a separate owner trace."""

from .examples.overview_trial import EXAMPLES, OPTIONS
from .strategy_card import digest
from .strategy_overview import build

METRICS = (
    "count",
    "wins",
    "losses",
    "flat",
    "win_rate_pct",
    "payoff_ratio",
    "net_usd",
    "fees_usd",
    "fees_exact",
)


def snapshot(strategy, version):
    source = (EXAMPLES / "strategy_fills.csv").read_bytes()
    allocations = (EXAMPLES / "strategy_allocations.json").read_bytes()
    view = build(source, allocations, opening_flat=True, **OPTIONS)
    report = view["report"]
    if report["mode"] != "synthetic" or report["coverage"]["status"] != "complete":
        raise ValueError("incomplete attribution")
    matches = [
        v
        for s in report["strategies"]
        if s["strategy_id"] == strategy
        for v in s["versions"]
        if v["version"] == version
    ]
    if len(matches) != 1:
        raise ValueError("unknown strategy version")
    selected = matches[0]
    start = selected["recent_30_days"]["start_date"]
    evidence = {}
    samples = {}
    recent = []
    for n, trade in enumerate(selected["closed"], 1):
        sample = f"S{n:02}"
        if trade["closed_at"][:10] >= start:
            recent.append(sample)
        refs = []
        for fill in trade["fills"]:
            ref = f"E{len(evidence)+1:02}"
            refs.append(dict(ref=ref, side=fill["side"], fee_exact=fill["fee"]))
            evidence[ref] = dict(sample=sample, fill=fill, raw=view["fills"][fill["id"]]["raw"])
        samples[sample] = dict(
            outcome=trade["outcome"],
            net_usd=trade["realized_net_usd"],
            fees_exact=trade["realized_fees_exact"],
            fills=refs,
        )
    windows = {}
    for name, ids in (("recent_30_days", recent), ("history", list(samples))):
        metrics = selected[name]
        if len(ids) != metrics["count"]:
            raise ValueError("sample mismatch")
        windows[name] = {k: metrics[k] for k in METRICS} | dict(samples=ids)
    public = dict(
        strategy=strategy, version=version, **OPTIONS, start_date=start, windows=windows, samples=samples
    )
    trace = dict(source_sha256=digest(source), allocations_sha256=digest(allocations), evidence=evidence)
    return public, trace
