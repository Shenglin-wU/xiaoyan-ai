"""Two requests in one short sentence are both done (installed log, 2026-12-04 18:08).

「幫我把電腦音量調到15%，播放搖滾樂」: the model set the volume, and the loop ended the turn
right there on the volume tool's own words (the short-question shortcut, `_is_simple_lookup`,
which only knew joining words like 然後 / 順便). The music never played and nothing said so;
the owner had to ask again. Real loop, scripted model, stand-in tools.
"""

from __future__ import annotations

import uuid

from app.agent import executor, loop, progress, turn_context
from app.agent.providers.base import ProviderResponse, ToolCall
from app.agent.providers.scripted import ScriptedProvider
from app.tools import results


def _run(monkeypatch, said, script):
    ran = []

    def run_tool(name, args, **kw):
        ran.append(name)
        if name == "system_set_audio":
            return results.ok("已調整喇叭，音量 15%。", {"after": {"volume_percent": 15}}, verified=True)
        return results.ok("已開始播放搖滾樂。", {"url": "https://www.youtube.com/"}, verified=True)

    monkeypatch.setattr(executor, "run_tool", run_tool)
    model = ScriptedProvider(script)
    try:
        env = loop.run_tool_loop(model, said, conversation_id="two-" + uuid.uuid4().hex)
    finally:
        turn_context.set_owner_text("")
    return env, ran, len(model.calls)


VOLUME = ProviderResponse(tool_calls=[ToolCall("system_set_audio", {"volume_percent": 15}, "v1")])
PLAY = ProviderResponse(tool_calls=[ToolCall("browser_navigate", {"url": "https://www.youtube.com/"}, "p1")])


def test_the_sentence_from_the_log_gets_both_done(monkeypatch):
    env, ran, calls = _run(monkeypatch, "幫我把電腦音量調到15%，播放搖滾樂",
                           [VOLUME, PLAY, "音量調到 15%，搖滾樂也開始播了。"])
    assert ran == ["system_set_audio", "browser_navigate"] and calls == 3
    assert env["status"] == progress.DONE


def test_one_request_still_ends_on_the_tools_own_words(monkeypatch):
    env, ran, calls = _run(monkeypatch, "音量調到15%", [VOLUME, "不應該被問到"])
    assert ran == ["system_set_audio"] and calls == 1
    assert env["friendly_message"].startswith("已調整喇叭")


def test_which_sentences_are_several_requests():
    several = loop._asks_for_several_things
    assert several("幫我把電腦音量調到15%，播放搖滾樂")
    assert several("打開YouTube，播放音樂，把那個音量調小一點")
    assert several("幫我查明天的天氣提醒我帶傘")
    assert not several("幫我打開YouTube播放工作音樂")          # a place and one thing there
    assert not several("把剛剛的提醒改成四點")                   # 提醒 as a noun
    assert not several("音量調到15%")
    assert not several("我後天有什麼行程？")
