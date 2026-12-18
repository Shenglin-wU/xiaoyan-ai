"""Reproducible brain_selector eval — accuracy + source mix + latency on brain_eval.jsonl.

    .venv\\Scripts\\python scripts\\brain_eval.py

Standard answers in tests/data/brain_eval.jsonl reflect 「實際合理該用哪顆」, not the rules'
output. Used to verify the rules→classify refactor (Exit: accuracy ≥ baseline, latency flat).
"""

from __future__ import annotations

import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.agent import brain_selector as bs  # noqa: E402

_EVAL = Path(__file__).resolve().parents[1] / "tests" / "data" / "brain_eval.jsonl"
_TIER = {bs.FAST: "flash", bs.REASONING: "pro"}


def main() -> None:
    cases = [json.loads(ln) for ln in _EVAL.read_text(encoding="utf-8").splitlines() if ln.strip()]
    bs.decide("warmup")
    rows, lat = [], []
    for c in cases:
        t = time.perf_counter()
        d = bs.decide(c["msg"])
        dt = (time.perf_counter() - t) * 1000
        got = _TIER.get(d["tier"], d["tier"])
        rows.append((got == c["expected"], got, c["expected"], d["source"], dt, c["msg"]))
        lat.append(dt)
    correct = sum(1 for r in rows if r[0])
    src: dict[str, int] = {}
    for r in rows:
        src[r[3]] = src.get(r[3], 0) + 1
    lo = sorted(lat)
    print(f"accuracy: {correct}/{len(rows)} = {correct / len(rows) * 100:.0f}%")
    print(f"source  : {dict(sorted(src.items()))}")
    print(f"latency : P50={statistics.median(lat):.2f}ms "
          f"P95={lo[int(len(lo) * 0.95) - 1]:.2f}ms max={max(lat):.2f}ms")
    for ok, got, exp, source, dt, msg in rows:
        if not ok:
            print(f"  MISS got={got} exp={exp} [{source}] {dt:5.1f}ms  {msg}")


if __name__ == "__main__":
    main()
