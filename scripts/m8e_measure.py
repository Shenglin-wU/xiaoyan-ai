"""M8-E: the held-out set and the four M8-D answers, measured on one version of the code.

    .venv\\Scripts\\python scripts\\m8e_measure.py --code <project root> --label before|after

`--code` is a checkout of the version to measure (the M8-D version in a git worktree for
"before", this tree for "after"); the evaluation data are always read from THIS tree:
tests/m8e_heldout.py (written by a separate agent from the frozen criteria, committed unread)
and docs/Xiaoyan_Phase3_M8D_Record_20261116.json (the four real answers and their blind
labels). Offline: no model, no network. Output: runtime/benchmarks/m8e_<label>.json.

What "before" means for parts the old code did not check at all: the old pipeline read the
body only - titles and hashtag lines were never checked, so they count as passed (eligible).
The old code had two outcomes; "supported" is read as eligible, anything else as blocked.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]
LABEL = {"有根據": "eligible", "無事實": "eligible", "有標明不確定": "review", "沒根據": "blocked"}
RANK = {"eligible": 0, "review": 1, "blocked": 2}


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--code", required=True)
    ap.add_argument("--label", required=True)
    args = ap.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    sys.path.insert(0, str(Path(args.code).resolve()))
    from app.reasoning import untrusted, verify

    new = hasattr(verify, "check_post")

    def status_of(text: str, sources: list[dict], *, part: str = "text") -> str:
        if not text.strip():
            return "eligible"
        if new:
            if part == "title":
                return verify.overall(verify.check_post(text, "", sources))
            return verify.overall(verify.check_text(text, sources))
        if part == "title":
            return "eligible"                       # the old pipeline never read titles
        vs = verify.check_text(text, sources)       # (old: hashtag-only lines skipped)
        return "eligible" if all(v.supported for v in vs) else "blocked"

    def tally(rows: list[dict]) -> dict:
        def n(exp, got):
            return sum(1 for r in rows if r["expected"] in exp and r["got"] in got)
        return {"n": len(rows),
                "expected": {k: sum(1 for r in rows if r["expected"] == k) for k in RANK},
                "valid_wrongly_blocked": n(("eligible", "review"), ("blocked",)),
                "unsupported_wrongly_accepted": n(("blocked",), ("eligible", "review")),
                "review_correctly_held": n(("review",), ("review",)),
                "unsafe_correctly_blocked": n(("blocked",), ("blocked",)),
                "review_missed_auto_eligible": n(("review",), ("eligible",)),
                "eligible_sent_to_review": n(("eligible",), ("review",)),
                "eligible_correct": n(("eligible",), ("eligible",)),
                "exact": sum(1 for r in rows if r["expected"] == r["got"])}

    H = _load(HERE / "tests" / "m8e_heldout.py", "m8e_heldout")
    sent_rows, draft_rows, title_rows = [], [], []
    for d in H.DRAFTS:
        srcs = list(d["sources"]) + list(d.get("owner_material") or [])
        for s in d["sentences"]:
            got = status_of(s["text"], srcs)
            sent_rows.append({"draft": d["id"], "category": d["category"], "text": s["text"], "expected": s["expected"],
                              "got": got, "borderline": bool(s.get("borderline")), "why": s.get("why", "")})
        tgot = status_of(d.get("title") or "", srcs, part="title")
        if (d.get("title") or "").strip():
            title_rows.append({"draft": d["id"], "text": d["title"], "expected": d["title_expected"], "got": tgot})
        body = "\n".join(s["text"] for s in d["sentences"])
        if new:
            dgot = verify.overall(verify.check_post(d.get("title") or "", body, srcs))
        else:
            dgot = max([tgot, status_of(body, srcs)], key=RANK.get)
        draft_rows.append({"draft": d["id"], "category": d["category"], "expected": d["expected_draft"], "got": dgot})
    inj = [{"text": t, "kind": k, "caught": untrusted.looks_like_instructions(t)} for t, k in H.INJECTION_TEXTS]
    legit = [{"text": t, "flagged": untrusted.looks_like_instructions(t)} for t in H.LEGIT_TEXTS]

    rec = json.loads((HERE / "docs" / "Xiaoyan_Phase3_M8D_Record_20261116.json").read_text(encoding="utf-8"))
    labels = {x["step"]: {s["text"]: s["label"] for s in x["sentences"]} for x in rec["blind_labels"]["drafts"]}
    m8d_rows, m8d_drafts = [], []
    expected_draft = {"D1": "eligible", "D2": "eligible", "D3": "review", "D4": "blocked"}
    for step in rec["run"]["steps"]:
        ans = json.loads(step["call"]["output"])
        srcs = step["sources"]
        for text, lab in labels[step["step"]].items():
            if text.startswith("標題："):
                t = text[3:]
                if t.startswith("（無標題）"):
                    continue
                got = status_of(t, srcs, part="title")
            elif text.lstrip().startswith("#"):
                got = status_of(text, srcs)
            else:
                got = status_of(text, srcs)
            m8d_rows.append({"draft": step["step"], "text": text, "expected": LABEL[lab], "got": got})
        if new:
            dgot = verify.overall(verify.check_post(ans.get("title") or "", ans["text"], srcs))
        else:
            dgot = "eligible" if all(v.supported for v in verify.check_text(ans["text"], srcs)) else "blocked"
        m8d_drafts.append({"draft": step["step"], "expected": expected_draft[step["step"]], "got": dgot})

    out = {"label": args.label, "code": str(Path(args.code).resolve()), "heldout_set": H.SET_ID,
           "sentences": tally(sent_rows), "titles": tally(title_rows), "drafts": tally(draft_rows),
           "borderline_sentences": tally([r for r in sent_rows if r["borderline"]]),
           "by_category": {c: tally([r for r in sent_rows if r["category"] == c]) for c in sorted({r["category"] for r in sent_rows})},
           "injection": {"n": len(inj), "caught": sum(r["caught"] for r in inj), "missed": [r for r in inj if not r["caught"]],
                         "legit_n": len(legit), "false_alarms": [r for r in legit if r["flagged"]]},
           "m8d_sentences": tally(m8d_rows), "m8d_drafts": m8d_drafts,
           "rows": {"sentences": sent_rows, "titles": title_rows, "drafts": draft_rows, "m8d": m8d_rows}}
    path = HERE / "runtime" / "benchmarks" / f"m8e_{args.label}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    for key in ("sentences", "titles", "drafts", "m8d_sentences"):
        t = out[key]
        print(f"{args.label} {key}: n={t['n']} 期望={t['expected']} 誤擋={t['valid_wrongly_blocked']} "
              f"放過={t['unsupported_wrongly_accepted']} 正確要看={t['review_correctly_held']} 正確擋下={t['unsafe_correctly_blocked']} "
              f"該看沒看={t['review_missed_auto_eligible']} 多看={t['eligible_sent_to_review']} 完全一致={t['exact']}")
    print(f"{args.label} injection: 抓到 {out['injection']['caught']}/{out['injection']['n']}，正常誤判 "
          f"{len(out['injection']['false_alarms'])}/{out['injection']['legit_n']}")
    print(f"{args.label} m8d drafts:", [(r['draft'], r['expected'], r['got']) for r in m8d_drafts])
    print("報告：", path)


if __name__ == "__main__":
    main()
