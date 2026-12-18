"""A fact is only a fact with its source - checked independently of the model (M8-A, M8-C).

`check(statements, prepared)`: statements an answer gave as {'text', 'kind', 'refs'}.
Each statement offered as a fact is checked by app/reasoning/verify against ONLY the
items it cites (the model's word that something is a fact counts for nothing):
  facts           supported by credible material (official, reliable or secondary reporting)
  rumours         supported only by an unverified rumour - kept, always labelled 未證實,
                  never handed on as a fact (even when it quotes the rumour accurately)
  attributed      what a person said (a pundit, an influencer) - kept as that person's
                  words, never as a fact
  interpretations the model's own interpretation or opinion
  unsupported     no source, a number / date / qualifier / detail the cited items do not
                  hold, or a rumour or opinion written as an established fact
  invented        refs to material that was never given
"""

from __future__ import annotations

from typing import Any

from app.reasoning import verify

KINDS = {"fact": "事實", "interpretation": "解讀", "opinion": "意見", "rumour": "未證實傳聞", "attributed": "某人的說法"}


def _as_sources(prepared: list[dict[str, Any]], refs: list[str]) -> list[dict[str, Any]]:
    by = {p["ref"]: p for p in prepared}
    return [{"id": r, "title": by[r].get("title") or "", "text": by[r].get("text") or "",
             "publisher": by[r].get("publisher") or "", "reliability": by[r].get("reliability") or "news"}
            for r in refs if r in by]


def check(statements: list[Any], prepared: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    given = {p["ref"] for p in prepared}
    out: dict[str, list[dict[str, Any]]] = {"facts": [], "interpretations": [], "unsupported": [], "invented": [],
                                            "rumours": [], "attributed": []}
    for s in statements or []:
        if not isinstance(s, dict):
            continue
        text = str(s.get("text") or "").strip()[:200]
        if not text:
            continue
        kind = str(s.get("kind") or "fact")
        kind = kind if kind in ("fact", "interpretation", "opinion") else "fact"
        refs = [str(r) for r in (s.get("refs") or []) if str(r).strip()]
        real = [r for r in refs if r in given]
        fake = [r for r in refs if r not in given]
        row = {"text": text, "kind": kind, "kind_zh": KINDS[kind], "refs": real}
        if fake:
            out["invented"].append({**row, "invented_refs": fake, "why": f"引用了沒有給的資料（{'、'.join(fake)}）"})
        if kind != "fact":
            out["interpretations"].append(row)
            continue
        if not real:
            out["unsupported"].append({**row, "why": "說是事實，但沒有標出處"})
            continue
        ev = verify.Evidence(_as_sources(prepared, real))
        v = verify.check_sentence(text, ev)
        grades = {s_["grade"] for s_ in ev.sources}
        if grades and grades <= {"rumour"}:
            # Only a rumour behind it: a rumour, labelled so, whatever the model called it.
            label = "" if verify.UNVERIFIED_LABEL_RE.search(text) else "（未證實）"
            out["rumours"].append({**row, "kind": "rumour", "kind_zh": KINDS["rumour"], "label": label,
                                   "why": "只有未證實的來源"})
            continue
        if (v.kind == "attributed" and not verify.official_speaker(text)) or (grades and grades <= {"opinion", "rumour"}):
            out["attributed"].append({**row, "kind": "attributed", "kind_zh": KINDS["attributed"],
                                      "why": "是某人的說法，不是確定的事實"})
            continue
        if not v.supported:
            out["unsupported"].append({**row, "why": "；".join(v.reasons[:2])})
            continue
        out["facts"].append({**row, "grades": v.grades})
    return out
