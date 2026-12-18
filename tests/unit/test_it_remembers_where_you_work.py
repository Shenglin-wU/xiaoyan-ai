"""An assistant that has to be told your patch every morning does not know you.

Told 「我是房仲，主要在桃園楊梅區做中古屋」 in one conversation, 小言 remembered the job
and threw the area away. A new conversation asking 「幫我查民生街的行情」 came back with
「你說的民生街是指哪個縣市呢？」 — and guessed 新竹. The bridge from a remembered region
to entity_resolution's user_default_region already existed; only the extraction of
「where I work」 was missing, because the pattern knew 住 and not 負責.
"""
from __future__ import annotations

from app.agent import user_memory


def _facts(message: str) -> dict:
    return {f["key"]: f["value"] for f in user_memory.extract(message)["facts"]}


def test_the_area_you_work_is_remembered():
    facts = _facts("我是房仲，主要在桃園楊梅區做中古屋")
    assert facts["occupation"] == "房仲"
    assert facts["work_region"] == "桃園楊梅區"


def test_other_ways_of_saying_it():
    assert _facts("我負責中壢區")["work_region"] == "中壢區"
    assert _facts("我的區域是新竹市")["work_region"] == "新竹市"
    assert _facts("我住桃園市楊梅區")["home_region"] == "桃園市楊梅區"


def test_a_place_is_not_a_job():
    # 我在 opens the occupation pattern too, so 「我在台北市大安區上班」 was filed as
    # occupation=台北市大安區上班.
    facts = _facts("我在台北市大安區上班")
    assert facts.get("occupation") is None
    assert facts["work_region"] == "台北市大安區"


def test_real_jobs_still_register():
    for message, job in (("我是老師", "老師"), ("我是做房仲的", "房仲"),
                         ("我從事保險業", "保險業"), ("我在做房地產", "房地產")):
        assert _facts(message).get("occupation") == job, message


def test_nothing_is_invented_from_an_ordinary_request():
    assert _facts("幫我查房價") == {}
    assert _facts("我是來問問題的") == {}
