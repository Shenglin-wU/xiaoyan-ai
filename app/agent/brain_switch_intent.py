"""Who is allowed to change 小言's brain — and when it may do so silently.

「我要他還是用 google 大腦 不要自動切換 要切換要問 還有切換提示只要顯示一次
使用者要他切回去就切回去」: with the Gemini project over its monthly spending cap,
every turn failed over to OpenAI on its own and every reply opened with the same
「已切換到 openai」 banner. Switching brains is the owner's decision: 小言 asks once,
says so once, and switches back the moment it is told to.

The hard part is not recognising the command — it is NOT stealing an ordinary
sentence. 「用 Google 查一下今天的天氣」 and 「幫我改用 Google 地圖導航」 were both read
as 「切回原本的大腦」, and the request the owner actually made was never carried out.
So a brain command has to look like a command about the brain: short, nothing else
being asked for in the same breath, and naming the brain rather than a company that
also makes maps.

Pure text classification. Nothing here reaches a provider.
"""

from __future__ import annotations

import re

APPROVE = "approve"
REVERT = "revert"

# Past this the sentence is doing something else as well.
MAX_COMMAND_CHARS = 18

_BRAIN_NOUN = r"(?:大腦|模型|brain|model)"
_BRAIN_NAME = r"(?:gemini|google|谷歌|openai|open ai|chatgpt|gpt|claude)"
# Any of these means it is a real task that happens to name a company.
_DOING_SOMETHING_ELSE = re.compile(
    r"查|搜尋|找|看|問|翻譯|導航|地圖|開啟|打開|下載|安裝|登入|寄|傳|貼|寫|算|整理|訂|買|"
    r"日曆|行事曆|信箱|mail|email|文件|試算表|表格|簡報|相簿|雲端|drive|meet|youtube", re.I)

_APPROVE_BARE_RE = re.compile(
    r"^(?:好|好的|好啊|可以|行|同意|沒問題|OK|ok|okay|嗯)(?:啊|喔|呀|吧|的)?[，,。.!！]?$", re.I)
# 「改用 OpenAI」 / 「先切到 ChatGPT」 — a switch verb and the brain that should answer.
_APPROVE_RE = re.compile(
    r"^(?:那?就|幫我|請|先)?(?:切換|切|換|改|轉)(?:過去|成|用|到)?\s*" + _BRAIN_NAME
    + r"\s*(?:" + _BRAIN_NOUN + r")?[，,。.!！]?$", re.I)
# 「切回原本的大腦」 / 「用回 Google」 / 「改回 Gemini 大腦」 / 「恢復原本的大腦」.
_REVERT_RE = re.compile(
    r"^(?:那?就|幫我|請|先)?(?:切換|切|換|改|轉|用|恢復)(?:回|返)?(?:去|來)?\s*"
    r"(?:原本的?|本來的?)?\s*(?:" + _BRAIN_NAME + r"|" + _BRAIN_NOUN + r")"
    r"\s*(?:" + _BRAIN_NOUN + r")?[，,。.!！]?$", re.I)
# 「切回去」 — only while another brain is actually in use.
_BARE_REVERT_RE = re.compile(
    r"^(?:那?就|幫我|請|先)?(?:切|換|改|轉)(?:回|返)(?:去|來)?(?:原本|本來)?[，,。.!！]?$")
_GOES_BACK = re.compile(r"(?:回|返|恢復)")


def classify(text: str, *, offer_pending: bool = False,
             switch_active: bool = False) -> str | None:
    """APPROVE / REVERT / None.

    A bare 「好」 is an approval only while 小言 is waiting for an answer about the
    brain, and a bare 「切回去」 is a revert only while another brain is in use;
    otherwise they are ordinary words in a conversation.
    """
    raw = str(text or "").strip()
    if not raw or len(raw) > MAX_COMMAND_CHARS:
        return None
    if _DOING_SOMETHING_ELSE.search(raw):
        return None          # it names a brand while asking for something else
    if _REVERT_RE.match(raw) and _GOES_BACK.search(raw):
        return REVERT
    if switch_active and _BARE_REVERT_RE.match(raw):
        return REVERT
    if _APPROVE_RE.match(raw) and not _GOES_BACK.search(raw):
        return APPROVE
    if offer_pending and _APPROVE_BARE_RE.match(raw):
        return APPROVE
    return None
