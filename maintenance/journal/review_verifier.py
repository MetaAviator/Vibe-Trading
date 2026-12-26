"""Package the offline verifier from an explicit source allowlist. No user files."""

from pathlib import Path

from .strategy_review import _zip

MODULES = """
strategy_review redacted_evidence redacted_replay strategy_overview strategy_monitor
strategy_deviation strategy_simulation strategy_history strategy_attribution strategy_card
case_store case_checks exception_cases review_bundle review_trades trade_performance
replay_session_calendar replay_thesis_evidence preflight_trades overview_receipt
deviation_receipt monitor_receipt case_receipt attribution_receipt performance_receipt review_receipt strategy_receipt
""".split()


def portable():
    here = Path(__file__).parent
    root = here.parent.parent
    files = {
        "__main__.py": b"from journal.strategy_review import main\nraise SystemExit(main(verify_only=True))\n",
        "journal/__init__.py": b"",
        "LICENSE": (root / "LICENSE").read_bytes(),
        "NOTICE": (root / "NOTICE").read_bytes(),
    }
    names = [name + ".py" for name in MODULES] + ["strategy_overview.css", "strategy_overview.js"]
    for name in names:
        files["journal/" + name] = (here / name).read_bytes()
    return _zip(files)
