"""Fixed stress experiment. No model runtime or provider dependency."""

from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction
import json
import random
import re

from .examples.portfolio_trial import snapshot
from .portfolio_limits import SYMBOLS
from .strategy_card import digest, encode

SEEDS = (17, 43, 89)
N = 8
HORIZON = 10
CONFIG = dict(T=1.0, top_p=0.9, top_k=0, sample_count=1, pred_len=HORIZON)
BASE = {k: snapshot("index")["sources"][k]["value"] for k in SYMBOLS}
PINS = {
    "model/__init__.py": "f8f856ca3fedadcaac97e196be23d1aeda1c3c9ffe8903d66d43ea3bcac6240c",
    "model/kronos.py": "0a5f90282e2039c2de0771473419715c845def154896dbd0f5747837e6241032",
    "model/module.py": "a07edbadc0e96804c8158c021bbc6063bb7cc43b34d7fc470d5c8ff2005a409f",
    "Kronos-base/config.json": "77ebc3038b647709b92be002f801d72e1a385f4c8c2c5aa1cc6cf21fcfe44eb2",
    "Kronos-base/model.safetensors": "abff193acab6db1a0368e9773e75799d11403b6d054ee6d5f0a11aeabc5f4b83",
    "Kronos-Tokenizer-base/config.json": "2366e7ccfec76cbc19cf3c4c1b9c5d901be336ca1e83f2d2292c9bff381b77a2",
    "Kronos-Tokenizer-base/model.safetensors": "59d85f6af76a2c3b8240ea06cb21db4213b4eeca053f246b23e29cf832fc6bee",
}


def require(ok):
    if not ok:
        raise ValueError("invalid or mismatched stress evidence")


def read(path, expected):
    with path.open("rb") as f:
        raw = f.read(4 * 1024 * 1024 + 1)
    require(len(raw) <= 4 * 1024 * 1024 and digest(raw) == expected)
    data = json.loads(raw)
    require(encode(data) == raw)
    return data


def history(path, expected):
    data = read(path, expected)
    require(isinstance(data, list) and len(data) == 51)
    last = ""
    for row in data:
        require(isinstance(row, dict) and set(row) == {"date", *SYMBOLS})
        day = row["date"]
        require(isinstance(day, str) and date.fromisoformat(day).isoformat() == day and day > last)
        last = day
        for s in SYMBOLS:
            values = row[s]
            require(isinstance(values, list) and len(values) == 5)
            require(
                all(isinstance(p, str) and re.fullmatch(r"[0-9]{1,8}(\.[0-9]{1,10})?", p) for p in values[:4])
            )
            o, h, low, c = map(Decimal, values[:4])
            require(
                0 < low <= min(o, c) <= max(o, c) <= h and type(values[4]) is int and 0 < values[4] < 10**13
            )
    return data


def future(data):
    day = date.fromisoformat(data[-1]["date"])
    days = []
    while len(days) < HORIZON:
        day += timedelta(days=1)
        if day.weekday() < 5:
            days.append(day.isoformat())
    return days


def specification(data):
    return dict(
        schema="journal.kronos.v1",
        history=digest(encode(data)),
        pins=PINS,
        seeds=list(SEEDS),
        paths_per_seed=N,
        config=CONFIG,
        device="cpu",
        threads=1,
        max_context=512,
        days=future(data),
    )


def _cents(x):
    return int(x + Fraction(1, 2))


def fixed():
    # Broad move, single-name shocks and rotation. Ramps and discontinuous opens.
    directions = (
        (1, 1, 1),
        (-1, -1, -1),
        (1, 0, 0),
        (-1, 0, 0),
        (0, 1, 0),
        (0, 0, 1),
        (1, -1, -1),
        (-1, 1, 1),
    )
    for size in (5, 15, 30):
        for n, direction in enumerate(directions):
            steps = []
            for day in range(1, HORIZON + 1):
                previous = steps[-1] if steps else None
                row = {}
                for s, sign in zip(SYMBOLS, direction, strict=True):
                    jump = n in (2, 3, 4, 5)
                    level = Fraction(1) if jump else Fraction(day, HORIZON)
                    close = _cents(BASE[s] * (1 + sign * size * level / 100))
                    row[s] = [close if jump else previous[s][1] if previous else BASE[s], close]
                steps.append(row)
            yield dict(size_pct=size, direction=list(direction)), steps


def bootstrap(data, seed):
    rng = random.Random(seed)
    for _ in range(N):
        # Reuse the same source sessions for all assets. Never wrap the sample window.
        indices = []
        for _ in range(HORIZON // 2):
            start = rng.randrange(1, len(data) - 1)
            indices.extend([start, start + 1])
        marks = BASE.copy()
        steps = []
        for i in indices:
            row = {}
            for s in SYMBOLS:
                ratio = Fraction(marks[s]) / Fraction(data[i - 1][s][3])
                row[s] = [_cents(Fraction(data[i][s][j]) * ratio) for j in (0, 3)]
                marks[s] = row[s][1]
            steps.append(row)
        yield dict(seed=seed, indices=indices, dates=[data[i]["date"] for i in indices]), steps


def generated(data, raw):
    """Use open and close only. Never fix bad wicks or clip a model output."""
    require(isinstance(raw, list) and len(raw) == HORIZON)
    steps = []
    bad_wicks = 0
    for day in raw:
        require(isinstance(day, dict) and set(day) == set(SYMBOLS))
        row = {}
        for s in SYMBOLS:
            prices = day[s]
            require(isinstance(prices, list) and len(prices) == 4)
            require(all(type(p) in (float, int) and abs(p) < 10**12 for p in prices))
            o, h, low, c = prices
            bad_wicks += int(not (0 < low <= min(o, c) <= max(o, c) <= h))
            ratio = Fraction(BASE[s]) / Fraction(data[-1][s][3])
            row[s] = [_cents(Fraction(str(x)) * ratio) for x in (o, c)]
        steps.append(row)
    return steps, bad_wicks


def acceptable(steps):
    prev = BASE.copy()
    for row in steps:
        for s, (opening, closing) in row.items():
            if not all(x > 0 and prev[s] <= 2 * x <= 3 * prev[s] for x in (opening, closing)):
                return False
            prev[s] = closing
    return True
