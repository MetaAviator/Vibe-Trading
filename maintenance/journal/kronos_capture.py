"""Optional offline CPU sampler. Run in an isolated environment with pinned local assets."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import sys
import time

from . import stress_paths as paths
from .strategy_card import encode, digest


def capture(root, data):
    import resource

    started = time.perf_counter()
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    for name, expected in paths.PINS.items():
        with (root / name).open("rb") as f:
            paths.require(hashlib.file_digest(f, "sha256").hexdigest() == expected)
    import numpy
    import pandas as pd
    import torch
    from safetensors.torch import load_file

    sys.path.insert(0, str(root.resolve()))
    from model import Kronos, KronosPredictor, KronosTokenizer

    torch.set_num_threads(1)
    torch.set_num_interop_threads(1)
    torch.use_deterministic_algorithms(True)

    def load(cls, name):
        obj = cls(**json.loads((root / name / "config.json").read_bytes()))
        obj.load_state_dict(load_file(str(root / name / "model.safetensors")), strict=True)
        return obj.eval()

    predictor = KronosPredictor(
        load(Kronos, "Kronos-base"),
        load(KronosTokenizer, "Kronos-Tokenizer-base"),
        device="cpu",
        max_context=512,
    )
    cols = ["open", "high", "low", "close"]
    frames = [
        pd.DataFrame([r[s] for r in data], columns=cols + ["volume"], dtype=float)
        for _ in range(paths.N)
        for s in paths.SYMBOLS
    ]
    x = pd.Series(pd.to_datetime([r["date"] for r in data]))
    y = pd.Series(pd.to_datetime(paths.future(data)))
    ready = time.perf_counter()
    groups = []
    for seed in paths.SEEDS:
        torch.manual_seed(seed)
        start = time.perf_counter()
        with torch.inference_mode():
            pred = predictor.predict_batch(
                [f.copy() for f in frames],
                [x] * len(frames),
                [y] * len(frames),
                verbose=False,
                **paths.CONFIG,
            )
        elapsed = time.perf_counter() - start
        prices = [f[cols].to_numpy().tolist() for f in pred]
        paths.require(len(prices) == len(frames))
        samples = [
            [{s: prices[i * 3 + j][t] for j, s in enumerate(paths.SYMBOLS)} for t in range(paths.HORIZON)]
            for i in range(paths.N)
        ]
        groups.append(dict(seed=seed, paths=samples, inference_us=round(elapsed * 1e6)))
        print(seed, round(elapsed, 3), digest(encode(samples)), flush=True)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return dict(
        spec=paths.specification(data),
        groups=groups,
        setup_us=round((ready - started) * 1e6),
        peak_bytes=peak if sys.platform == "darwin" else peak * 1024,
        environment=dict(
            python=platform.python_version(),
            os=platform.system(),
            arch=platform.machine(),
            torch=str(torch.__version__),
            pandas=pd.__version__,
            numpy=numpy.__version__,
        ),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("assets", type=Path)
    p.add_argument("history", type=Path)
    p.add_argument("sha256")
    p.add_argument("output", type=Path)
    a = p.parse_args()
    raw = encode(capture(a.assets, paths.history(a.history, a.sha256)))
    with a.output.open("xb") as f:
        f.write(raw)
    print(digest(raw))
