"""Location / entity resolution (開發指令 §1).

Resolves an address from the CURRENT utterance plus context, by priority:

  1. explicit address in this sentence
  2. the same Task State (carried entities)
  3. a recent explicit address in the dialogue
  4. the user's default region
  5. the current page's verified region
  6. ask only when there are several high-confidence candidates / no context

The concrete bug this fixes: after "桃園市楊梅區民生路100巷", a follow-up
"查民生路大樓均價" must keep 桃園市/楊梅區/民生路 and never silently jump to
台北市. A helper composed by understanding — not a second understanding entry.
Site-agnostic.
"""

from __future__ import annotations

from typing import Any, Optional

_PARTS = ("city", "district", "road", "section", "lane", "alley", "number")


def _location_text(parts: dict) -> str:
    return "".join(parts.get(k, "") or "" for k in _PARTS)


def _inheritable(current: dict) -> tuple:
    """Which levels a previous place may still contribute.

    An address is a hierarchy, and merging field by field ignored that: after
    「楊梅民生路」, the follow-up 「那大安區呢」 kept both the old road and the old
    city and produced 桃園市大安區民生路 - a place that does not exist.

    Naming a level invalidates everything narrower than it. Naming a DISTRICT also
    refuses to inherit a city: a district belongs to one city, and carrying the
    previous one over invents an address instead of asking which city was meant.
    """
    named = [part for part in _PARTS if current.get(part)]
    if not named:
        return _PARTS
    deepest = max(_PARTS.index(part) for part in named)
    broader = tuple(_PARTS[:deepest])
    if _PARTS[deepest] == "district":
        return tuple(part for part in broader if part != "city")
    return broader


def merge_address(current: dict, *sources: dict) -> tuple[dict, dict]:
    """Fill each address field from current first, then each fallback source in
    order. Returns (merged, field_source_map)."""
    merged: dict[str, str] = {}
    field_source: dict[str, str] = {}
    labels = ["current"] + [f"src{i}" for i in range(1, len(sources) + 1)]
    chain = [current or {}] + [s or {} for s in sources]
    inheritable = _inheritable(current or {})
    for key in _PARTS:
        for src, label in zip(chain, labels):
            if label != "current" and key not in inheritable:
                continue
            v = src.get(key)
            if v:
                merged[key] = v
                field_source[key] = label
                break
    return merged, field_source


# District names that exist in more than one Taiwanese city, so the name alone does
# not say where. Everything else at 區/鎮/鄉 level identifies its city by itself, and
# asking 「你說的楊梅區是指哪個縣市呢？」 for those is friction, not care. Kept as the
# short list of genuine collisions rather than a table of all 368 districts.
_AMBIGUOUS_DISTRICTS = frozenset({
    "中正區", "中山區", "信義區", "大安區",
    "東區", "西區", "南區", "北區",
})


def city_is_needed(fields: dict) -> bool:
    """Would guessing the city be unsafe?

    A road repeats in every city, so a road with no district always needs one. A
    district usually names exactly one city; only the handful that collide do not.
    """
    district = str(fields.get("district") or "").strip()
    if not district:
        return True
    return district in _AMBIGUOUS_DISTRICTS


_HERE_WORDS = ("這邊", "這裡", "這裏", "本區", "附近", "我這邊", "我這裡")


def means_here(text: str) -> bool:
    """Does this sentence point at 「where I am / my patch」 rather than name a place?

    「這邊天氣」 reached the weather tool as the location 「邊」 - the model had
    stripped the pointing word and sent the fragment - and the answer was 「我找不到
    「邊」這個地點」. When the owner's own region is known, that is what 這邊 means.
    """
    return any(word in (text or "") for word in _HERE_WORDS)


def resolve_location(current: dict, *, task_entities: Optional[dict] = None,
                     recent_address: Optional[dict] = None,
                     user_default_region: Optional[str] = None,
                     page_region: Optional[dict] = None) -> dict[str, Any]:
    """Resolve the operative address. Returns {location, source, fields,
    needs_clarification, clarify_question, inherited}.

    needs_clarification is True only when we have a road/area but NO city from
    ANY context source (so guessing a city would be unsafe)."""
    current = {k: v for k, v in (current or {}).items() if k in _PARTS and v}
    merged, field_source = merge_address(
        current, task_entities or {}, recent_address or {})

    inherited = bool(merged) and any(field_source.get(k) != "current" for k in merged)

    # City fallbacks: user default, then page region.
    city_source = field_source.get("city")
    # Only COMPLETE a location the message actually named. Filling the city in
    # unconditionally put 「桃園市楊梅區」 into the entities of every turn - including
    # 「早安」 - which also made entities non-empty and silenced the clarify rule that
    # asks what 「發出去」 refers to.
    names_a_place = bool(merged.get("road") or merged.get("district"))
    # A named district carries its own city; supplying the remembered one produces
    # 桃園市大安區, which is not a place. Same rule as _inheritable, applied to the
    # default rather than to the previous turn.
    # Only a DIFFERENT district refuses the remembered city. When the message names
    # the user's own district, that city is exactly the right one - refusing it made
    # 小言 ask a 楊梅 resident which city 楊梅 is in, again.
    # The district in EFFECT, not only the one this message said: after 「那大安區呢」
    # the follow-up 「那改查大成路」 names a road, inherits 大安區, and would take the
    # remembered 桃園市 with it - inventing 桃園市大安區大成路.
    named_district = str(merged.get("district") or "")
    from app.agent.understanding import district_of_region as _district_of

    home_district = _district_of(user_default_region or "")
    district_is_new = bool(named_district) and named_district != home_district
    if names_a_place and not district_is_new and not merged.get("city"):
        if user_default_region:
            # The setting holds a whole region - 「桃園市楊梅區」 - and dropping it
            # into `city` produced 「桃園市楊梅區楊梅民生路」, which finds nothing.
            from app.agent.understanding import district_of_region as _district
            from app.agent.understanding import extract_address as _parse

            parts = _parse(user_default_region)
            merged["city"] = parts.get("city") or user_default_region
            district = parts.get("district") or _district(user_default_region)
            if district and not merged.get("district"):
                merged["district"] = district
            city_source = "user_default"
        elif page_region and page_region.get("city"):
            merged["city"] = page_region["city"]
            city_source = "page_region"

    has_locus = bool(merged.get("road") or merged.get("district"))
    needs_clarification = (has_locus and not merged.get("city")
                           and city_is_needed(merged))

    # Pick an overall source label (most authoritative that contributed the city,
    # else where the locus came from).
    source = city_source or field_source.get("road") or field_source.get("district") or "none"
    source_map = {"current": "本句", "src1": "task_state", "src2": "recent_dialog",
                  "user_default": "user_default", "page_region": "page", "none": "none"}
    source_label = source_map.get(source, source)

    clarify_q = ""
    if needs_clarification:
        road = merged.get("road") or merged.get("district") or "這個地點"
        clarify_q = f"你說的{road}是指哪個縣市呢？"

    if merged:
        merged["location_text"] = _location_text(merged)
    return {
        "location": merged,
        "source": source_label,
        "fields": field_source,
        "needs_clarification": needs_clarification,
        "clarify_question": clarify_q,
        "inherited": inherited,
    }
