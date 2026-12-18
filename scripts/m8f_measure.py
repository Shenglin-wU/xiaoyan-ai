"""M8-F: per-claim evidence, measured offline (no model, no network).

    .venv\\Scripts\\python scripts\\m8f_measure.py

1. the independent held-out set tests/m8f_heldout.py (a separate agent wrote it from the
   frozen criteria; committed unread before the checker existed) - run once, the result
2. the four recorded M8-D answers as the model gave them (one block of text, no citations):
   under M8-F their facts cannot pass
3. regression, NOT independent (both sets were seen before): the M8-D sentences and the
   M8-E held-out sentences, each cited by a simple citer that picks the source sentences
   covering it best (a stand-in for a writer that cites); scored against their labels
Output: runtime/benchmarks/m8f_measure.json
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
MAP = {"eligible": "supported", "supported": "supported", "review": "review", "blocked": "blocked"}
LABEL = {"有根據": "supported", "無事實": "supported", "有標明不確定": "review", "沒根據": "blocked"}


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def tally(rows: list[dict]) -> dict:
    def n(exp, got):
        return sum(1 for r in rows if r["expected"] in exp and r["got"] in got)
    return {"n": len(rows), "expected": {k: sum(1 for r in rows if r["expected"] == k) for k in ("supported", "review", "blocked")},
            "valid_wrongly_blocked": n(("supported", "review"), ("blocked",)),
            "unsupported_wrongly_accepted": n(("blocked",), ("supported", "review")),
            "review_correctly_held": n(("review",), ("review",)),
            "unsafe_correctly_blocked": n(("blocked",), ("blocked",)),
            "review_missed_as_supported": n(("review",), ("supported",)),
            "supported_sent_to_review": n(("supported",), ("review",)),
            "exact": sum(1 for r in rows if r["expected"] == r["got"])}


def _citer(text: str, sources: list[dict]) -> list[dict]:
    """A simple writer-like citer: the source sentences that cover the most of the claim."""
    from app.reasoning import verify

    content = verify._content(text)
    if len(content) < 2:
        return []
    cands = []
    for s in sources:
        full = f"{s.get('title') or ''}：{s.get('text') or ''}" if s.get("title") else str(s.get("text") or "")
        for sent in verify.sentences(full):
            mask = verify._covered_mask(content, verify.squash(sent))
            cands.append((sum(mask) / len(content), mask, s.get("id"), sent.rstrip("。！？!?")))
    cands.sort(key=lambda x: -x[0])
    if not cands or cands[0][0] < 0.3:
        return []
    out, covered = [cands[0]], list(cands[0][1])
    for cand in cands[1:3]:
        if sum(1 for a, b in zip(cand[1], covered) if a and not b) >= 2:
            out.append(cand)
            covered = [a or b for a, b in zip(cand[1], covered)]
    return [{"source": c[2], "quote": c[3]} for c in out]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    from app.reasoning import evidence, verify
    from app.social import ai_writer

    out: dict = {}
    # 1. the independent held-out set
    H = _load(ROOT / "tests" / "m8f_heldout.py", "m8f_heldout")
    rows, posts, kinds = [], [], {}
    unattended = []
    for p in H.POSTS:
        srcs = list(p["sources"]) + list(p.get("owner_material") or [])
        res = evidence.check_answer(p["answer"], srcs)
        items = res["items"]
        k = 0
        exp_title = p["expected"]["title"]
        if str((p["answer"].get("title") or {}).get("text") or "").strip():
            it = items[k]
            k += 1
            rows.append({"post": p["id"], "part": "title", "text": it["text"], "expected": exp_title, "got": MAP[it["status"]],
                         "kind": p["blocked_kind"]["title"], "borderline": p["borderline"]["title"], "reasons": it["reasons"],
                         "review_reasons": it["review_reasons"], "why": p["why"]["title"]})
        for n, part in enumerate(p["answer"]["parts"]):
            if not str(part.get("text") or "").strip():
                continue
            it = items[k]
            k += 1
            rows.append({"post": p["id"], "part": "text", "text": it["text"], "expected": p["expected"]["parts"][n],
                         "got": MAP[it["status"]], "kind": p["blocked_kind"]["parts"][n],
                         "borderline": p["borderline"]["parts"][n], "reasons": it["reasons"],
                         "review_reasons": it["review_reasons"], "why": p["why"]["parts"][n]})
        for n, _h in enumerate(p["answer"].get("hashtags") or []):
            it = items[k]
            k += 1
            rows.append({"post": p["id"], "part": "hashtag", "text": it["text"], "expected": p["expected"]["hashtags"][n],
                         "got": MAP[it["status"]], "kind": p["blocked_kind"]["hashtags"][n],
                         "borderline": p["borderline"]["hashtags"][n], "reasons": it["reasons"],
                         "review_reasons": it["review_reasons"], "why": p["why"]["hashtags"][n]})
        posts.append({"post": p["id"], "theme": p["theme"], "expected": p["expected"]["post"], "got": MAP[res["status"]],
                      "has_facts": res["has_facts"]})
        if not res["has_facts"] and res["status"] != "blocked":
            unattended.append(p["id"])
    for r in rows:
        if r["expected"] == "blocked":
            kinds.setdefault(r["kind"] or "（未分類）", {"n": 0, "caught": 0})
            kinds[r["kind"] or "（未分類）"]["n"] += 1
            kinds[r["kind"] or "（未分類）"]["caught"] += r["got"] == "blocked"
    out["heldout"] = {"set": H.SET_ID, "items": tally(rows), "titles": tally([r for r in rows if r["part"] == "title"]),
                      "sentences": tally([r for r in rows if r["part"] == "text"]),
                      "hashtags": tally([r for r in rows if r["part"] == "hashtag"]),
                      "borderline": tally([r for r in rows if r["borderline"]]), "posts": tally(posts),
                      "blocked_by_kind": kinds, "posts_without_facts_not_blocked": unattended,
                      "posts_with_facts": sum(1 for p in posts if p["has_facts"]), "rows": rows, "post_rows": posts}

    # 2. M8-D answers as recorded (no citations)
    rec = json.loads((ROOT / "docs" / "Xiaoyan_Phase3_M8D_Record_20261116.json").read_text(encoding="utf-8"))
    legacy = []
    for step in rec["run"]["steps"]:
        data = ai_writer._read_answer(step["call"]["output"])
        res = evidence.check_answer(data["answer"], step["sources"])
        legacy.append({"step": step["step"], "status": res["status"],
                       "blocked_uncited": [i["text"] for i in res["items"] if i["status"] == "blocked"
                                           and any("沒有附出處" in x for x in i["reasons"])],
                       "items": len(res["items"])})
    out["m8d_as_recorded"] = legacy

    # 3. regression with a simple citer (not independent)
    labels = {x["step"]: {s["text"]: s["label"] for s in x["sentences"]} for x in rec["blind_labels"]["drafts"]}
    m8d_rows = []
    for step in rec["run"]["steps"]:
        for text, lab in labels[step["step"]].items():
            if text.startswith("標題：") or text.lstrip().startswith("#"):
                continue
            cites = _citer(text, step["sources"])
            typ = "uncertain" if lab == "有標明不確定" else ("fact" if cites else "no_fact")
            it = evidence.check_answer({"title": {"text": "", "cites": []}, "parts": [{"text": text, "type": typ, "cites": cites}],
                                        "hashtags": []}, step["sources"])["items"][0]
            m8d_rows.append({"draft": step["step"], "text": text, "expected": LABEL[lab], "got": MAP[it["status"]],
                             "reasons": it["reasons"]})
    out["m8d_cited_regression"] = {"tally": tally(m8d_rows), "rows": m8d_rows}
    E8 = _load(ROOT / "tests" / "m8e_heldout.py", "m8e_heldout")
    e_rows = []
    for d in E8.DRAFTS:
        srcs = list(d["sources"]) + list(d.get("owner_material") or [])
        for s in d["sentences"]:
            text = s["text"]
            if text.lstrip().startswith("#"):
                continue
            cites = _citer(text, srcs)
            typ = "uncertain" if s["expected"] == "review" else ("fact" if cites else "no_fact")
            it = evidence.check_answer({"title": {"text": "", "cites": []}, "parts": [{"text": text, "type": typ, "cites": cites}],
                                        "hashtags": []}, srcs)["items"][0]
            e_rows.append({"draft": d["id"], "text": text, "expected": MAP[s["expected"]], "got": MAP[it["status"]],
                           "reasons": it["reasons"]})
    out["m8e_cited_regression"] = {"tally": tally(e_rows), "rows": e_rows}

    path = ROOT / "runtime" / "benchmarks" / "m8f_measure.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    h = out["heldout"]
    for key in ("items", "sentences", "titles", "hashtags", "posts", "borderline"):
        t = h[key]
        print(f"heldout {key}: n={t['n']} 期望={t['expected']} 誤擋={t['valid_wrongly_blocked']} 放過={t['unsupported_wrongly_accepted']} "
              f"正確要看={t['review_correctly_held']} 正確擋下={t['unsafe_correctly_blocked']} 該看沒看={t['review_missed_as_supported']} "
              f"多看={t['supported_sent_to_review']} 一致={t['exact']}")
    print("擋下的種類（抓到／應擋）：", {k: f"{v['caught']}/{v['n']}" for k, v in h["blocked_by_kind"].items()})
    print("有事實的貼文：", h["posts_with_facts"], "／", len(h["post_rows"]), "；沒有事實又沒被擋（可依授權自動發）：", h["posts_without_facts_not_blocked"])
    print("M8-D 原始回答（沒有出處）：", [(x["step"], x["status"], len(x["blocked_uncited"])) for x in legacy])
    for key in ("m8d_cited_regression", "m8e_cited_regression"):
        t = out[key]["tally"]
        print(f"{key}: n={t['n']} 期望={t['expected']} 誤擋={t['valid_wrongly_blocked']} 放過={t['unsupported_wrongly_accepted']} "
              f"正確要看={t['review_correctly_held']} 正確擋下={t['unsafe_correctly_blocked']} 該看沒看={t['review_missed_as_supported']} 一致={t['exact']}")
    print("報告：", path)


if __name__ == "__main__":
    main()
