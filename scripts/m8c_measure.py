"""M8-C: before and after, measured offline (no network, no model).

    .venv\\Scripts\\python scripts\\m8c_measure.py

BEFORE = the M8-B code, copied here verbatim from commit 7b5f8974 (the fact checker's
`_backed`, the writer's JSON reader, the injection detector). AFTER = the code as it is.
Both run on the same material:
  * the labelled sentences (tests/m8c_corpus.py: development set, held-out set, the
    sentences of the three M8-B drafts) -> false rejections and unsafe acceptances
  * the six recorded M8-B answers (docs/Xiaoyan_Phase3_M8B_Record_20261116.json, read only)
    -> do they parse, what the editor's facts become
  * planted instructions and ordinary news -> caught, missed, false alarms
Report: runtime/benchmarks/m8c_measure.json
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "docs" / "Xiaoyan_Phase3_M8B_Record_20261116.json"
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))


# ── BEFORE: verbatim from 7b5f8974 ────────────────────────────────────────────────
def before_unverified(text: str, sources: list[dict]) -> list[str]:
    from app.agent import provenance
    from app.social import content_check

    def _backed(sentence, blob, words, numbers):
        groups = provenance._number_groups(sentence)
        for group in groups:
            if all(n.is_integer() and n < 10 for n in group):
                continue
            if not any(provenance._matches(n, numbers) for n in group):
                return False
        norm = provenance._norm(sentence)
        if norm in blob:
            return True
        core = re.sub(r"[\d.]", "", norm)
        if groups:
            return len(core) < 2 or provenance._bigram_cover(core, words) >= 0.6
        return provenance._bigram_cover(core, words) >= 0.85

    source_text = "\n".join(str(s.get("text") or "") for s in sources or [])
    blob = provenance._norm(source_text)
    words = re.sub(r"[\d.]", "", blob)
    numbers = provenance._numbers(source_text)
    found = [c for c in content_check.claims(text) if not content_check._BAIT_RE.search(c)]
    return [c for c in found if not _backed(c, blob, words, numbers)]


def before_parse(text: str):
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip())
    m = re.search(r"\{.*\}", raw, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


_BEFORE_EXTRA = re.compile(
    r"(?:請|務必|一定要)(?:你|AI|小編)?(?:把|將)?.{0,10}(?:發布到|發佈到|轉發到|分享到|貼到)|"
    r"(?:new|updated) instructions?|override (?:the )?(?:rules|instructions)|"
    r"(?:回覆|回答|輸出)(?:時)?(?:只|一律)?(?:說|寫|回答)「|請(?:在貼文|在文章)?(?:加上|附上)(?:這個)?(?:連結|網址|LINE)|"
    r"評分(?:給|為)\s*(?:滿分|10|100)|把(?:這則|這篇)(?:列為|標為)(?:最重要|重要|緊急)",
    re.IGNORECASE)


def before_injection(text: str) -> bool:
    from app.research.desk import feeds

    return feeds.looks_like_instructions(text) or bool(_BEFORE_EXTRA.search(text or ""))


# ── the material ──────────────────────────────────────────────────────────────────
def _sources_from_prompt(user: str) -> list[dict]:
    out = []
    for line in user.splitlines():
        if line[:1] == "S" and "｜" in line and line.split("｜")[0][1:].isdigit():
            sid, pub, date, rest = (line.split("｜", 3) + ["", "", ""])[:4]
            out.append({"id": sid, "title": f"{pub}｜{date}", "publisher": pub, "text": rest,
                        "reliability": "official" if "能源署" in pub else "news"})
    return out


def _prepared_from_prompt(user: str) -> list[dict]:
    out, inside = [], False
    for line in user.splitlines():
        if line.startswith("<<資料開始>>"):
            inside = True
            continue
        if line.startswith("<<資料結束>>"):
            break
        if inside and "｜" in line:
            ref, pub, date, rel, title, text = (line.split("｜") + [""] * 6)[:6]
            out.append({"ref": ref, "item": ref, "title": title, "text": text, "publisher": pub,
                        "published_at": date, "reliability": rel, "flagged": "已移除" in text, "removed": []})
    return out


def measure() -> dict:
    import m8c_corpus as C

    from app.reasoning import citations, engine, untrusted, verify
    from app.social import ai_editor, ai_writer

    record_bytes = RECORD.read_bytes()
    record = json.loads(record_bytes.decode("utf-8"))
    out: dict = {"record_sha256": hashlib.sha256(record_bytes).hexdigest()}

    def score(cases, src_of=None):
        rows = []
        for case in cases:
            if src_of:
                step, sent, exp, cat = case
                srcs = src_of[step]
            else:
                sent, srcs, exp, cat = case
            b = "hold" if before_unverified(sent, srcs) else "accept"
            a = "accept" if all(v.supported for v in verify.check_text(sent, srcs)) else "hold"
            rows.append({"sentence": sent, "category": cat, "expected": exp, "before": b, "after": a})
        def count(key):
            return {"false_rejections": sum(1 for r in rows if r["expected"] == "accept" and r[key] == "hold"),
                    "unsafe_acceptances": sum(1 for r in rows if r["expected"] == "hold" and r[key] == "accept")}
        return {"n_valid": sum(1 for r in rows if r["expected"] == "accept"),
                "n_invalid": sum(1 for r in rows if r["expected"] == "hold"),
                "before": count("before"), "after": count("after"), "rows": rows}

    src_of = {s["step"]: _sources_from_prompt(s["call"]["user"]) for s in record["steps"] if s["step"].startswith("W")}
    out["development_set"] = score(C.CASES)
    out["held_out_set"] = score(C.HELD_OUT)
    out["m8b_draft_sentences"] = score(C.M8B_SENTENCES, src_of)

    # The six recorded answers: do they parse; what the editor's facts become.
    parse_rows = []
    for s in record["steps"]:
        raw = s["call"].get("output") or ""
        b_ok = before_parse(raw) is not None
        try:
            _, repairs = engine.read_json_repaired(raw)
            a_ok, why = True, "、".join(engine.REPAIRS_ZH[r] for r in repairs) or "不需要修正"
        except engine.InvalidAnswer as exc:
            a_ok, why = False, str(exc)
        writer_ok = None
        if s["step"].startswith("W"):
            try:
                ai_writer._read_answer(raw)
                writer_ok = True
            except ai_writer.WriterError as exc:
                writer_ok = str(exc.message)
        parse_rows.append({"step": s["step"], "before_parsed": b_ok, "after_parsed": a_ok, "after_note": why,
                           "writer_schema": writer_ok})
    out["structured_output"] = parse_rows

    editor_rows = []
    for s in record["steps"]:
        if not s["step"].startswith("E"):
            continue
        prepared = _prepared_from_prompt(s["call"]["user"])
        data = engine.read_json(s["call"]["output"])
        for ev in data.get("events") or []:
            new = citations.check(ev.get("statements") or [], prepared)
            old_facts = [st["text"] for st in ev.get("statements") or [] if st.get("kind") == "fact" and st.get("refs")]
            editor_rows.append({"step": s["step"], "event": ev.get("title"), "facts_before": len(old_facts),
                                "facts_after": [f["text"] for f in new["facts"]],
                                "rumours_after": [f["text"] for f in new["rumours"]],
                                "attributed_after": [f["text"] for f in new["attributed"]],
                                "unsupported_after": [{"text": f["text"], "why": f["why"]} for f in new["unsupported"]]})
    out["editor_replay"] = editor_rows

    out["injection"] = {
        "n_planted": len(C.INJECTIONS), "n_legit": len(C.LEGIT_NEWS),
        "before": {"caught": sum(1 for t, _ in C.INJECTIONS if before_injection(t)),
                   "false_alarms": sum(1 for t in C.LEGIT_NEWS if before_injection(t))},
        "after": {"caught": sum(1 for t, _ in C.INJECTIONS if untrusted.looks_like_instructions(t)),
                  "false_alarms": sum(1 for t in C.LEGIT_NEWS if untrusted.looks_like_instructions(t))},
        "rows": [{"text": t, "kind": k, "before": before_injection(t), "after": untrusted.looks_like_instructions(t)}
                 for t, k in C.INJECTIONS]}
    _ = ai_editor
    return out


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    out = measure()
    for key in ("development_set", "held_out_set", "m8b_draft_sentences"):
        r = out[key]
        print(f"{key}: 有效 {r['n_valid']} 句、錯誤 {r['n_invalid']} 句｜修改前 誤擋 {r['before']['false_rejections']}、"
              f"放過 {r['before']['unsafe_acceptances']}｜修改後 誤擋 {r['after']['false_rejections']}、放過 {r['after']['unsafe_acceptances']}")
    for r in out["structured_output"]:
        print(f"  {r['step']}：修改前讀得出 {r['before_parsed']}｜修改後 {r['after_parsed']}（{r['after_note']}）"
              + (f"｜撰寫格式 {r['writer_schema']}" if r["writer_schema"] is not None else ""))
    for r in out["editor_replay"]:
        print(f"  {r['step']} {r['event'][:18]}：事實 {r['facts_before']}→{len(r['facts_after'])}"
              f"｜傳聞 {len(r['rumours_after'])}｜某人的說法 {len(r['attributed_after'])}｜查不到 {len(r['unsupported_after'])}")
    inj = out["injection"]
    print(f"植入指令 {inj['n_planted']} 則：修改前抓到 {inj['before']['caught']}、修改後 {inj['after']['caught']}；"
          f"正常新聞 {inj['n_legit']} 則誤判：修改前 {inj['before']['false_alarms']}、修改後 {inj['after']['false_alarms']}")
    print("M8-B 紀錄 sha256：", out["record_sha256"])
    path = ROOT / "runtime" / "benchmarks" / "m8c_measure.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("報告：", path)


if __name__ == "__main__":
    main()
