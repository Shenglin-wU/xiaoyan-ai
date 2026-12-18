"""A link given for the places the owner named is checked against the page it opened (2026-12-04).

Installed log: 「我有客人想找深坑、新店租的套房 可以養寵物 租金10000內 … 給我網址」 came back with two
591 list links labelled 新店區 and 深坑區. 小言 had opened them itself in that turn, and the
site's own title said 「新北市泰山區分租套房出租」. The model guessed the site's district codes and
handed them over anyway. Replayed here through the real loop with a scripted model; the
browser tool answers with the title the real page gave.
"""

from __future__ import annotations

import uuid

from app.agent import executor, link_places, loop, progress, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results

OWNER = "我有可人想找深坑、新店租的套房 可以養寵物 租金10000內 你幫我篩選一下 然後給我網址 我要看看 不用有車位"
WRONG_39 = "https://rent.591.com.tw/list?region=3&section=39&kind=2,3&rentprice=0_10000&other=pet"
WRONG_45 = "https://rent.591.com.tw/list?region=3&section=45&kind=2,3&rentprice=0_10000&other=pet"
RIGHT = "https://rent.591.com.tw/list?region=3&section=34&kind=2,3&rentprice=0_10000&other=pet"
TITLES = {WRONG_39: "新北市泰山區分租套房出租 - 591租屋網", WRONG_45: "新北市泰山區分租套房出租 - 591租屋網",
          RIGHT: "新北市新店區套房出租 - 591租屋網"}
REPLY_WRONG = (f"幫你整理好了：\n1. 新店區（套房＋可寵＋1萬內）：{WRONG_39}\n"
               f"2. 深坑區（套房＋可寵＋1萬內）：{WRONG_45}")


def _open(url, n):
    return ProviderResponse(tool_calls=[ToolCall("browser_navigate", {"url": url}, f"n{n}")])


def _run(monkeypatch, script):
    ran = []

    def run_tool(name, args, **kw):
        ran.append((name, dict(args or {})))
        url = str((args or {}).get("url") or "")
        return results.ok(f"已開啟網頁：{TITLES[url]}", {"url": url, "title": TITLES[url]}, verified=True)

    monkeypatch.setattr(executor, "run_tool", run_tool)
    try:
        res = loop.run_tool_loop(ScriptedProvider(script), OWNER, conversation_id="links-" + uuid.uuid4().hex)
    finally:
        turn_context.set_owner_text("")
    return res, ran


def test_the_wrong_links_of_the_log_are_sent_back_and_the_right_one_goes_out(monkeypatch):
    script = [_open(WRONG_39, 1), _open(WRONG_45, 2), ProviderResponse(text=REPLY_WRONG),
              _open(RIGHT, 3), ProviderResponse(text=f"新店區的篩選結果：{RIGHT}\n深坑區我沒能確認到正確的篩選網址。")]
    res, ran = _run(monkeypatch, script)
    assert [a["url"] for _, a in ran] == [WRONG_39, WRONG_45, RIGHT]      # it went back to the site
    assert res["status"] == progress.DONE
    assert RIGHT in res["friendly_message"] and "更正" not in res["friendly_message"]


def test_a_reply_that_keeps_the_wrong_links_says_so_and_is_not_done(monkeypatch):
    script = [_open(WRONG_39, 1), ProviderResponse(text=REPLY_WRONG), ProviderResponse(text=REPLY_WRONG)]
    res, _ran = _run(monkeypatch, script)
    assert res["status"] == progress.PARTIAL
    assert "泰山區" in res["friendly_message"] and "不是你要的新店區" in res["friendly_message"]


def test_the_check_itself():
    seen: dict = {}

    class R:
        success, data = True, {"url": WRONG_39, "title": TITLES[WRONG_39]}

    link_places.note(seen, "browser_navigate", {"url": WRONG_39}, R)
    pages = seen["_pages_seen"]
    wrong = link_places.misplaced(REPLY_WRONG + "。", OWNER, pages)
    assert [w["url"] for w in wrong] == [WRONG_39]                       # 45 was never opened: not judged
    assert wrong[0]["shown"] == ["泰山區"] and wrong[0]["asked"] == ["新店區"]          # what the reply said it was
    # The same address written another way is the same page.
    shuffled = "https://rent.591.com.tw/list?other=pet&rentprice=0_10000&kind=2,3&section=39&region=3"
    assert link_places.misplaced("新店區：" + shuffled, OWNER, pages)
    # A link offered as somewhere else, or with no district beside it, is not judged.
    assert link_places.misplaced("附近的泰山區也可以看看：" + WRONG_39, OWNER, pages) == []
    assert link_places.misplaced("網址：" + WRONG_39, OWNER, pages) == []
    # Nothing to judge: no district asked, a county-only page, or the right district.
    assert link_places.misplaced(REPLY_WRONG, "幫我找新北市的套房給我網址", pages) == []
    assert link_places.misplaced("新店區：" + WRONG_39, OWNER, {link_places._norm(WRONG_39): "新北市租屋 - 591租屋網"}) == []
    assert link_places.misplaced("新店區：" + RIGHT, OWNER, {link_places._norm(RIGHT): TITLES[RIGHT]}) == []
    # Only a successful opening with a title is kept.
    class Failed:
        success, data = False, {"url": RIGHT, "title": "x"}

    other: dict = {}
    link_places.note(other, "browser_navigate", {"url": RIGHT}, Failed)
    link_places.note(other, "browser_read_page", {"url": RIGHT}, R)
    assert "_pages_seen" not in other


# The reply the installed copy actually gave (2026-12-04 09:23, read from its database).
LOGGED_REPLY = """幫你整理好 591 租屋網符合**「深坑區／新店區、套房（獨立或分租）、租金 10,000 元內、可養寵物」**的即時篩選連結，點開就能直接看最新物件清單與屋況照片：

### 1. 新店區（套房＋可寵＋1萬內）
- **篩選連結**：  
  https://rent.591.com.tw/list?region=3&section=39&kind=2,3&rentprice=0_10000&other=pet
- **現況分析**：新店這類物件多分布在**安坑地區**（安康路沿線、安坑輕軌周邊）或**大坪林／景美溪周邊老公寓分租**。捷運總站或大坪林站附近的獨立套房若可寵，多半會在 1.2 萬以上，因此 1 萬內以安坑或分租套房最容易找到。

---

### 2. 深坑區（套房＋可寵＋1萬內）
- **篩選連結**：  
  https://rent.591.com.tw/list?region=3&section=45&kind=2,3&rentprice=0_10000&other=pet
- **現況分析**：深坑主要集中在**東南科大商圈（北深路三段）**與**老街周遭**。"""


def test_the_reply_from_the_log_is_caught_for_both_links():
    pages = {link_places._norm(WRONG_39): TITLES[WRONG_39], link_places._norm(WRONG_45): TITLES[WRONG_45]}
    wrong = link_places.misplaced(LOGGED_REPLY, OWNER, pages)
    assert [w["url"] for w in wrong] == [WRONG_39, WRONG_45]
    assert "新店區" in wrong[0]["asked"] and "深坑區" in wrong[1]["asked"]
    assert all(w["shown"] == ["泰山區"] for w in wrong)
