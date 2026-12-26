"""Explicit local-only capture. No remote provider, tool access, automatic model installation or retry."""

import argparse
from contextlib import closing
from datetime import datetime, timezone
from http.client import HTTPConnection, HTTPException
import json
from pathlib import Path
from time import perf_counter_ns

from .paired_suite import MODEL, LIMITS, binding, frozen, request, schedule
from .strategy_card import digest, encode


def _http(path, payload=None, timeout=15):
    with closing(HTTPConnection("127.0.0.1", 11434, timeout=timeout)) as client:
        client.request(
            "GET" if payload is None else "POST",
            path,
            body=None if payload is None else encode(payload),
            headers={"Content-Type": "application/json"},
        )
        response = client.getresponse()
        if response.status != 200:
            raise ValueError("local inference unavailable")
        return json.loads(response.read(1024 * 1024))


def identity():
    entries = [item for item in _http("/api/tags")["models"] if item["name"] == MODEL]
    if len(entries) != 1:
        raise ValueError("expected an already installed local model")
    return dict(model=MODEL, model_sha256=entries[0]["digest"], runtime=_http("/api/version")["version"])


def _call(card, seed, role, remaining_us):
    row = binding(card, seed, role)
    row.update(started=datetime.now(timezone.utc).isoformat(), cost_usd_micros=None)
    start = perf_counter_ns()
    try:
        if remaining_us <= 0:
            raise TimeoutError
        reply = _http("/api/chat", request(card, role, seed), remaining_us / 1_000_000)
        if reply["model"] != MODEL or not reply["done"] or reply["message"].get("tool_calls"):
            raise ValueError("unexpected response")
        row.update(
            text=reply["message"]["content"],
            finish=reply["done_reason"],
            input_tokens=reply["prompt_eval_count"],
            output_tokens=reply["eval_count"],
            model_ns=reply["total_duration"],
            load_ns=reply["load_duration"],
        )
    except (ValueError, KeyError, TypeError, HTTPException, OSError) as exc:
        row["error"] = type(exc).__name__
    row["elapsed_us"] = (perf_counter_ns() - start) // 1000
    return row


def capture(directory):
    suite = frozen()
    engine = identity()
    directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    (directory / "suite.json").write_bytes(encode(suite))
    # Exclude a content-free load probe from the paired measurements.
    warm = _http(
        "/api/chat",
        dict(
            model=MODEL,
            stream=False,
            think=False,
            options=dict(num_ctx=LIMITS["context"], num_predict=4),
            messages=[dict(role="user", content="Say OK.")],
        ),
        90,
    )
    if not warm["done"] or warm["model"] != MODEL:
        raise ValueError("warmup failed")
    rows = []
    with (directory / "calls.jsonl").open("xb") as log:
        for card, seed, role in schedule(suite):
            if role != "risk":
                remaining = LIMITS["seconds_per_arm"] * 1_000_000
            row = _call(card, seed, role, remaining)
            remaining -= row["elapsed_us"]
            log.write(encode(row) + b"\n")
            log.flush()
            rows.append(row)
            if len(rows) % 3 == 0:
                print(len(rows), seed, card["id"], sum("error" in r for r in rows), flush=True)
            if len(rows) >= 3 and all("error" in r for r in rows[-3:]):
                raise ValueError("local service failed three consecutive requests")
    if identity() != engine:
        raise ValueError("local model or runtime changed")
    payload = encode(
        dict(schema="journal.paired.capture.v1", suite_sha256=digest(encode(suite)), engine=engine, rows=rows)
    )
    (directory / "capture.json").write_bytes(payload)
    print("sha256", digest(payload))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    capture(parser.parse_args().directory)
