import json
import statistics as st
import sys
from collections import Counter

rows = [json.loads(x) for x in open(sys.argv[1], encoding="utf-8") if x.strip()]
rows = [r for r in rows if "error" not in r["analysis"]]
N = len(rows)


def num(x, default=0.0):
    try:
        return float(str(x).split()[0])
    except (TypeError, ValueError):
        return default


def share(pred):
    return f"{sum(1 for r in rows if pred(r['analysis'])) / N:.0%}"


def dist(key_fn, top=8):
    c = Counter()
    for r in rows:
        v = key_fn(r["analysis"])
        for x in (v if isinstance(v, list) else [v]):
            c[str(x)] += 1
    return ", ".join(f"{k} {v}" for k, v in c.most_common(top))


print("videos", N)
secs = [num(r["analysis"].get("seconds")) for r in rows]
print("length median", st.median(secs), "p25/p75", sorted(secs)[N // 4], sorted(secs)[3 * N // 4])
print("talking>0.5", share(lambda a: num(a.get("talking")) > 0.5))
print("hook kind:", dist(lambda a: (a.get("hook") or {}).get("kind")))
print("hook text in first 3s:", share(lambda a: (a.get("hook") or {}).get("has_text") is True))
cuts = [num((r["analysis"].get("cuts") or {}).get("count")) for r in rows]
print("cuts median", st.median(cuts), "no cut (one take)", share(lambda a: num((a.get("cuts") or {}).get("count")) == 0))
shot = [s / (c + 1) for s, c in zip(secs, cuts) if s]
print("avg shot seconds median", round(st.median(shot), 2), "p25/p75", round(sorted(shot)[len(shot) // 4], 2),
      round(sorted(shot)[3 * len(shot) // 4], 2))
hard = sum(num((r["analysis"].get("cuts") or {}).get("hard_cut")) for r in rows)
trans = Counter()
for r in rows:
    for k, v in ((r["analysis"].get("cuts") or {}).get("transitions") or {}).items():
        trans[k] += num(v)
total_cuts = hard + sum(trans.values())
print(f"hard cuts {hard:.0f} of {total_cuts:.0f} ({hard / max(1, total_cuts):.0%}); transitions:",
      ", ".join(f"{k} {v:.0f}" for k, v in trans.most_common(10)))
print("videos with any non-hard transition:", share(lambda a: sum(num(v) for v in ((a.get("cuts") or {}).get("transitions") or {}).values()) > 0))
cam = Counter()
cam_videos = Counter()
for r in rows:
    for k, v in (r["analysis"].get("camera_effects") or {}).items():
        if num(v) > 0:
            cam[k] += num(v)
            cam_videos[k] += 1
print("camera effects (videos using):", ", ".join(f"{k} {cam_videos[k]}部/{cam[k]:.0f}次" for k, _ in cam_videos.most_common(10)))
ov = Counter()
for r in rows:
    for k, v in (r["analysis"].get("overlays") or {}).items():
        if num(v) > 0:
            ov[k] += 1
print("overlays (videos using):", ", ".join(f"{k} {v}" for k, v in ov.most_common()))
print("captions:", share(lambda a: (a.get("captions") or {}).get("has") is True))
cap = [r["analysis"].get("captions") or {} for r in rows if (r["analysis"].get("captions") or {}).get("has")]
print("  source:", Counter(str(c.get("source")) for c in cap).most_common())
print("  words/screen median:", st.median([num(c.get("words_per_screen")) for c in cap]) if cap else None)
print("  position:", Counter(str(c.get("position")) for c in cap).most_common())
print("  look:", Counter(str(c.get("look")) for c in cap).most_common())
print("  animation:", Counter(str(c.get("animation")) for c in cap).most_common())
print("  keyword highlight:", sum(1 for c in cap if c.get("keyword_highlight") is True), "/", len(cap))
print("music:", share(lambda a: (a.get("sound") or {}).get("music") is True),
      "cuts on beat:", share(lambda a: (a.get("sound") or {}).get("cuts_on_beat") is True))
sfx = [num((r["analysis"].get("sound") or {}).get("sound_effects")) for r in rows]
print("sound effects median", st.median(sfx), "videos with any", share(lambda a: num((a.get("sound") or {}).get("sound_effects")) > 0))
print("ending:", dist(lambda a: a.get("ending")))
print("category:", dist(lambda a: a.get("category"), 12))
