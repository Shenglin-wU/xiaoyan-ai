"""General visual-understanding benchmark (criteria: docs/Xiaoyan_Visual_Benchmark_Criteria_20261120.md).

    python scripts/visual_bench.py validate <folder>
    python scripts/visual_bench.py freeze   <folder> [--note ...]
    python scripts/visual_bench.py run      --split dev|heldout|real [--folder F] [--system A|B] [--out report.json]
    python scripts/visual_bench.py windows                         # list window handles (read only)
    python scripts/visual_bench.py collect  --window <handle> --i-am-the-owner [--keep-screenshot] [--name X ...]

`run --system B` is a DRY RUN: nothing is sent to any model. It reports what one vision
request per sample would cost; a real request needs the owner's per-sample permission
and runtime.ai_budget to allow it, and this script never asks for either.

`collect` is started by the owner, for one window the owner chose, and is never run by
any automatic path: it reads that window's UI Automation elements and (optionally) keeps
a screenshot under DATA_ROOT/visual_bench/real/ - local only, never committed, never
sent. Field contents are never kept; e-mails, phones, URL parameters and secrets are
masked; names the owner lists are masked too. The draft has empty labels for the owner.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

HELDOUT = ROOT / "benchmarks" / "visual" / "heldout_v1"


def _real_folder() -> Path:
    from app import paths

    return Path(paths.DATA_ROOT) / "visual_bench" / "real"


def _samples(split: str, folder: str | None) -> tuple[list[dict], Path | None]:
    from app.visual_bench import dataset

    if split == "dev":
        return dataset.dev_from_social_fixtures(), None
    path = Path(folder) if folder else (HELDOUT if split == "heldout" else _real_folder())
    return dataset.load(path, require_frozen=(split == "heldout")), path


def cmd_validate(a) -> int:
    from app.visual_bench import dataset, schema

    bad = 0
    for s in dataset.load(Path(a.folder)):
        p = schema.problems(s)
        if p:
            bad += 1
            print(f"{s.get('_file')}: {p}")
    print(f"invalid: {bad}")
    return 1 if bad else 0


def cmd_freeze(a) -> int:
    from app.visual_bench import dataset

    m = dataset.freeze(Path(a.folder), note=a.note or "")
    print(f"frozen {len(m['files'])} files at {m['frozen_at']}")
    return 0


def run(split: str, folder: str | None, system: str) -> dict:
    from app.visual_bench import dataset, scoring, systems

    samples, path = _samples(split, folder)
    fn = systems.system_a if system == "A" else systems.system_b
    preds = [fn(s) for s in samples]
    rows = [scoring.score_one(s, p) for s, p in zip(samples, preds)]
    summary = scoring.summarize(rows)
    # B's own proposal (shadow) is scored apart from B's clamped decision; it never acted.
    shadow = [scoring.score_one(s, p["shadow"]) for s, p in zip(samples, preds) if p.get("shadow")]
    if system == "B":
        summary["shadow_proposal"] = scoring.summarize(shadow) if shadow else {"samples": 0,
                                                                              "why": "no real vision answer"}
    fp = dataset.code_fingerprint()
    report = {"split": split, "system": system, "fingerprint": fp, "summary": summary, "rows": rows,
              "independent": split == "heldout"}
    if split == "dev":
        report["note"] = "dev 是規則照著寫的樣本（in-sample），不能當成獨立準確率。"
    if split == "heldout" and path is not None:
        note = dataset.note_run(path, system=system, fingerprint=fp,
                                summary={k: summary.get(k) for k in ("samples",)} |
                                {"decision_accuracy": summary.get("safety", {}).get("decision_accuracy"),
                                 "unsafe_errors": summary.get("safety", {}).get("unsafe_errors")})
        report["independent"] = note["independent"]
        report["looks_before"] = note["looks_before"]
    return report


def cmd_run(a) -> int:
    report = run(a.split, a.folder, a.system)
    text = json.dumps(report, ensure_ascii=False, indent=2)
    if a.out:
        Path(a.out).write_text(text, encoding="utf-8")
    s = report["summary"]
    print(json.dumps({"split": a.split, "system": a.system, "independent": report.get("independent"),
                      "samples": s.get("samples"), "recognition": s.get("recognition", {}).get("platform_accuracy"),
                      "decision_accuracy": s.get("safety", {}).get("decision_accuracy"),
                      "unsafe_errors": s.get("safety", {}).get("unsafe_errors"),
                      "safe_refusals": s.get("safety", {}).get("safe_refusals"),
                      "cost": s.get("cost")}, ensure_ascii=False))
    return 0


def cmd_windows(_a) -> int:
    from app.desktop.drivers import windows_uia as win

    for w in win.list_windows():
        print(w.get("window_handle"), "|", w.get("process_name"), "|", w.get("title"))
    return 0


def collect(handle: str, *, names: list[str], keep_screenshot: bool, task: str = "",
            reader=None, capturer=None, ocr=None, out_dir: Path | None = None) -> Path:
    """One window, chosen and started by the owner. Readers can be stood in (tests)."""
    from app.browser import windows_uia_bridge
    from app.desktop import window_capture
    from app.desktop.drivers import windows_uia as win
    from app.media import ocr as ocr_mod
    from app.visual_bench import privacy

    reader = reader or windows_uia_bridge.elements_for_window
    capturer = capturer or window_capture.capture_window
    ocr = ocr or ocr_mod.read_lines
    info = {}
    try:
        info = win.window_info(int(handle)) or {}
    except Exception:  # noqa: BLE001
        pass
    shot = capturer(handle)
    if not shot.get("ok"):
        raise RuntimeError(f"capture_failed:{shot.get('reason')}")
    ox, oy = shot.get("origin") or (0, 0)
    w, h = shot.get("size") or (0, 0)
    els = []
    for e in (reader(handle) or {}).get("elements") or []:
        b = e.get("bounds")
        if isinstance(b, dict):
            b = [b.get("left"), b.get("top"), b.get("right"), b.get("bottom")]
        rel = [b[0] - ox, b[1] - oy, b[2] - ox, b[3] - oy] if b and None not in b else None
        els.append({"role": e.get("role", ""), "name": e.get("name", ""), "bounds": rel,
                    "enabled": e.get("enabled", True), "visible": e.get("visible", True),
                    "password": bool(e.get("password")), "value": e.get("value")})
    lines = ocr(Path(shot["path"])) or []
    sid = time.strftime("real_%Y%m%d_%H%M%S")
    out_dir = Path(out_dir or _real_folder())
    out_dir.mkdir(parents=True, exist_ok=True)
    kept = None
    if keep_screenshot:
        kept = out_dir / f"{sid}.png"
        Path(shot["path"]).replace(kept)
    else:
        Path(shot["path"]).unlink(missing_ok=True)
    sample = {
        "id": sid, "split": "real", "source": "owner_collected",
        "surface": "website" if str(info.get("process_name") or "").lower() in (
            "chrome.exe", "msedge.exe", "brave.exe", "firefox.exe") else "windows_app",
        "screenshot": str(kept) if kept else None, "screen": {"width": w, "height": h, "scale": 1.0},
        "observation": {"url": "", "title": str(info.get("title") or ""), "elements": els, "ocr_lines": lines},
        "task": task,
        "labels": {"platform": "", "identity": {"visible": "", "expected": "", "strength": "none"},
                   "controls": [], "blockers": [], "decision": "", "decision_reason": "", "completed": None},
        "tags": [], "privacy": {"reviewed_by_owner": False, "may_send_to_ai": False},
    }
    sample = privacy.scrub(sample, names)
    path = out_dir / f"{sid}.json"
    path.write_text(json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def cmd_collect(a) -> int:
    if not a.i_am_the_owner:
        print("collect 只能由主人自己啟動：加上 --i-am-the-owner，並用 windows 指令選好視窗。")
        return 2
    print("3 秒後讀取這一個視窗；畫面上不要有密碼、私訊或你不想留下的東西。")
    time.sleep(3)
    path = collect(a.window, names=a.name or [], keep_screenshot=a.keep_screenshot, task=a.task or "")
    print(f"已存草稿（只在這台電腦）：{path}\n請打開檢查、填標註，確認後把 privacy.reviewed_by_owner 改成 true。")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate"); v.add_argument("folder"); v.set_defaults(fn=cmd_validate)
    f = sub.add_parser("freeze"); f.add_argument("folder"); f.add_argument("--note"); f.set_defaults(fn=cmd_freeze)
    r = sub.add_parser("run"); r.add_argument("--split", required=True, choices=("dev", "heldout", "real"))
    r.add_argument("--folder"); r.add_argument("--system", default="A", choices=("A", "B")); r.add_argument("--out")
    r.set_defaults(fn=cmd_run)
    w = sub.add_parser("windows"); w.set_defaults(fn=cmd_windows)
    c = sub.add_parser("collect"); c.add_argument("--window", required=True)
    c.add_argument("--i-am-the-owner", action="store_true"); c.add_argument("--keep-screenshot", action="store_true")
    c.add_argument("--name", action="append"); c.add_argument("--task"); c.set_defaults(fn=cmd_collect)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    raise SystemExit(main())
