"""Create an owner audit and three isolated simulated recipient snapshots."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ..share_store import initialize, process
from ..strategy_sharing import write_report

START = "2026-02-02T00:00:00Z"
END = "2026-02-03T00:00:00Z"
ALPHA = dict(grant_id="G1", strategy="Alpha", version="2")
BETA = dict(grant_id="G2", strategy="Beta", version="1")
FIRST = dict(grant_id="G3", strategy="Alpha", version="1")


def trial(root, *, verbose=True):
    root.mkdir(mode=0o700, parents=True, exist_ok=False)
    with TemporaryDirectory() as tmp, patch("maintenance.journal.share_store._now") as clock:
        desk = Path(tmp) / "desk"
        initialize(desk, ["research", "review"])
        links = {}

        def run(actor, action, spec, *, deny=False):
            key = (desk / "keys" / (actor + ".key")).read_bytes() if actor else b"invalid"
            try:
                data = process(desk, key, action, **spec)
            except PermissionError:
                if not deny:
                    raise
                return
            if deny:
                raise AssertionError("unexpected access")
            return data

        clock.return_value = "2026-02-01T12:00:00Z"
        for spec, actor in [(ALPHA, "research"), (BETA, "review"), (FIRST, "review")]:
            run("owner", "grant", dict(**spec, recipient=actor, starts=START, expires=END))
        run("research", "read", ALPHA, deny=True)
        clock.return_value = START
        for spec, actor, name in [
            (ALPHA, "research", "alpha2"),
            (BETA, "review", "beta1"),
            (FIRST, "review", "alpha1"),
        ]:
            report = run(actor, "read", spec)
            links[report["access"]] = name
            write_report(root / name, report)
        clock.return_value = "2026-02-02T10:00:00Z"
        run("review", "read", ALPHA, deny=True)
        run("research", "read", ALPHA | dict(version="1"), deny=True)
        run("review", "read", BETA | dict(strategy="Alpha"), deny=True)
        run(None, "read", ALPHA, deny=True)
        run("research", "audit", {}, deny=True)
        run("review", "revoke", dict(grant_id="G1"), deny=True)
        run("owner", "revoke", dict(grant_id="G1"))
        run("research", "read", ALPHA, deny=True)
        clock.return_value = END
        run("review", "read", BETA, deny=True)
        audit = run("owner", "audit", {})
        write_report(root / "owner", audit, links=links)
        if verbose:
            for e in audit["events"]:
                print(e["seq"], e["action"], e["actor"], e["decision"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    trial(parser.parse_args().directory)
