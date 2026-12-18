"""How each item did, compared with the job's OWN typical result (M7) - rules, no AI.

  index     one number per item: each weighted metric divided by the job's typical value
            of that metric (the median over the items that have it), averaged with the
            weights. 1.0 = an ordinary result for this job. A metric an item does not have
            is left out of ITS index (never counted as zero). One item is counted at most
            INDEX_CAP times typical, so one lucky post cannot carry a whole topic.
  groups    items grouped by an attribute (topic, kind, media type...). With few items a
            group's average is pulled towards 1.0 (`shrink`, as if PRIOR_N ordinary items
            were added), so two lucky posts are not "a topic that works".
  verdict   better / weaker / typical, only from MIN_SAMPLE items; a group whose last
            three items were all below LOW is `repeated_low`.

Confidence is said in words: 樣本太少（不下結論） / 初步 / 比較穩定.
"""

from __future__ import annotations

import statistics
from typing import Any, Callable, Optional

INDEX_CAP = 3.0
PRIOR_N = 3
MIN_SAMPLE = 3
STEADY_SAMPLE = 6
BETTER = 1.2
LOW = 0.8


def baselines(rows: list[dict], weights: dict[str, float]) -> dict[str, float]:
    """metric -> the job's typical value (median of the items that have it; never 0)."""
    out = {}
    for m, w in weights.items():
        values = [float(r["metrics"][m]) for r in rows if m in (r.get("metrics") or {})]
        if not values:
            continue
        typical = statistics.median(values)
        if typical <= 0:
            typical = statistics.mean(values)
        out[m] = typical if typical > 0 else 1.0
    return out


def index_of(metrics: dict[str, float], base: dict[str, float], weights: dict[str, float]) -> tuple[Optional[float], list[str]]:
    """(index or None when no weighted metric is present, the metrics it used)."""
    used, total, wsum = [], 0.0, 0.0
    for m, w in weights.items():
        if w <= 0 or m not in metrics or m not in base:
            continue
        total += w * min(INDEX_CAP, float(metrics[m]) / base[m])
        wsum += w
        used.append(m)
    if not wsum:
        return None, []
    return min(INDEX_CAP, total / wsum), used


def shrink(values: list[float]) -> float:
    if not values:
        return 1.0
    return (sum(values) + PRIOR_N * 1.0) / (len(values) + PRIOR_N)


def confidence(n: int) -> tuple[str, str]:
    if n < MIN_SAMPLE:
        return "too_few", f"只有 {n} 篇，樣本太少，不下結論"
    if n < STEADY_SAMPLE:
        return "early", f"{n} 篇，初步看法"
    return "steady", f"{n} 篇，比較穩定"


VERDICT_ZH = {"better": "比平常好", "weaker": "比平常差", "typical": "差不多", "too_few": "資料不夠",
              "repeated_low": "連續偏低"}


def groups(rows: list[dict], key: Callable[[dict], str], *, order: Callable[[dict], str]) -> list[dict[str, Any]]:
    """rows have 'index' (float) and whatever `key`/`order` read. Groups best first."""
    buckets: dict[str, list[dict]] = {}
    for r in rows:
        k = key(r)
        if k:
            buckets.setdefault(k, []).append(r)
    out = []
    for k, rs in buckets.items():
        rs = sorted(rs, key=order)
        values = [r["index"] for r in rs]
        n = len(values)
        level, conf_zh = confidence(n)
        shrunk = shrink(values)
        last3 = values[-3:]
        if n < MIN_SAMPLE:
            verdict = "too_few"
        elif len(last3) == 3 and all(v < LOW for v in last3):
            verdict = "repeated_low"
        elif shrunk >= BETTER:
            verdict = "better"
        elif shrunk <= LOW:
            verdict = "weaker"
        else:
            verdict = "typical"
        out.append({"value": k, "n": n, "average": round(sum(values) / n, 2), "shrunk": round(shrunk, 2),
                    "confidence": level, "confidence_zh": conf_zh, "verdict": verdict,
                    "verdict_zh": VERDICT_ZH[verdict], "last": [round(v, 2) for v in last3]})
    out.sort(key=lambda g: (-g["shrunk"], -g["n"], g["value"]))
    return out


def as_points(group: Optional[dict], weight: float) -> tuple[float, float]:
    """(points out of `weight`, the factor -1..1). The middle value without enough items."""
    if not group or group["n"] < MIN_SAMPLE:
        return weight / 2, 0.0
    factor = max(-1.0, min(1.0, (group["shrunk"] - 1.0) / 0.5))
    if group["verdict"] == "repeated_low":
        factor = -1.0                          # three low results in a row: the lowest value
    return round(weight / 2 * (1 + factor), 2), factor
