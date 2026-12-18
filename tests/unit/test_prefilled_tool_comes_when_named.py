"""browser_open_prefilled (866 tokens of definition) rode on every request - the weather, a
sum, a file being renamed (measured 2026-11-10: a simple turn carried ~6,300 tokens of
always-on tool definitions). It now comes with a request that names what it opens, with
the browser tools, or when asked for."""

from __future__ import annotations

import pytest

from app.agent import tool_selection as ts

NEEDS_IT = ["寄信給王老師說明天請假", "幫我寫信給房東", "查一下 Gmail 有沒有台電的信", "把明天下午三點開會加到 Google 日曆",
            "導航到楊梅火車站", "從這裡到桃園機場怎麼去", "幫我開一個新的試算表", "建立一份 Google 文件",
            "幫我用 Google 翻譯這段話", "把這篇分享到 LINE", "幫我找下週五飛東京的機票", "開一個 Meet 會議連結給我",
            "在我的雲端硬碟找報價單", "用 Outlook 寄給主管"]
DOES_NOT = ["今天台北天氣如何", "3600 的百分之十五是多少", "把桌面的照片按日期分資料夾", "明天下午三點提醒我交報告",
            "幫我把這支影片剪成 30 秒", "我好累喔", "台積電股價多少", "一百美金換台幣"]


def _tools(message: str) -> set[str]:
    fams = ts.select_families(message, {})
    schemas = [{"name": n} for n in set(ts.CORE) | {t for tools in ts.FAMILIES.values() for t in tools}]
    return {s["name"] for s in ts.narrow(schemas, fams)}


@pytest.mark.parametrize("message", NEEDS_IT)
def test_it_comes_with_a_request_that_names_what_it_opens(message):
    assert "browser_open_prefilled" in _tools(message), message


@pytest.mark.parametrize("message", DOES_NOT)
def test_it_does_not_ride_on_everything_else(message):
    assert "browser_open_prefilled" not in _tools(message), message


def test_it_comes_with_the_browser_tools_and_can_be_asked_for():
    assert "browser_open_prefilled" in ts.FAMILIES["browser"]
    assert "browser_open_prefilled" in _tools("打開 YouTube 播放周杰倫")          # a browser turn
    assert "prefilled" in ts.FAMILY_PURPOSE and "prefilled" in ts.catalog_text()   # request_tools can name it
    assert "browser_open_prefilled" not in ts.CORE
