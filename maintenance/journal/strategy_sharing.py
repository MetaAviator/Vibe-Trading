"""Owner-operated local sharing for the synthetic Alpha and Beta strategy versions."""

import argparse
from pathlib import Path
import sqlite3
import sys

from .exception_cases import _read
from .share_receipt import render
from .share_store import initialize, process
from .strategy_card import encode


def write_report(directory, data, name="index", *, links=None):
    html = render(data, name, links=links)
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    (directory / f"{name}.json").write_bytes(encode(data))
    (directory / f"{name}.html").write_bytes(html)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ("init", "grant", "read", "revoke", "audit"):
        p = commands.add_parser(action)
        p.add_argument("root", type=Path)
        if action == "init":
            p.add_argument("--recipients", nargs="+", required=True)
            continue
        p.add_argument("--key", type=Path, required=True)
        if action != "audit":
            p.add_argument("--grant-id", required=True)
        if action in ("grant", "read"):
            p.add_argument("--strategy", required=True)
            p.add_argument("--version", required=True)
        if action == "grant":
            p.add_argument("--recipient", required=True)
            p.add_argument("--starts", required=True)
            p.add_argument("--expires", required=True)
        if action in ("read", "audit"):
            p.add_argument("--output", type=Path, required=True)
    args = vars(parser.parse_args(argv))
    root = args.pop("root")
    action = args.pop("action")
    output = args.pop("output", None)
    try:
        if action == "init":
            initialize(root, args["recipients"])
            return 0
        if output and (output.exists() or output.resolve().is_relative_to(root.resolve())):
            raise ValueError("choose a new output outside the private desk")
        result = process(root, _read(args.pop("key")), action, **args)
        if output:
            write_report(output, result)
        else:
            print(encode(result).decode())
        return 0
    except PermissionError:
        print("access denied", file=sys.stderr)
        return 3
    except (ValueError, OSError, sqlite3.Error) as exc:
        print(exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
