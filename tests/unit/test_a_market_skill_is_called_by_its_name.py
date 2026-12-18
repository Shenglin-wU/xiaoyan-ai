"""A marketplace skill with no triggers is called by its name, anywhere in the sentence.

Measured 2026-10-20 with the two skills on twfzai.com, installed through the real zip
endpoint: 「早報」 brought the 早報 skill's guidance into the turn, 「幫我做今天的早報」
did not (the name only matched when it was the whole sentence), so the reply was the
generic briefing instead of the five finance and five tech headlines the skill asks for.
"""

from __future__ import annotations

import io
import json
import zipfile

from app.skills import runtime, store


def _zip(skill_id: str, name: str, triggers=None) -> bytes:
    manifest = {"id": skill_id, "name": name, "description": "列今天財經和科技各五則新聞",
                "version": "0.1.0", "permissions": [], "enabled": True}
    if triggers is not None:
        manifest["triggers"] = triggers
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(f"{skill_id}/skill.json", json.dumps(manifest, ensure_ascii=False))
        zf.writestr(f"{skill_id}/SKILL.md", f"# {name}\n\n## Purpose\n列今天財經和科技各五則新聞\n")
    return buf.getvalue()


def test_a_skill_without_triggers_is_found_by_its_name_inside_a_sentence():
    out = store.install_from_zip_bytes(_zip("market_morning_news", "財經早報"),
                                       owner_confirmed=True, source_name="m.zip")
    assert out.get("ok"), out
    hit = runtime.triggered_skill("幫我做今天的財經早報")
    assert hit is not None and hit["id"] == "market_morning_news"
    assert "財經早報" in runtime.context_note("幫我做今天的財經早報")


def test_a_skill_with_its_own_triggers_keeps_them():
    out = store.install_from_zip_bytes(_zip("market_house_notes", "屋況速記", ["看屋心得"]),
                                       owner_confirmed=True, source_name="h.zip")
    assert out.get("ok"), out
    assert runtime.triggered_skill("幫我整理看屋心得")["id"] == "market_house_notes"
    assert runtime.triggered_skill("屋況速記一下") is None
