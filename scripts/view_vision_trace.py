"""View the vision trace in time order: screenshot -> judgment -> decision.

Run after a real-machine run (with XIAOYAN_VISION_TRACE=1 set) to SEE what 小言's
eyes actually saw and judged at each step, so you can spot exactly where it misread
(e.g. someone else's page judged as own, a "see more" missed) — instead of guessing.

Usage:
    .venv\\Scripts\\python scripts\\view_vision_trace.py            # whole timeline
    .venv\\Scripts\\python scripts\\view_vision_trace.py 20         # last 20 entries
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # project root on path

from app.browser import vision_trace


def _fmt_observe(r: dict) -> str:
    tg = r.get("targets") or []
    head = f"page_type={r.get('page_type','?')!r}  targets={len(tg)}"
    lines = [f"      · {t.get('label') or t.get('role')!r} conf={t.get('confidence')} bounds={t.get('bounds')}"
             for t in tg[:8]]
    return head + ("\n" + "\n".join(lines) if lines else "")


def _fmt_read_posts(r: dict) -> str:
    posts = r.get("posts") or []
    head = f"reason={r.get('reason','?')!r}  posts={len(posts)}"
    lines = []
    for p in posts[:12]:
        flag = "本人原創" if p.get("authored_by_user") else "他人/轉貼"
        trunc = " [truncated→expand=%s]" % (p.get("expand"),) if p.get("truncated") else ""
        lines.append(f"      · [{flag}] {(p.get('text') or '')[:60]!r}{trunc}")
    return head + ("\n" + "\n".join(lines) if lines else "")


def main() -> int:
    limit = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 0
    entries = vision_trace.timeline(limit=limit)
    if not entries:
        print("（vision_trace 是空的。請先用 XIAOYAN_VISION_TRACE=1 跑一次再看。）")
        print(f"trace 目錄：{vision_trace.trace_dir()}")
        return 0
    print(f"=== vision trace（{len(entries)} 步，依時間順序）  目錄：{vision_trace.trace_dir()} ===\n")
    for i, e in enumerate(entries, 1):
        print(f"[{i:>3}] {e.get('ts','')}  〔{e.get('stage','')}〕")
        if e.get("screenshot"):
            print(f"      截圖：{e['screenshot']}")
        r = e.get("result") or {}
        if e.get("stage") == "observe":
            print("      判讀：" + _fmt_observe(r))
        elif e.get("stage") == "read_posts":
            print("      判讀：" + _fmt_read_posts(r))
        elif r:
            print(f"      判讀：{r}")
        if e.get("decision") is not None:
            print(f"      決定：{e['decision']}")
        if e.get("meta"):
            print(f"      meta：{e['meta']}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
