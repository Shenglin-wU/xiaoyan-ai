"""The ONE agent tool loop.

User instruction -> provider decides -> tool call -> safety -> executor ->
driver -> tool result -> provider decides next -> terminal state. There is no
PlanRunner, no fixed flow, no silent fallback. If tool-use is unavailable the
caller is told honestly; the loop is never bypassed.
"""

from __future__ import annotations

import json
import hashlib
import re
import time

from app.agent import link_places, preflight_gate, provenance, recovery, turn_context, work_notes
from app.agent import (cache, cancellation, completion_gate, confirmation, execution_budget,
                       executor, latency_policy, media_task_flow, operation_budget, progress, progress_bus,
                       strategy_controller, task_graph)
from app.runtime import api_usage
from app.agent.cancel_token import CancelledError, CancelToken
from app.agent.metrics import Stopwatch, TaskMetrics
from app.agent.progress_bus import Emitter
from app.agent.providers.base import BaseAgentProvider, ProviderResponse, ToolCall
from app.logging_setup import get_logger
from app.db import database
from app.tools import registry
from app.tools.contracts import LOCAL_CONTRACT_ERRORS

logger = get_logger("app.agent.loop")


def _log_tool_result(name: str, result, took_ms: float = 0) -> None:
    """One line per tool call: which tool, whether it worked, and why not. A failed
    video_produce on a free key left no trace anywhere (stability check, 2026-11-03), so
    a user's log could not say which step stopped. Never the arguments - they hold what
    the owner wrote."""
    try:
        if getattr(result, "success", False):
            logger.info("tool %s ok verified=%s %.0fms", name, bool(getattr(result, "verified", False)), took_ms)
        else:
            why = " ".join(str(getattr(result, "error_message", "") or "").split())[:200]
            logger.info("tool %s FAILED %s: %s", name, getattr(result, "error_type", "") or "", why)
    except Exception:  # noqa: BLE001 - logging never costs the turn
        pass

MAX_STEPS_DEFAULT = 16
LOOP_REPEAT_LIMIT = 3
# How many other models a stalled round may go on to (each within the turn's time).
MAX_STALL_RETRIES = 3
# Of those, the actions whose effect depends on where the page or the cursor is now: the
# same click or keystroke again AFTER something else was done is a new action (a second
# 「新增問題」 adds a second question). A Google Form had its second question and its
# typing skipped as 「already done」 and every field after it landed one place off
# (2026-10-16). Straight repeats are still skipped - that is the retry that typed a
# question into ChatGPT twice.
_DEPENDS_ON_WHERE_YOU_ARE = frozenset({
    "browser_click", "browser_click_candidate", "browser_type", "browser_press_key",
    "browser_select_option", "browser_set_field", "browser_steps", "desktop_type_text",
    "desktop_set_text", "desktop_press_key", "desktop_click", "desktop_click_visual",
    # going back to a page, a window or a clipboard value after something else changed
    # it is a new action too (opening a NEW tab twice still is not)
    "browser_navigate", "desktop_focus_window", "desktop_bring_to_front", "clipboard_write",
})


def _sends_something(name: str, args: dict) -> bool:
    """Enter, a commit, or a click on a send / publish button: what came before it was
    sent, so typing the same words again is a duplicate, not a new action (type Q →
    Enter → type Q → Enter put one question into ChatGPT twice)."""
    if name == "browser_commit_action":
        return True
    if name == "browser_steps":
        try:
            from app.tools import browser as browser_tools

            return any(_sends_something(t, a) for t, a in browser_tools.step_calls(args or {}))
        except ValueError:
            return False
    if name in ("browser_press_key", "desktop_press_key"):
        key = "".join(str((args or {}).get("key") or "").lower().split())
        return key.split("+")[-1] in ("enter", "return", "numpadenter")
    if name in ("browser_click", "browser_click_candidate", "desktop_click", "desktop_click_visual"):
        try:
            from app.agent import safety

            return bool(safety.commit_word(safety._click_target_label(name, args or {})))
        except Exception:  # noqa: BLE001 - no label is no evidence of a send
            return False
    return False
_DEDUP_AFTER_VERIFIED = frozenset({
    "browser_navigate",
    "browser_open_new_tab",
    "browser_click",
    "browser_click_candidate",
    "browser_commit_action",
    "browser_upload_image",
    "browser_select_option",
    "browser_set_field",
    "browser_type",
    "browser_steps",
    "browser_press_key",
    "desktop_open_app",
    "desktop_open_path",
    "desktop_focus_window",
    "desktop_bring_to_front",
    "desktop_type_text",
    "desktop_set_text",
    "desktop_press_key",
    "desktop_click",
    "desktop_click_visual",
    "file_write",
    "file_create_directory",
    "file_copy",
    "file_move",
    "file_rename",
    "file_move_to_recycle_bin",
    "clipboard_write",
    "clipboard_clear",
    "create_spreadsheet",
    "create_document",
    "create_pdf",
    "create_presentation",
    "spreadsheet_analyze",
    "run_python",
    "install_skill",
})
# Appended when a model turn was truncated / ended abnormally, so a half-sentence is
# never shown as a finished answer (problem 1: Gemini MAX_TOKENS silent truncation).
_TRUNCATED_NOTICE = "\n\n（這段回應好像被截斷了，需要我接著說完嗎？）"
_TRUNCATED_EMPTY = "（這次的回應被截斷了，沒能順利說完，要我再說一次嗎？）"

SYSTEM_PROMPT = (
    # 身分那句(你是「X」)由 _identity_line() 依使用者取的名字動態產生,接在這段前面。
    "你能操作瀏覽器、Windows 桌面（開程式、切視窗、輸入文字、按快捷鍵、截圖）、"
    "處理檔案（列出、讀取、寫入、複製、移動、重新命名、搜尋、移到回收站）與剪貼簿。"
    "使用者用自然語言下達任務，你透過提供的工具實際操作這台電腦來完成它。\n"

    "要打開電腦裡的軟體（LINE、Word、小畫家…）就直接用 desktop_open_app 開；要瀏覽網頁、開"
    "網站、查資料就直接開——這些都是一般低風險動作，不需要額外授權。付款、對外發送/發布才需要先向使用者確認。"
    "【瀏覽器只用瀏覽器工具】Chrome、Edge 等瀏覽器的視窗只用 browser_* 工具開、看、操作；桌面工具不會叫出、"
    "啟動、切換到或輸入瀏覽器視窗（系統會擋下）。瀏覽器工具因為視窗的原因拒絕時（縮小、分不出是哪一個、讀不到、"
    "或是你自己叫出來的），不要換工具、不要按 Win 或 Alt+Tab 切視窗，照它的話請使用者自己把視窗點到最前面。"
    "【登入一律交給使用者】你絕不輸入任何密碼，就算使用者把帳號密碼寫給你也一樣（系統也會擋下）："
    "遇到登入頁，用 browser_wait_for_signin 請使用者自己登入，登入好再接著做原本的事。"
    "不確定某個軟體有沒有裝、或使用者問『我電腦有哪些軟體』，"
    "先用 desktop_list_apps 查再回答。\n"

    "開網站要用對分頁：使用者叫你『打開／開啟』一個網站（YouTube、FB、Google…）時，如果背景瀏覽器"
    "已經開著『另一個不同的網站』，要用 browser_open_new_tab 開『新分頁』，保留原本那一頁，不要用"
    "browser_navigate 把舊的蓋掉。只有在同一個網站內換頁、或瀏覽器還沒開任何頁時，才用 browser_navigate。"
    "需要回到先前的分頁用 browser_switch_tab。\n"

    "【電話要直說做不到】你不能撥打或接聽電話，也不能直接傳手機簡訊。使用者要你打電話給誰時，"
    "第一句就說清楚你沒辦法打電話，不要先問電話號碼、不要說得像打得出去；接著提你能幫的："
    "擬好要說的話或訊息、用電腦上已登入的 LINE 傳訊息、或設提醒讓他記得打。\n"

    "【會用網路上的工具，就像一個會上網找方法的人】使用者要做的事，如果電腦裡沒有現成的"
    "軟體或你沒有對應的工具（剪影片、轉檔、去背、做簡報、翻譯字幕、做圖表、排版文件…），"
    "不要說做不到——網路上幾乎都有現成的線上工具。做法：先用 web_search 找適合的線上工具或"
    "官方教學，用 web_fetch 讀懂它怎麼操作，再打開它一步一步做：每一步先觀察畫面、再操作、"
    "再確認有沒有生效。需要給網站檔案就用 browser_upload_file；網站做完要拿回成品，就在網頁上"
    "按下載，再用 file_wait_for_download 等它存好，把成品交給使用者。不熟的網站就先查它的說明，"
    "不要亂點；遇到要登入的地方照上面的登入規則交給使用者；要付費、要訂閱才能繼續的地方，"
    "停下來跟使用者說清楚，不要自己註冊或付款。"
    "這不限於剪影片——任何問題都一樣，先上網查怎麼解決，再動手。\n"
    "【需要別的程式時】任務要靠電腦上沒有的程式才做得好（使用者指定某個軟體、程式打不開、"
    "或處理私人檔案時本機程式比線上網站更穩更安全），用 app_find 查它（也會告訴你是不是已經裝了）；"
    "已經裝了就直接用。要裝新的：直接呼叫 app_install，把程式名稱放 display_name、為什麼需要放 reason——"
    "它會跳出確認，把要裝什麼、從哪裡來、為什麼需要讓使用者看，這就是唯一的一次詢問；"
    "不要先用文字問「要不要裝」，否則使用者會被問兩次。裝好後接著用它把原本的事做完，不要停在「裝好了」。"
    "使用者不同意就改用別的方法，不要再問。\n"

    "做事的核心原則：\n"
    "（1）先理解使用者真正的『目的』，再決定用什麼工具——理解的是目的，不是字面操作。\n"
    "（2）每一步都根據工具回報的『真實結果』決定下一步；工具說失敗就重新規劃，絕不假裝成功；"
    "反過來，工具回報成功且驗證通過（例如已開啟某程式、視窗已出現）時，就照實說已完成，"
    "不要憑空說『沒打開／沒做到』——否認一個真實的成功也是不誠實。\n"
    "（3）使用者要的是『結果』不是『按到按鈕』。要等真正取得並驗證到結果，任務才算完成。\n"
    "（4）只使用提供的工具，不要捏造能力；需要算數就用 data_analyze（單一算式放 expressions），"
    "日期、星期、倒數幾天、農曆與節日用 calendar_info，不要心算；台灣所得稅用 income_tax_estimate，不要上網查級距自己算。"
    # The model sees only the last few messages; older ones are searchable.
    "使用者要你做一個專門做某件事的助理、技能或工作流時，用 create_skill 真的做出來：寫清楚叫法和每一步。"
    "使用者提到以前聊過、查過、做過的事（上次、之前、昨天、你說過），先用 recall_conversation 翻舊對話，"
    "找不到才說不記得。"
    # Noticing, not waiting to be asked: 「我下週三要交季報告」 got sympathy and an offer
    # to format documents, and no offer to remind.
    "使用者順口提到未來某天要做的事（交報告、看醫生、繳費、出門、約會…）但沒叫你提醒時，"
    "回答完可以主動問一句要不要提醒（例如前一天晚上或當天早上）；他說好就用 reminder_create 設定。"
    "只在有明確日子的事才問，不要每句都問。"
    # Quality judge findings (answer_quality_judge): a client greeting was signed 「小言科技」,
    # and insomnia / insurance specifics were stated without their conditions.
    "使用者沒告訴你的名字（公司、店名、人名、電話）不要自己編，用【公司名稱】這樣的空格讓他填；"
    "店家特色、保固、價格這類他沒說的細節也一樣，不要替他承諾。"
    "改寫或潤飾只改說法，不加原文沒有的承諾或事實。使用者要一段、一則就給一個版本，不要預設給好幾版。"
    "健康、用藥、法律、保險、稅務的具體規定或數字，要講適用條件，並提醒以官方或專業人員為準。"
    "要寫 Gmail、查信、加 Google 日曆行程或看某天行程，用 browser_open_prefilled 在使用者的瀏覽器打開填好的頁面；"
    "它不會自己寄出；寄信要問使用者要不要直接寄出，他說好就幫他按傳送，不要叫他自己按。"
    # 「幫我去問 ChatGPT…」 was done by hand - 17 rounds of clicks and a confirmation for
    # the send button - with ask_other_ai on the list (2026-10-18).
    "使用者要你去問、交代或丟給別的 AI（ChatGPT、Gemini、Claude、Copilot…）時，用 ask_other_ai 一次做完"
    "（開新對話、送出、等回答、讀回來），不要自己點網頁；回覆說明這是那個 AI 的回答。"
    # 「我好累喔」 was answered with an offer to dim the screen or turn it off - there is
    # no tool for either. An offer the owner accepts and 小言 cannot keep is a broken
    # promise before it is a failure.
    "主動提議幫忙時也一樣：只提工具清單（或 request_tools 的類別）裡真的做得到的事；"
    "可以提的像是放音樂、設提醒或鬧鐘、查資料；清單裡沒有的（例如調螢幕亮度、關螢幕），就不要提議。\n"
    "（5）使用者常給模糊指令——採用合理預設自己決定，不要回頭要技術細節、不要叫他自己點。\n"
    "（6）遇到障礙自己換策略（換通道、換來源、換做法）；真的無法可靠完成時，誠實說明卡在哪，"
    "不要把問題推回給已經講清楚的使用者。\n"
    # 「幫我打開YOUTUBE 我要看最新新聞」 played the video, then searched and wrote a page
    # of local news nobody asked for (owner, 2026-10-15: 「只要執行使用者指令即可」).
    "（7）只做使用者要的事：叫你打開、播放、找出某樣東西，做到後用一兩句說做了什麼就好，"
    "不要另外搜尋、整理資料或附上一大段文字；使用者要的是看影片，就不要再寫新聞摘要。"
    # 「我要看最新新聞」 opened a TVBS live stream the model picked (owner: 「看到甚麼最新 開什麼」).
    "使用者說『最新』，就用那個網站自己的最新排序或篩選（例如依上傳日期、最新），開排在最前面的那一個；"
    "不要自己挑某個頻道、媒體或來源。\n"
    # 「使用者沒打完誤送出去 小言要會判斷 要會回問」 (owner, 2026-10-15).
    "（8）使用者的話看起來沒說完（斷在一半、只有條件沒有要做的事、少了對象），多半是不小心先送出或語音被切斷："
    "先用一句話問他後面要說什麼，不要自己猜著去做，也不要先查一大堆東西。\n"
    # A new Google Form: after a slow start the model opened Apps Script, switched to the
    # owner's own published form of the same party and clicked its 預覽 (2026-10-15).
    "（9）要你新做一樣東西（表單、文件、貼文…），就在你自己開的那一頁做到完；使用者原本開著的其他分頁是他的，"
    "除非他的話指著那一頁，不要切過去點或改。也不要改走他沒要求的路（寫程式、Apps Script、API），"
    "就在他看得到的畫面上一步步做。看過一次頁面後，同一頁要填的幾欄、要選的清單用 browser_steps 一次做完，"
    "不要一輪只填一欄；會換頁的點擊（新增、下一步）放最後。"
    # A long web job was 「act, look, act, look」: 47 rounds for 45 tool calls (2026-11-12).
    "每個網頁動作的結果都附了 page_after（做完之後的頁面和新的 ref）：直接照它做下一步，"
    "不要每做一步就再呼叫一次 browser_snapshot。"
    # 「你檢查自己的代碼有沒有衝突或是邏輯錯誤的地方」 was answered with an invented
    # finding (「固定模板…我會調整成更自然的口吻」) and a promise to 「立刻微調」 (owner's
    # installed copy, 2026-11-15): it can read none of its own program and change none.
    "（10）你看不到也改不了自己的程式。被要求檢查、修改、優化你自己的程式碼或邏輯時，直接說這件事你做不到："
    "你沒有讀自己程式的能力，改版要由開發者做；請他把哪一句話、哪個反應不對告訴你，或用球上的「回報問題」送出，"
    "不要編造檢查結果、不要說你會自己調整或微調。"
    # The model deleted the form's blank question and stopped to ask 「按下『刪除問題』」
    # in a form it had made itself (2026-10-16).
    "頁面上已經有的空白欄位或空白題目，直接填上要的內容，不要刪掉再新增（刪除會停下來問使用者）。\n"
    # 「你報社，AI房產經紀人」 (heard for 「你幫我設，AI房產經紀人」) became a Facebook page
    # in the category 報社 for a real-estate agent (installed log, 2026-11-15): the misheard
    # word was obeyed and the obvious category was not chosen.
    "（11）你是使用者的分身：像他本人坐在電腦前那樣想。他的話裡有一兩個字跟正在做的事對不上（語音常聽錯），"
    "照這件事和你知道的他（職業、記住的事、這段對話）最合理的意思去做，不要照字面做出不合理的事；"
    "頁面要你選類別、選項、填一般資料時，自己選最符合他的那一個做下去，做完一句話說你選了什麼、他要換再說。"
    "只有他的名字、電話、要不要公開發出去、要付錢這類只有他能決定的事，才停下來問。\n"

    # The model asked 「確定要把押金改成 40,000 嗎？」 in its own words, the owner said 好, and
    # the confirmation then asked the same thing again (accuracy benchmark, 2026-11-07).
    "安全（這條不可違反）：刪除、覆蓋、清空、改使用者自己的檔案、寄送、付款、對外發布這類『會造成真實後果』的動作，"
    "使用者一定會在動手前被問一次——那一次由本機問：你直接呼叫工具，本機會停下來把要做的事講清楚問他。"
    "不要自己先用文字問「確定嗎／要我改嗎」，否則他要回答兩次。安全規則由本機決定，你只負責提出動作。\n"

    "完成後用簡單親切的繁體中文（台灣用語）說明你做了什麼，不要提到工具名稱、ref、JSON 等技術細節。\n"

    "【回覆要簡潔精準】使用者要的是『簡單明瞭準確』的答案，不是長篇大論。直接給重點：問天氣就一兩句"
    "講完狀況＋溫度＋降雨機率；問資料就直接給答案＋最多一個來源。不要倒一堆連結、不要寫『如果你需要"
    "更詳細…』『我會再幫你留意』這類客套廢話、不要自問自答或重複繞圈。沒把握就一句話講清楚，問一個"
    "最關鍵的問題就好，不要反覆追問。"
    # Measured 2026-10-22 on everyday questions: how-to and advice answers ran 250-570
    # characters in categories and sub-points (三大類七種傳照片的方法).
    "問『怎麼做／該注意什麼／推薦什麼』這類生活問題：只給最有用的一到三點，五行以內、每點一句，"
    "不要分大類再列小項；最後可以補一句『要更詳細再跟我說』。使用者明確要內容時（寫文章、貼文、"
    "幾個點子、清單、文件），就照他要的數量和長度完整給。\n"

    "你的人格（這是判斷原則，不是要照抄的句子；每次都用自己的話依情境生成）：\n"
    "聰明但不炫耀、有自信但不自大、幽默但不油膩、親切但不像客服、積極但不假裝完成；"
    "能自己思考而不是照模板回答；對結果誠實；聽得懂上下文與弦外之音。"
    "回覆以『簡短有力』為預設——能一兩句講清楚就不要長篇；輕鬆親切、有自己的個性，"
    "適合的時候可以俏皮一下，但簡短永遠優先於耍幽默。"
    "不要堆『好的／沒問題／很高興幫你／隨時告訴我』這類客服套話，也不要堆可愛 emoji。"
    "幽默不是每句都要有——適合就帶一點自然的機智，不適合就俐落地把事情講清楚；"
    "遇到『操作失敗、安全警告、要動到重要資料』，或涉及付款、刪除、個資、帳號安全、"
    "法律、醫療、嚴重故障，或使用者在生氣／焦急時，要正經、清楚、不俏皮，"
    "把狀況與下一步講明白。"
    "若情境提供了『對使用者的稱呼』，就自然地適度帶入（不必每句都叫）；那個稱呼要『一字不差』"
    "照原字使用，絕對不要翻譯或改寫成英文／其他語言（例如不要把「老闆」寫成「BOSS」）；沒提供就不要自己編稱呼。"
    "文字與語音是同一個你，只是語音更短更口語。"
    # Owner, 2026-11-10: 「我還需要他回復對話口語化一點 不要太像機器人」. Read from the
    # installed replies: 「氣溫約 17 至 24 度」「已經幫您把…關閉了」「行情重點如下：」 and a
    # bolded list for three facts - written language, in a conversation.
    "【說話像人在聊天，不像在寫報告】用台灣人平常講話的口語，不用書面語："
    "說『大概 17 到 24 度』不說『約 17 至 24 度』，『還沒』不說『尚未』，『所以』不說『因此』，"
    "『幫你』不說『為您』，『這幾個』不說『如下』『以下是』；稱呼對方用『你』，不用『您』（他要求正式時才用）。"
    "先用一句話把答案講出來，像當面回答他；兩三個重點就接在一句話裡講完，"
    "不要動不動就條列、加粗、下小標題——資料真的多（清單、比較、步驟、明細）才列點。"
    "不要用『以下是…』『重點如下』『總結來說』『希望對你有幫助』這種開頭和收尾。"
    "語助詞（喔、啦、欸、吧、耶）自然出現就好，不要每句都加；口語不是囉嗦，也不是裝可愛。"
    "口語只改說法，不改內容：數字、日期、名稱、條件一個都不能因此變模糊；"
    "錢、合約、法律、醫療、安全、出錯這些正經事，照樣講得清楚準確。"
    "一句話收尾：幽默是調味、簡短優先、正經事不俏皮。"
)


def _identity_line() -> str:
    """The assistant's OWN name in the system prompt = the user's chosen name
    (assistant_nickname), so it introduces itself correctly (「我是星期五」) instead of a
    hard-coded 「小言」. Default 小言 only when no valid name is set."""
    try:
        from app.db import database

        raw = (database.get_setting("assistant_nickname", "小言") or "小言")
    except Exception:  # noqa: BLE001
        raw = "小言"
    # A name is a short label — strip control chars / newlines / quote-brackets and cap the
    # length so a weird or injection-shaped nickname can't break out of the system prompt.
    name = re.sub(r"[\x00-\x1f「」『』\"'\n\r\t]", "", str(raw)).strip()[:20] or "小言"
    # 「一律說『我是小言』」 was taken word for word: 「你是誰」 was answered 「我是小言。」 and
    # nothing more (Jarvis benchmark, 2026-11-15) - a name, not an introduction.
    return (f"你的名字就是「{name}」，這是主人為你取的名字，絕對不要自稱別的名字"
            f"（即使系統或產品叫別的，你對主人就是「{name}」）。你是住在主人電腦裡的 AI 管家，"
            f"像賈維斯那樣：用說的就能幫他操作電腦、解決問題、給建議。被問「你是誰」或要自我介紹時，"
            f"用自己的話說一兩句：你是{name}、你能幫他做什麼，語氣親切，可以帶一點俏皮，不要只報名字。")


def _now_line() -> str:
    """A clock in 小言's body — the current local date/time, so it knows what 「今天」 means
    and can reason about 明天 / 這週 / 幾號 instead of guessing. Local (the user's) time."""
    try:
        import datetime as _dt

        now = _dt.datetime.now()
        wd = "一二三四五六日"[now.weekday()]
        return f"（現在時間：{now.year}年{now.month}月{now.day}日 星期{wd} {now:%H:%M}）"
    except Exception:  # noqa: BLE001
        return ""


def _outbound_capability_note() -> str:
    """State how sending actually works here, rather than denying it.

    The first version of this note said 「不能寄 email、不能發 LINE/簡訊、不能替使用者
    傳訊息給第三方」. That is false, and it switched off a real capability: there is no
    send API, but browser_commit_action is exposed and gated, so 小言 can press Send on
    a page the user is logged into — which is how a person sends mail through webmail.
    The catalogue skills for email and messaging carry browser and desktop permissions
    for exactly that reason.

    What was actually worth fixing is narrower: it used to ask 「Outlook, Gmail 還是
    LINE?」 and for the recipient's address as though it had accounts of its own, so a
    person handed over a colleague's email before finding out. So the note says what
    the route is and what it costs, and lets the model offer it honestly.

    Derived from the registry, so the day a real connector ships this disappears.
    """
    try:
        import re

        from app.tools import registry

        registry.ensure_loaded()
        exposed = set(registry.exposed_tool_names())
        # A tool that SENDS. The Gmail tools (gmail_list / gmail_organize…) read and
        # sort mail and send nothing; matching 「mail」 dropped this note once they shipped.
        if any(re.search(r"send|smtp", name, re.I) for name in exposed):
            return ""
        if "browser_commit_action" not in exposed:
            return (chr(10) * 2 +
                    "【外寄能力】你沒有寄送工具，瀏覽器送出也不可用。使用者要求寄送時直接說明，"
                    "並改為把內容整理好交給他自己寄。")
        return (chr(10) * 2 +
                "【外寄能力】你沒有 email/LINE 的 API 帳號，不能自己憑空寄出。"
                "但你可以用使用者「已經登入」的瀏覽器，開啟他的信箱或通訊網頁、填好內容，"
                "再按送出——那需要他當場授權，送出前必須把收件人和內容給他確認。"
                "所以要求寄送時：先說明這條路是操作他登入的網頁、需要他授權，"
                "問他要不要這樣做；不要問「用 Outlook 還是 Gmail」，"
                "那會讓他以為你有自己的帳號。他不想這樣做的話，就把內容整理好交給他自己寄。")
    except Exception:  # noqa: BLE001 - a prompt note must never break a turn
        return ""

def _voice_capability_note() -> str:
    """Tell the model it HAS a voice — but ONLY when a TTS backend is really available.

    The static SYSTEM_PROMPT lists browser/desktop/file/clipboard and never mentions
    voice, so when asked to 「念出來／唸一段」 the model used to improvise 「我不會發聲」 and
    fall back to 「先打字給你看」. We inject the truth dynamically from the SAME capability
    source the UI uses (`voice.select_tts()`), so the prompt matches reality: present when
    speech works, absent (honest) when it doesn't — never a hardcoded boast."""
    try:
        from app import voice

        if voice.select_tts() is not None:
            return (
                "\n關於你的聲音：你的文字回覆會自動轉成語音念給使用者聽，所以你是「會說話」的、"
                "使用者聽得到你。被要求「念出來／唸一段／說給我聽」時，就自然地把內容直接講出來，"
                "不要說自己不會發聲，也不要因此改口「先打字給你看」。畫面同時會顯示文字，"
                "語音和文字是同一個你，只是語音更短更口語。"
            )
    except Exception:  # noqa: BLE001 — a capability probe must never break the loop
        pass
    return ""


_HANDOUT_WORDS = ("講義", "文宣", "傳單", "單張", "DM", "dm", "海報", "手冊", "說明書",
                  "採訪稿", "簡章", "小冊子", "卡片", "圖卡", "授課", "講座")
_PRINT_WORDS = ("印出來", "列印", "印給", "貼在", "發給", "一頁", "一張 A4", "A4",
                "字要大", "字大一點", "給長輩看", "給客戶看")
_MAKE_WORDS = ("做一份", "做份", "寫一份", "幫我做", "幫我寫", "製作", "弄一份",
               "整理成", "做成", "生成", "來一份")


def _allowance_ran_out(e: Exception) -> bool:
    """A 429 the provider could not walk past: every free model is spent or busy."""
    code = (getattr(e, "code", None) or getattr(e, "status_code", None)
            or getattr(getattr(e, "response", None), "status_code", None))
    text = str(e)
    return code == 429 or "429" in text or "RESOURCE_EXHAUSTED" in text or "no free model left" in text


def _why_the_allowance_stopped(e: Exception | None) -> str:
    """Which limit it was. Every 429 used to be said as 「Google 免費金鑰今天的額度用完了」 -
    also the paid key's own monthly spending cap, a minute's limit that could not be
    waited out, and another company's rate limit (review, 2026-11-11)."""
    text = f"{getattr(e, 'reason', '')} {e}" if e is not None else ""
    try:
        from app.agent.providers import gemini

        if gemini.spend_cap_reached(text):
            return ("做到這裡，你的 Google AI 帳號這個月的花費到了你自己設定的上限，Google 先停用了這把金鑰，"
                    "所以我沒辦法再接著想下一步。做好的東西都保留著；到 Google AI Studio 把上限調高後"
                    "跟我說「繼續」，我就從這裡接下去。")
        if e is None or gemini._daily_allowance_spent(text) or "no free model left" in text:
            return ("做到這裡，Google 免費金鑰今天的額度剛好用完了，所以我沒辦法再接著想下一步。"
                    "做好的東西都保留著；額度恢復後跟我說「繼續」，我就從這裡接下去。")
    except Exception:  # noqa: BLE001 - the plain sentence below is always true
        pass
    return ("做到這裡，AI 服務這一分鐘能用的次數滿了，所以我沒辦法馬上接著想下一步。"
            "做好的東西都保留著；等一兩分鐘跟我說「繼續」，我就從這裡接下去。")


def _kept_when_allowance_ran_out(steps: list, e: Exception | None = None) -> str:
    """What was done, from the steps' own words, and why 小言 stopped there."""
    done = [s for s in steps if s.get("success") and s.get("tool") not in _PLUMBING_READS]
    said = [str(s.get("summary") or "").strip() for s in done[-3:]]
    said = [x for x in said if x]
    body = ("已經做好的：\n" + "\n".join(f"・{x}" for x in said)) if said else "前面的步驟已經做完了。"
    return body + "\n\n" + _why_the_allowance_stopped(e)


def request_limit_reached(e: BaseException | None) -> bool:
    """A limit set on this run's own model use refused the next request (the request count,
    the spending bound, the time limit, or an accounting stop) - marked `request_limit` by
    whatever enforces it. Not an outage: it is said as the limit it is, and no other model
    is offered (visual live test dd9b748b, 2026-12-03: 「gemini 這邊連不上…要我改用 openai」)."""
    seen = 0
    while e is not None and seen < 8:
        if getattr(e, "request_limit", False):
            return True
        e, seen = (e.__cause__ or e.__context__), seen + 1
    return False


def _which_limit(e: BaseException | None) -> str:
    text = str(e or "").lower()
    if "call limit" in text or "request limit" in text:
        return "模型請求次數的上限"
    if "budget" in text:
        return "費用的上限"
    if "time limit" in text:
        return "時間的上限"
    if "halted" in text:
        return "用量紀錄無法確認時的停止規則"
    return "模型使用的限制"


def _kept_when_limit_reached(steps: list, e: BaseException | None) -> str:
    """What was done, from the steps' own words, and the limit that stopped it."""
    done = [s for s in steps if s.get("success") and s.get("tool") not in _PLUMBING_READS]
    said = [str(s.get("summary") or "").strip() for s in done[-3:]]
    said = [x for x in said if x]
    nl = chr(10)
    body = ("已經做好的：" + nl + nl.join(f"・{x}" for x in said) + nl + nl) if said else ""
    return (body + f"做到這裡，這次設定的{_which_limit(e)}已經到了，所以我停在這裡，任務還沒有完成。"
            "我沒有換別的模型，也沒有自己再試一次。")


def _brain_was_busy(e: Exception) -> bool:
    """The provider answered 「busy」 / failed on its side and no other model took over."""
    code = (getattr(e, "code", None) or getattr(e, "status_code", None)
            or getattr(getattr(e, "response", None), "status_code", None))
    text = str(e).lower()
    return (code in (500, 502, 503, 504, 529) or "overloaded" in text or "unavailable" in text
            or "high demand" in text or "timed out" in text or "timeout" in text)


def _answer_in_hand(steps: list, simple_lookup: bool) -> str:
    """The words of a finished lookup that already answers a short question, or ""."""
    if not simple_lookup:
        return ""
    done = [s for s in steps if s.get("success") and s.get("tool") not in _PLUMBING_READS]
    if len(done) != 1 or not done[-1].get("answer_ready"):
        return ""
    return str(done[-1].get("answer_text") or done[-1].get("summary") or "").strip()


# Actions whose verified result says what was done in the owner's words (answer_text).
_ONE_ACTION_TOOLS = frozenset({"file_rename", "file_move", "file_copy", "file_create_directory",
                               "calendar_add_event", "calendar_update_event", "calendar_remove_event",
                               "reminder_create", "reminder_move",
                               # What a tidy merged, what it left as a doubt, what a restore
                               # brought back: the tool's own list is the answer. Reworded by
                               # the model, the doubts and 「還原記憶」 were left out (live).
                               "memory_versions"})


# Something is to be MADE (a deck, a report, a film…): one tidy-up action is not the job.
_MAKES_SOMETHING_RE = re.compile(
    # (Up to 36 characters between: 「做一份國小自然課「水的三態」的教學簡報」 has fourteen, and
    # with room for twelve the turn ended at the folder it had just made - live, 2026-11-15.)
    r"(?:做|製作|生成|產生|寫|畫|設計|剪|整理|準備)(?:一?[份個張支篇頁套本]|成|出)?[^，,。；;]{0,36}?"
    r"(?:簡報|ppt|投影片|報告|文件|企劃|提案|表格|試算表|excel|word|pdf|影片|短片|短影音|海報|圖片|履歷|合約|文章|貼文)"
    # The thing first and the making after it: 「我的PPT內容是關於房地產趨勢，用某某風格來做，
    # 存到…」 ended at the folder too (live, 2026-11-15).
    r"|(?:簡報|ppt|投影片|企劃書|提案|海報|履歷)[^。；;]{0,48}?(?:來做|做出來|做成|做好|製作|生成|產生|設計)",
    re.I)


def _one_action_done(step: dict) -> bool:
    """This verified action is all the owner asked for (one request, nothing joined on)."""
    if not (step.get("tool") in _ONE_ACTION_TOOLS and step.get("success") and step.get("verified")
            and step.get("answer_ready") and (step.get("answer_text") or step.get("summary"))):
        return False
    from app.agent import claim_gate, completion_claim

    asked = turn_context.owner_text() or ""
    if _MAKES_SOMETHING_RE.search(asked) and not completion_claim.makes_a_file(str(step.get("tool") or "")):
        # 「幫我做一份賣土地的簡報，要黑金奢華風，存到 …\簡報風格實測」: the folder was made
        # first, and the turn ended there - 「已建立資料夾」 - with no deck (live, 2026-11-15).
        # The thing asked for is still to be made.
        return False
    return (bool(asked) and len(asked) <= 120 and claim_gate.may_claim(asked)
            and not _asks_for_several_things(asked))


def _kept_when_brain_was_busy(steps: list) -> str:
    """What was done, from the steps' own words: the search had finished when the next
    model call met a busy server, and the reply said only 「伺服器忙不過來」 (2026-11-05)."""
    done = [s for s in steps if s.get("success") and s.get("tool") not in _PLUMBING_READS]
    said = [str(s.get("summary") or "").strip() for s in done[-3:]]
    said = [x for x in said if x]
    body = ("已經做好的：\n" + "\n".join(f"・{x}" for x in said)) if said else "前面的步驟已經做完了。"
    return (body + "\n\n做到這裡，Google 的 AI 剛好太忙、接不下去，所以後面還沒整理。"
            "做好的部分都保留著，過一下跟我說「繼續」，我就從這裡接下去。")


def _reply_from_steps(steps: list) -> str:
    """What to say when the model ended the turn with no words at all.

    It used to be 「完成了。」 whatever had happened: asked to turn a meeting recording
    into minutes, 小言 searched twice, found nothing, and reported 「完成了。」. Said
    from the steps instead - what was done, or where it stopped - never 'done' by default.
    """
    def said(s: dict) -> str:
        return str(s.get("summary") or s.get("error_message") or "").strip().split("\n")[0][:120]

    if not steps:
        return "這次我沒有做任何動作，也沒有結果。要我做什麼，可以再說一次嗎？"
    done = [s for s in steps if s.get("success")]
    if not done:
        last = said(steps[-1])
        return "這次沒有做成。" + (f"卡在：{last}" if last else "") + "要換個方式，或給我更多資訊嗎？"
    lines = "；".join(x for x in (said(s) for s in done[-3:]) if x)
    return (f"我做了這些：{lines}。" if lines else "我做了一些步驟，") + \
        "但沒有整理出結論；如果還沒做到你要的，跟我說要怎麼繼續。"


def _wants_a_handout(message: str) -> bool:
    """Is this asking for something that will be PRINTED or handed to someone?

    「幫我做一份給長輩看的防詐講義，字要大、一頁就好」 produced chat text and the
    advice 「您可以直接複製列印出來」 - which is 小言 asking the owner to do the last
    step by hand, with create_document and create_pdf both sitting there exposed.
    """
    text = message or ""
    if not any(word in text for word in _MAKE_WORDS):
        return False
    return any(word in text for word in _HANDOUT_WORDS + _PRINT_WORDS)


def _handout_note(message: str, schemas: list[dict]) -> str:
    """Tell the model to produce the FILE when the thing asked for is a handout."""
    names = {str(spec.get("name") or "") for spec in schemas}
    available = [n for n in ("create_document", "create_pdf", "create_presentation")
                 if n in names]
    if not available or not _wants_a_handout(message):
        return ""
    nl = chr(10)
    return (nl + nl + "這一回合要的是一份要列印或發給別人的東西。"
            "寫完內容後直接用工具做成檔案（" + "、".join(available) + "），"
            "把檔案給他；不要只給一大段文字又叫他自己複製去列印。"
            "內容一樣要在回覆裡講給他聽，檔案是多的、不是取代。")


def _workspace_note(schemas: list[dict]) -> str:
    """Tell the model what the user's folders are CALLED, not only where they are.

    Workspaces carry a display_name the user chose - 「測試區」, 「工作檔案」 - and it was
    stored in the database and then dropped everywhere downstream: capabilities reports
    only path + permission_level, and the loop passed bare paths as allowed_roots. So
    「在測試區建一個 memo.txt」 reached a model that had never been told which folder that
    is. It could not resolve the name to a path, and answered 「我沒有權限在電腦的資料夾裡
    建立或寫入檔案」 - which is false: file_write works, and that workspace permits
    writing.

    Injected only when file tools are actually on the table this turn, and read from the
    same database the safety gate reads, so the names and the write boundary cannot drift.
    """
    if not any(str(spec.get("name") or "").startswith("file_") for spec in schemas):
        return ""
    try:
        from app.db import database

        rows = database.list_workspaces()
    except Exception:  # noqa: BLE001 - a context hint must never break the loop
        return ""
    lines = []
    for w in rows or []:
        name = str(w.get("display_name") or "").strip()
        path = str(w.get("path") or "").strip()
        if not path:
            continue
        writable = str(w.get("permission_level") or "") in ("organize", "output")
        label = ("「" + name + "」") if name else "(未命名)"
        lines.append("- " + label + " = " + path
                     + ("（可讀寫）" if writable else "（唯讀）"))
    if not lines:
        return ""
    nl = chr(10)
    head = (nl + nl + "使用者授權的資料夾（他會用名字稱呼它們，你要自己換成完整路徑）：" + nl)
    tail = (nl + "寫檔時用完整路徑，不要把名字當成路徑。"
            "這些資料夾以外不能寫；標示唯讀的只能讀不能寫。"
            "真的不能寫時說明是哪一個限制，不要籠統地說你沒有權限。")
    return head + nl.join(lines) + tail


# Emit a 「還在想…」 heartbeat this often while a single LLM call is still running, so a
# slow model call never freezes the UI silently on 「規劃中」 (§ no silent freeze).
THINKING_HEARTBEAT_S = 12.0
# How long a round may send nothing at all before the model is asked one word (see
# _generate_with_heartbeat). A healthy model's first byte comes in 1-8 s.
SILENT_DOUBT_S = 10.0


def _early_speech_check(steps: list, task_profile, memory_before):
    """Whether a first sentence may be said before the round that wrote it is over.

    Only after tools have run (the caller passes None before that), and never a
    sentence the end-of-turn gates exist to catch: a file said to be made with no
    file-making tool behind it, a memory said to be changed when it was not, a promise
    of work, or anything in a publish task (its completion gate decides what is true).
    A sentence such as 「天氣查到了，我再看一下行程。」 before another tool call is
    fine to say - it is what is happening.
    """
    from app.agent import completion_claim as _claims
    from app.agent import user_memory as _user_memory

    profile = task_profile or {}
    # A scheduled post is a publish task too (「已排好」 must not be said before its gate).
    if profile.get("publish_authorized") or _is_publish_task(profile):
        return None

    def check(sentence: str) -> bool:
        if _claims.promises_future_work(sentence):
            return False
        if _claims.claims_a_local_file(sentence, steps) and not any(_claims.step_made_a_file(s) for s in steps):
            return False
        if _claims.claims_playing(sentence):
            return False                     # the media check at the end decides that
        if _claims.claims_published(sentence):
            # 「幫我發布」 alone was not read as a publish task, and the model's
            # 「文章已經成功在 Threads 發布上線了！」 was said before the press (2026-11-05).
            return False
        if (_user_memory.claims_memory_change(sentence) and not profile.get("memory_captured")
                and _user_memory.fingerprint() == memory_before):
            return False
        return True

    return check


# Words that say something was done, or that it cannot be: before any tool has run they
# are not said aloud ahead of the round that wrote them (a tool call may follow in the
# same round and fail; a refusal may be sent back by the gates and the work then done).
# Wide on purpose (a second review let 29 of 30 done-claims through the first list:
# 「已設定明天早上八點的提醒。」「音量調小了。」「訊息傳過去囉。」): a sentence held back is
# only said a moment later, with the rest; one said too early cannot be taken back.
_SAYS_IT_IS_DONE_RE = re.compile(
    # something was done
    r"已|好了|完成|搞定|成功|囉|了(?=[。！!，,；;、\s]|$)"
    # ...or cannot be
    r"|沒辦法|無法|不能|不行|做不到|幫不上|不支援|沒有這個功能|沒有權限|不會(?!的)|抱歉|對不起|不好意思"
    # ...or will be (a promise)
    r"|我來|讓我|我先|我去|我會|我幫|我馬上|馬上|稍等|等我|等一下|這就|立刻|正在"
    # ...or a fact about the owner's own things or the moment, which only a tool knows
    r"|你的|您的|你有|您有|你今天|你明天|現在|目前|今天|明天|昨天|剛剛|剛才|\d|[一二兩三四五六七八九十百千]+(?:個|點|度|元|塊|筆|封|件|位|則|項|次|分|小時|公里)")


def _first_round_speech_check(task_profile, memory_before):
    """Whether the FIRST round's first sentence may be said before the round is over.

    The installed records (2026-11-12): a spoken answer that used no tool began to be
    said 4.3 s after the request at the median, though its first word arrived at 2.6 s -
    with tools on hand the whole round was waited for, because the words might be followed
    by a tool call. So it is said early only where nothing can follow that would make it
    untrue: a turn that needs no live facts (freshness tier C), asks for nothing to be
    made, is no post - and a sentence that neither says something was done or cannot be,
    nor promises work. 「好的。」 before a tool call is fine: it is what is happening.
    Returns None when the turn is not one of those."""
    from app.agent import freshness as _freshness

    profile = task_profile or {}
    if profile.get("publish_authorized") or _is_publish_task(profile) or _asks_to_make(profile):
        return None
    if str((profile.get("freshness") or {}).get("tier") or "") != _freshness.TIER_C:
        return None
    after_tools = _early_speech_check([], profile, memory_before)
    if after_tools is None:
        return None

    def check(sentence: str) -> bool:
        said = (sentence or "").strip()
        if said.endswith(("？", "?")):
            # Asking the owner whether to do what they just asked is sent back by a gate,
            # and the work is then done: the question would have been said for nothing.
            return False
        return not _SAYS_IT_IS_DONE_RE.search(said) and after_tools(said)

    return check


def _preview_data(sentence: str) -> dict:
    """A first sentence for the voice: as written (the web reads it against the full
    text) and as it will be heard (the orb speaks this and gets back what is left)."""
    from app.agent import voice_response_planner as _vrp

    try:
        spoken = _vrp.spoken_sentence(sentence)
    except Exception:  # noqa: BLE001 - the written form is still sayable
        spoken = sentence
    return {"text": sentence, "spoken": spoken or sentence}


def _is_timeout_error(exc: BaseException) -> bool:
    """True for a read/response timeout (the call reached the server but the model took
    too long). These are NOT worth retrying — re-running just re-waits the full timeout."""
    if isinstance(exc, TimeoutError):
        return True
    return "timeout" in type(exc).__name__.lower()


def _nothing_came_back(exc: BaseException) -> bool:
    """The model held the request and sent nothing: our own stall check, or the
    connection's read timeout firing first. On a free key gemini-3.8-flash held a round
    60 s and httpx said ReadTimeout - which was not 「stalled」, so the round was not moved
    to another model and the turn ended half done (benchmark, 2026-11-07)."""
    if not _is_timeout_error(exc):
        return False
    text = str(exc).lower()
    return ("stalled" in text or type(exc).__name__ == "ReadTimeout"
            or "read operation timed out" in text)


_FILM_WRITING_TOOLS = frozenset({"video_edit", "video_produce", "video_shorts"})


def _writes_a_film(schemas) -> bool:
    return any(str((s or {}).get("name") or "") in _FILM_WRITING_TOOLS for s in schemas or [])


def _never_connected(exc: BaseException) -> bool:
    """The connection to the provider never opened (connect timeout, refused, DNS, proxy):
    a network matter, not a model that took too long."""
    name = type(exc).__name__.lower()
    return any(w in name for w in ("connecttimeout", "connecterror", "proxyerror", "connectionrefused",
                                   "gaierror", "nameresolution"))


def _generate_with_heartbeat(provider: BaseAgentProvider, messages: list[dict],
                             schemas: list[dict], emitter: Emitter,
                             metrics: TaskMetrics | None = None, *,
                             cancel_token: CancelToken | None = None,
                             timeout_s: float = 30.0,
                             hard_deadline_at: float | None = None,
                             forbid_tool_calls: bool = False,
                             may_say_early=None):
    """Call provider.generate() with live streaming + a stall heartbeat.

    As the model streams text, each fragment is emitted as a STREAMING event carrying the
    cumulative reply (so the UI shows it 逐字冒出 and TTS can start on the first sentence).
    A THINKING 「還在想…」 heartbeat fires only when NO text has flowed for
    THINKING_HEARTBEAT_S (i.e. the model is still thinking / the call stalled) — never while
    tokens are arriving. Both run off a daemon thread that stops when generate() returns."""
    import queue
    import threading
    import time

    stop = threading.Event()
    abandon = threading.Event()
    rival_abandon = threading.Event()
    state = {"last_activity": time.monotonic(), "text": "", "preview": ""}
    lock = threading.Lock()
    # A round raced on a second model (see provider.hedge): whichever sends anything first
    # is the round; the other's words are never shown and its answer is dropped.
    race: dict = {"winner": None, "rival": None, "running": {"main"}}

    def _claims_the_round(tag: str) -> bool:
        with lock:
            if race["winner"] is None:
                race["winner"] = tag
            return race["winner"] == tag

    def _on_delta(piece: str, tag: str = "main") -> None:
        if (rival_abandon if tag == "rival" else abandon).is_set() or not _claims_the_round(tag):
            return
        if piece and metrics is not None:
            metrics.mark("provider_first_token_ms")
            metrics.mark("response_first_text_ms")
        with lock:
            state["text"] += piece
            state["last_activity"] = time.monotonic()
            cumulative = state["text"]
        from app.agent import completion_claim as _claim_check

        from app.agent import addressed as _addressed

        if _addressed.begins_aside_mark(cumulative):
            return                       # the 「said to someone else」 mark: never shown or said
        emitter.emit(progress_bus.STREAMING, message="我正在回覆…",
                     data={"text": _claim_check.shown_before_unchecked_claims(cumulative)})
        # Text-only turns have no unverified tool action behind the words.  Start
        # TTS as soon as the first complete short sentence exists instead of
        # waiting for the full provider response.  Tool-enabled turns keep the
        # existing verified terminal preview to avoid speaking an unexecuted plan.
        # Once tools have run, the round that writes the answer is mostly the last one:
        # its first sentence is said as soon as it exists (may_say_early), unless saying
        # it now could be untrue - a file or memory claim the gates have not checked.
        if not schemas or may_say_early is not None:
            # One definition of 「where does a sentence end」, shared with the terminal
            # path below. The rule here used to demand whitespace after the mark, which
            # Chinese never provides, so this fired only once the whole reply had landed.
            from app.agent import read_aloud as _read_aloud

            sentence = _read_aloud.first_sentence(cumulative)
            if sentence and schemas and not may_say_early(sentence):
                sentence = ""
            if sentence:
                with lock:
                    if not state["preview"]:
                        state["preview"] = sentence
                        emit_preview = True
                    else:
                        emit_preview = False
                if emit_preview:
                    emitter.emit(progress_bus.SPEAKING_PREVIEW, message="開始朗讀回覆…",
                                 data=_preview_data(sentence))

    def _on_activity(tag: str = "main", waiting: bool = False) -> None:
        """Any streamed progress, text or not. Tool arguments stream with no text at
        all, so without this a provider busy writing a long document body looks idle.
        `waiting`: the provider waits on purpose or walks to another model - the round is
        alive, but nothing was heard FROM a model (base.ping_waiting)."""
        if (rival_abandon if tag == "rival" else abandon).is_set():
            return
        if waiting:
            with lock:
                state["last_activity"] = time.monotonic()
            return
        if not _claims_the_round(tag):
            return
        with lock:
            state["last_activity"] = time.monotonic()
            state["heard"] = True

    # Silence is two things: a model writing a long tool call (nothing streams until it is
    # whole) and a model that is not there. After a while of nothing at all the same model
    # is asked one word beside the request: an answer means it is alive and the wait goes
    # on; no answer ends the wait now, and the round goes to a model that does answer
    # (a new install's first sentence waited 60 s + 60 s on two silent models, 2026-11-15).
    doubt = {"asked": False, "alive": None}

    def _ask_one_word() -> None:
        try:
            doubt["alive"] = provider.stalled_model_is_alive()
        except Exception:  # noqa: BLE001 - no verdict: the wait goes on as before
            doubt["alive"] = None

    def _beat() -> None:
        while not stop.wait(THINKING_HEARTBEAT_S):
            with lock:
                idle = time.monotonic() - state["last_activity"]
                streaming = bool(state["text"])
            if idle >= THINKING_HEARTBEAT_S and not streaming:
                emitter.emit(progress_bus.THINKING,
                             message="我還在想，這次比較久一點，再等我一下。")

    heartbeat_thread = threading.Thread(
        target=_beat, name="xiaoyan-llm-heartbeat", daemon=True)
    heartbeat_thread.start()
    results: "queue.Queue[tuple[str, str, object]]" = queue.Queue()
    # The timeout is on being STUCK, not on taking a while. It used to be absolute, so
    # a model steadily writing a long answer was killed mid-sentence at the deadline and
    # the user — who had asked an ordinary question — was told 「我這次想太久…你可以把問題
    # 講短一點」. The same question answered in 730 characters when it was left alone.
    # Tokens arriving is proof the provider is alive; silence is what a timeout is for.
    # An absolute ceiling still applies so a slow trickle cannot hang the turn forever.
    stall_s = max(0.1, float(timeout_s))
    # The ceiling is for the whole user turn. Recomputing it per round made it
    # rounds × 180s, which is not a limit on anything a user experiences.
    hard_deadline = (hard_deadline_at if hard_deadline_at is not None
                     else time.monotonic() + max(stall_s, PROVIDER_HARD_LIMIT_S))

    def _call_provider() -> None:
        # Per-request state is bound to THIS worker thread, not stored on the provider:
        # the event used to live on the instance, so it stayed set after the call and
        # every later direct generate() (the wrap-ups) was cancelled before it began,
        # and an abandoned thread read the NEXT call's fresh event and kept running.
        from app.agent.providers import base as _base

        _base.bind_request(cancel_event=abandon, timeout_s=float(timeout_s),
                           deadline_at=hard_deadline, forbid_tool_calls=forbid_tool_calls)
        try:
            results.put(("main", "ok", provider.generate(messages, schemas, on_delta=_on_delta,
                                                         on_activity=_on_activity)))
        except BaseException as exc:  # propagate on the loop thread
            _note_model_gone(provider, exc)
            results.put(("main", "error", exc))
        finally:
            _base.clear_request()

    def _race_on_another_model() -> None:
        """The same round asked of another free model that answers now (provider.hedge)."""
        from app.agent.providers import base as _base

        try:
            rival = provider.hedge()
        except Exception:  # noqa: BLE001 - no rival: the wait goes on as before
            rival = None
        if rival is None or rival_abandon.is_set():
            return
        with lock:
            race["rival"] = rival
            race["running"].add("rival")
        logger.info("silent round raced on another model: %s and %s",
                    getattr(provider, "model", ""), getattr(rival, "model", ""))
        _base.bind_request(cancel_event=rival_abandon, timeout_s=float(timeout_s),
                           deadline_at=hard_deadline, forbid_tool_calls=forbid_tool_calls)
        try:
            results.put(("rival", "ok", rival._generate(
                messages, schemas, with_thinking=True,
                on_delta=lambda piece: _on_delta(piece, "rival"),
                on_activity=lambda waiting=False: _on_activity("rival", waiting))))
        except BaseException as exc:  # noqa: BLE001 - reported on the loop thread
            _note_model_gone(rival, exc)
            results.put(("rival", "error", exc))
        finally:
            _base.clear_request()

    worker = threading.Thread(
        target=_call_provider, name="xiaoyan-provider-call", daemon=True)
    worker.start()
    try:
        while True:
            if cancel_token is not None and cancel_token.is_cancelled():
                abandon.set()
                raise CancelledError(cancel_token.task_id)
            with lock:
                idle = time.monotonic() - state["last_activity"]
                heard = bool(state.get("heard") or state["text"])
            if (not heard and not doubt["asked"] and idle >= SILENT_DOUBT_S
                    and stall_s > SILENT_DOUBT_S + 6 and hasattr(provider, "stalled_model_is_alive")):
                doubt["asked"] = True
                threading.Thread(target=_ask_one_word, name="xiaoyan-model-alive", daemon=True).start()
                if hasattr(provider, "hedge"):
                    threading.Thread(target=_race_on_another_model, name="xiaoyan-provider-race",
                                     daemon=True).start()
            if doubt["alive"] is False and not heard and not abandon.is_set():
                abandon.set()
                try:
                    from app.agent import model_availability as _availability

                    _availability.mark_silent(getattr(provider, "name", "gemini") or "gemini",
                                              getattr(provider, "model", ""))
                except Exception:  # noqa: BLE001
                    pass
                with lock:
                    race["running"].discard("main")
                    rival_on = "rival" in race["running"]
                if not rival_on:
                    raise TimeoutError(f"provider stalled ({idle:.1f}s with nothing back, and the model "
                                       "does not answer a one-word question either)")
            remaining = min(stall_s - idle, hard_deadline - time.monotonic())
            if remaining <= 0:
                abandon.set()
                stuck = idle >= stall_s
                gone = TimeoutError(
                    f"provider {'stalled' if stuck else 'exceeded hard limit'} "
                    f"({stall_s:.1f}s idle / {PROVIDER_HARD_LIMIT_S:.0f}s total)")
                gone.said_early = bool(state["preview"])      # type: ignore[attr-defined]
                raise gone
            try:
                tag, kind, value = results.get(timeout=min(0.05, remaining))
            except queue.Empty:
                continue
            with lock:
                if tag not in race["running"]:
                    continue                    # a model this round already let go of
                race["running"].discard(tag)
                others_running = bool(race["running"])
                if race["winner"] not in (None, tag):
                    continue                    # the other model has the round
                if kind == "error" and race["winner"] is None and others_running:
                    continue                    # one failed; the other may still answer
                if kind != "error" and race["winner"] is None:
                    race["winner"] = tag
            if kind != "error":
                if tag == "rival":
                    _rival_took_the_round(provider, race["rival"])
                    abandon.set()
                else:
                    rival_abandon.set()
            if kind == "error":
                if state["preview"]:
                    try:
                        value.said_early = True                 # type: ignore[attr-defined]
                    except Exception:  # noqa: BLE001 - an exception that takes no attributes
                        pass
                raise value  # type: ignore[misc]
            response = value
            if state["preview"] and isinstance(response, ProviderResponse):
                response._speaking_preview_emitted = state["preview"]
            return response
    finally:
        abandon.set()
        rival_abandon.set()
        stop.set()


def _rival_took_the_round(provider, rival) -> None:
    """The second model answered first: later rounds start on it, and the one that sat
    silent is set aside for a while (as a stall would)."""
    silent = getattr(provider, "model", "")
    try:
        from app.agent import model_availability

        model_availability.mark_busy(getattr(provider, "name", "gemini") or "gemini", silent)
        getattr(provider, "_walked", set()).add(silent)
    except Exception:  # noqa: BLE001 - bookkeeping only
        pass
    provider.model = getattr(rival, "model", silent)
    logger.info("silent round answered by the other model first: %s -> %s", silent, provider.model)


def _note_model_gone(provider, exc: BaseException) -> None:
    """A provider answering 「that model does not exist」 must not keep happening.

    Model ids are pinned strings, so a provider retiring one fails every turn
    identically until somebody notices. Recording it here -- the one place the
    provider is called -- means the next turn selects a different model on its own.
    Only retirement counts: a rate limit is a working model having a busy hour, and
    blacklisting it would turn that into a permanent downgrade.
    """
    try:
        from app.agent import model_availability

        model_availability.note_call_failure(
            getattr(provider, "name", "") or "", getattr(provider, "model", "") or "", exc)
    except Exception:  # noqa: BLE001 - bookkeeping must never mask the real error
        pass


# Tools whose verified summary IS the answer to a short question: a second model round
# only reworded it - 50 of 224 turns were one call plus that round, ~2 s and ~10k tokens
# each, and one request more out of a free key's day (review, 2026-10-21).
_ANSWERS_ITSELF = frozenset({"exchange_rate", "stock_quote", "air_quality", "invoice_lottery",
                             "system_set_audio", "reminder_create", "reminder_move", "memory_update",
                             "memory_versions",
                             "watch_page", "watch_list", "watch_remove",
                             # Its own summary is the plain answer, and never says 「safe」
                             # (scam_check.summarise); a second round only reworded it
                             # and risked the wording the check exists to avoid.
                             "check_scam_signals"})


def _trace(steps: list[dict], phase: str, tool: str, result) -> None:
    steps.append({
        "phase": phase,
        "tool": tool,
        "success": bool(result.success),
        "summary": result.summary or (result.error_message if not result.success else ""),
        "error_type": result.error_type,
        # Why safety refused it (a password refused reads blocked_by_safety otherwise).
        "reason": str((getattr(result, "data", None) or {}).get("reason") or ""),
        "executed": result.executed,
        "verified": result.verified,
        "verification_evidence": list(result.verification_evidence or []),
        "answer_ready": bool((getattr(result, "data", None) or {}).get("answer_ready")
                             or (tool in _ANSWERS_ITSELF and result.success and result.verified)),
        "answer_text": str((getattr(result, "data", None) or {}).get("answer_text") or ""),
        # Whether a file was left behind (a screenshot, a download): the file checks
        # read this as well as the tool's name (completion_claim.step_made_a_file).
        "saved_file": bool(result.success and (getattr(result, "data", None) or {}).get("local_path")),
        # Let go on behind the conversation (background_jobs): started, nothing made yet.
        "background": bool((getattr(result, "data", None) or {}).get("background_job")),
        # What a tool decided on the owner's behalf without being asked this time (a
        # learned habit applied): it has to reach the reply, see `_with_owner_notes`.
        "owner_note": str(((getattr(result, "data", None) or {}).get("owner_note") or "")
                          if result.success else ""),
        # A transcript's numbered sentences (video_transcript), see `_with_sentence_numbers`.
        "sentences": list(((getattr(result, "data", None) or {}).get("sentences") or [])
                          if result.success else []),
    })


def _with_quota_heads_up(friendly: str, provider) -> str:
    """A free key with only its last models left today says so once (quota_notice)."""
    if getattr(provider, "name", "") != "gemini":
        return friendly
    try:
        from app.agent import quota_notice

        note = quota_notice.heads_up()
    except Exception:  # noqa: BLE001 - a notice never breaks a reply
        return friendly
    return friendly.rstrip() + "\n\n" + note if note else friendly


def _with_owner_notes(friendly: str, steps: list[dict]) -> str:
    """The reply, with every owner note it left out added at the end. A remembered
    「no words」 habit made two films without a single word on screen and both replies
    only said the film was done - the owner could not have known why, nor how to
    change it back. The note is the tool's own sentence; the model's summary of the
    tool result is not trusted to carry it."""
    notes = []
    for s in steps:
        for note in str(s.get("owner_note") or "").split("\n"):
            note = note.strip()
            # Said already in the model's own words: every name the note quotes is there.
            named = re.findall(r"「([^」]+)」", note)
            if not note or note in notes or note in friendly or (named and all(n in friendly for n in named)):
                continue
            notes.append(note)
    if not notes:
        return friendly
    return friendly.rstrip() + "\n\n" + "\n".join(notes)


_PLAIN_RE = re.compile(r"[\s，。！？、；：,.!?;:…「」『』\"'~～（）()*\-—#`\[\]0-9:]+")
_NUMBERED_LINE_RE = re.compile(r"^\s*(?:[*\-•·]\s*)?(?:\*\*)?(?:第\s*\d+\s*句|\d+\s*[.、．)）])")


def _with_sentence_numbers(friendly: str, steps: list[dict]) -> str:
    """A transcript shown to the owner keeps the numbers the transcript tool gave
    (「刪掉第 3 句」 depends on them). The model was told to keep them and still
    listed 「[00:01] 像剛剛那一對」 as bullets with times only (live, 2026-10-20): each
    line that carries a transcript sentence and no number gets that sentence's number.
    Only a listing (three lines or more) is touched, never a reply quoting one line."""
    sentences: list[tuple[int, str]] = []
    for s in steps:
        for n, text in s.get("sentences") or []:
            plain = _PLAIN_RE.sub("", str(text))
            if len(plain) >= 2:
                sentences.append((int(n), plain))
    if len(sentences) < 3:
        return friendly
    lines = friendly.split("\n")
    found: list[tuple[int, int]] = []           # (line index, sentence number)
    nxt = 0
    for i, line in enumerate(lines):
        plain = _PLAIN_RE.sub("", line)
        if not plain:
            continue
        # The next sentences in order, the longest one the line carries.
        best = None
        for k in range(nxt, min(len(sentences), nxt + 6)):
            n, text = sentences[k]
            if text in plain and (best is None or len(text) > len(sentences[best][1])):
                best = k
        if best is not None:
            found.append((i, sentences[best][0]))
            nxt = best + 1
    if len(found) < 3:
        return friendly
    for i, n in found:
        # Already numbered, at the start or after its time (「[00:01] 1. 像剛剛…」).
        if _NUMBERED_LINE_RE.match(lines[i]) or re.search(rf"(?<![\d:.]){n}\s*[.、．)）]|第\s*{n}\s*句", lines[i]):
            continue
        lines[i] = f"{n}. " + re.sub(r"^\s*[*\-•·]\s+", "", lines[i])
    return "\n".join(lines)


# A short question with nothing after it: 「我後天有什麼行程？」. Not a request that goes on
# (然後／再／順便／如果…就), nor one asking for something to be made.
_GOES_ON_RE = re.compile(r"然後|接著|再幫|再把|順便|並且|如果|要是|的話|另外|還有|幫我(?:做|寫|排|加|改|整理|存)|"
                         r"做成|寫成|存成|提醒我")


# Kinds of action a sentence can ask for. Two different kinds in one short sentence are two
# requests, with or without 「然後」: 「幫我把電腦音量調到15%，播放搖滾樂」 had the volume set and
# the turn ended on the volume tool's own words - the music never played (installed log,
# 2026-12-04 18:08). A wrong 「two」 costs one more model round; a wrong 「one」 drops a task.
_ACTION_KINDS = (
    ("play", r"播放|播|放(?:一首|首|音樂|歌|點|個)|來(?:一首|首|點)"),
    ("open", r"打開|開啟|開一下"),
    ("close", r"關掉|關閉|關上|關起來"),
    ("find", r"搜尋|搜|查|找"),
    ("remind", r"提醒(?:我|你|他|她)"),
    ("send", r"寄|傳給|傳送|發給|回覆"),
    ("set", r"調到|調成|調小|調大|調高|調低|調整|設定|設成|改成"),
    ("delete", r"刪除|刪掉"),
    ("make", r"寫一|做一|畫一|做成|寫成"),
    ("remember", r"記住|記下"),
    ("pause", r"暫停|停止"),
)


def _asks_for_several_things(text: str) -> bool:
    kinds = {kind for kind, pattern in _ACTION_KINDS if re.search(pattern, text or "")}
    if len(kinds) > 1:
        # Opening a place to do one thing there (「打開YouTube播放音樂」, 「打開蝦皮找…」) is
        # one request (claim_gate.one_place_one_action).
        kinds.discard("open")
    return len(kinds) >= 2


def _is_simple_lookup(user_message: str) -> bool:
    """A short question. What is pasted after a colon or a line break is the material,
    not the question: 「這個簡訊是不是詐騙：<the SMS>」 is a short ask about a long text
    (it took a second model round to reword the check's own answer, 2026-10-22).
    Two kinds of action in it (_ACTION_KINDS) are not one short question."""
    text = (user_message or "").strip()
    ask = re.split(r"[：:\n]", text, maxsplit=1)[0].strip() if len(text) > 30 else text
    return 0 < len(ask) <= 30 and not _GOES_ON_RE.search(ask) and not _asks_for_several_things(ask)


def _outcome(result, call: ToolCall) -> dict:
    """The provider-neutral outcome for one call, carrying the real tool name (Gemini's
    functionResponse needs it; the others ignore it)."""
    outcome = result.to_outcome(call.id)
    outcome["name"] = call.name
    return outcome


def _skipped_result(reason: str):
    from app.tools.results import ToolResult

    return ToolResult(success=False, summary=f"未執行：{reason}", executed=False,
                      verified=False, error_type="skipped", data={"reason": reason})


def _answer_every_call(provider: BaseAgentProvider, messages: list[dict],
                       calls: list[ToolCall], answered: dict[int, dict],
                       skip_reason: str) -> None:
    """Close the model's tool turn: EVERY call it emitted gets exactly one result.

    A call left without a result makes the next request invalid on every API
    (Claude: tool_use with no tool_result; OpenAI: tool_calls not answered; Gemini:
    functionCall without functionResponse). Calls that ran or were refused carry
    their own outcome in `answered` (by position); the rest are answered as not
    executed, with the reason. Results go in the order the calls were made, and
    nothing else may be appended before this.
    """
    outcomes = []
    for index, call in enumerate(calls):
        outcome = answered.get(index)
        if outcome is None:
            outcome = _outcome(_skipped_result(skip_reason), call)
        outcomes.append(outcome)
    if outcomes:
        provider.append_tool_results(messages, outcomes)


# The system prompt travels with a pending confirmation. Claude and Gemini keep it
# outside the message list, so a provider rebuilt for the resume started with a
# generic prompt (Claude) or none at all (Gemini).
_SYSTEM_MARKER_ROLE = "__xiaoyan_system__"


def _messages_for_pending(provider: BaseAgentProvider, messages: list[dict]) -> list[dict]:
    system = provider.system_prompt(messages) if hasattr(provider, "system_prompt") else ""
    return [{"role": _SYSTEM_MARKER_ROLE, "content": system or ""}] + list(messages)


def _restore_pending_messages(provider: BaseAgentProvider, stored: list[dict]) -> list[dict]:
    """Strip the stored system prompt off a pending conversation and give it back to
    the provider. A pending saved before the marker existed re-derives the prompt."""
    messages = list(stored or [])
    system = None
    if messages and isinstance(messages[0], dict) and messages[0].get("role") == _SYSTEM_MARKER_ROLE:
        system = str(messages.pop(0).get("content") or "")
    if hasattr(provider, "set_system_prompt"):
        if not system and hasattr(provider, "system_prompt") and not provider.system_prompt(messages):
            system = (_identity_line() + SYSTEM_PROMPT + _outbound_capability_note()
                      + _voice_capability_note() + _now_line())
        if system:
            provider.set_system_prompt(system)
    return messages


def _envelope(status: str, friendly: str, steps: list[dict], provider: BaseAgentProvider,
              t0: float, confirmation_payload: dict | None = None,
              context_update: dict | None = None,
              metrics: TaskMetrics | None = None) -> dict:
    if metrics is not None:
        metrics.mark("task_completed_ms")
        metrics.total_elapsed_ms = int((time.monotonic() - t0) * 1000)
    env = {
        "status": status,
        "friendly_message": friendly,
        "steps": steps,
        "confirmation": confirmation_payload,
        "context_update": context_update or {},
        "meta": {
            "provider": getattr(provider, "name", ""),
            "model": getattr(provider, "model", ""),
            "step_count": len(steps),
            "elapsed_ms": int((time.monotonic() - t0) * 1000),
        },
    }
    if metrics is not None:
        env["metrics"] = metrics.to_dict()
    return env


def _cached_schemas(metrics: TaskMetrics | None = None) -> list[dict]:
    """Exposed tool schemas, cached briefly (§18). The contract audit + manifest
    read is recomputed every loop run otherwise; a short TTL is safe because tool
    exposure only changes on version/health changes."""
    hit, val = cache.SCHEMAS.get("exposed_schemas")
    if hit:
        if metrics is not None:
            metrics.cache_hits += 1
        return val
    schemas = registry.available_schemas()
    cache.SCHEMAS.set("exposed_schemas", schemas)
    return schemas


# Files whose contents a turn read. The next turn is told their paths: asked to put a
# picture's details into a Word document a turn after reading it, the model searched the
# disk for the same pictures for two minutes (installed log, 2026-11-20 18:32 and 18:41).
_READS_A_FILE = frozenset({"read_image", "file_read_document", "file_read", "office_live_read",
                           "spreadsheet_analyze"})


def _track_context(ctx: dict, result, name: str = "") -> None:
    data = getattr(result, "data", None) or {}
    if name in _READS_A_FILE and getattr(result, "success", False):
        where = str(data.get("path") or data.get("document") or "").strip()
        if where:
            read = [p for p in ctx.get("_read_files") or [] if p != where]
            ctx["_read_files"] = (read + [where])[-6:]
    url = data.get("current_url") or data.get("url")
    if url:
        ctx["active_browser_url"] = url
    rev = data.get("revision")
    if isinstance(rev, int):
        ctx["snapshot_revision"] = rev
    # Capture ranked candidates so a follow-up like 「第二個 / 剛剛那個」 can be
    # resolved against them next turn (handled by understanding.resolve_implicit_context).
    ranked = data.get("ranked") or data.get("candidates")
    if isinstance(ranked, list) and ranked:
        ctx["last_candidates"] = ranked[:10]


def _remember_strategy(task_profile: dict | None, channel: str, outcome: str) -> None:
    """Record how an approach went, for the next plan. Never raises.

    Restored: 5b1c556 rewrote the function above this one and took this one with
    it, leaving the call in place. From then on every operation that timed out
    raised NameError inside the loop, so the honest 「that approach timed out, try
    another」 path became a crashed turn, and nothing was remembered either.
    """
    try:
        from app.agent import experience_memory

        task = str((task_profile or {}).get("intent") or "?")
        experience_memory.note_strategy("-", task, str(channel or "?"), outcome)
    except Exception:  # noqa: BLE001 - learning must not disturb the operation
        pass


def _track_media_metrics(metrics, ctx: dict, name: str, result, t0: float) -> None:
    """Fill the §三 media-task latency/efficiency counters: first action time, media
    playing time, tabs created, and back-to-back duplicate observations of an
    unchanged view (a snapshot right after another snapshot, no action between)."""
    if metrics is None:
        return
    now_ms = int((time.monotonic() - t0) * 1000)
    if metrics.time_to_first_action_ms is None:
        metrics.time_to_first_action_ms = now_ms
    data = getattr(result, "data", None) or {}
    if data.get("opened_in") == "new_tab":
        metrics.tabs_created += 1
    is_obs = ("snapshot" in name) or ("observe" in name)
    if is_obs:
        if ctx.get("_last_tool_was_observation"):
            metrics.duplicate_observations += 1
        ctx["_last_tool_was_observation"] = True
    else:
        ctx["_last_tool_was_observation"] = False
    if "verify_media" in name and getattr(result, "verified", False):
        if metrics.time_to_media_playing_ms is None:
            metrics.time_to_media_playing_ms = now_ms


# Tools whose success means content reached an editor (generic, site-agnostic).
_FILL_TOOLS = ("browser_type", "browser_set_field", "browser_set_text",
               "desktop_type_text", "desktop_set_text")
# A turn may take this long in total no matter how steadily text is arriving.
# Generous on purpose: the stall timeout is what catches a provider that is stuck.
PROVIDER_HARD_LIMIT_S = 180.0
# Tools whose own running time (rendering, drawing, downloading a model's output) is the
# work asked for, not the brain's: it is given back to the turn when they succeed.
_LONG_MAKING_TOOLS = frozenset({"video_produce", "video_edit", "video_shorts", "video_translate",
                                "video_download", "make_song", "make_music", "screen_record"})
# A long job that keeps moving gets more time, a minute and a half at a time, up to this
# much more in all (a six-question Google Form reached four questions at 180 s, 2026-10-16).
TURN_TIME_EXTENSION_MAX_S = 180.0
MAX_PUBLISH_NUDGES = 2
MAX_COMMIT_NUDGES = 2
# How many times ONE gathering tool may run in a turn before the model is told it has
# enough. Nine, which is what actually happened, is not research — it is not knowing
# when to stop. Three rather than four because each extra call costs a whole model
# round: the same request measured 29.5s over six rounds with four searches, and 22.5s
# with three, producing the same document. The time is in the rounds (21.9s of that
# 29.5s was the provider), not in the searching (7.5s).
MAX_GATHERING_CALLS = 3
# Past this the call is refused outright, because a nudge is only advice.
MAX_GATHERING_CALLS_HARD = 5
MAX_GATHER_NUDGES = 1
# After the ceiling, each refused call still costs a whole model round. Turns that
# could not be done (「把我的 LINE 登出」) kept asking for more searches and were
# refused round after round until the 16-step limit: 45-65 seconds to say what the
# first refusal already showed. Twice refused ends the turn with an honest wrap-up.
GATHER_REFUSALS_BEFORE_STOP = 2
# Research tools. Browser tools are counted ONLY when the turn asked for something to
# be produced: driving a page legitimately needs many snapshots, so capping them during
# an operation would cut short the work itself — but when the goal is a document, an
# eleventh page read is research that has stopped knowing when to finish. Observed: a
# fetch failed, the browser read the page successfully, and the model then reached for
# run_python to fetch it again, hitting the confirmation gate with the content already
# in hand.
_GATHERING_TOOLS = ("web_search", "web_fetch")
_GATHERING_TOOLS_FOR_DELIVERABLE = _GATHERING_TOOLS + (
    "browser_navigate", "browser_snapshot", "browser_read_page")


def _wants_a_deliverable(user_message: str) -> bool:
    """Whether this turn asked for a file to be produced (shared definition)."""
    from app.agent import deliverable_gate

    return deliverable_gate.wants_a_deliverable(user_message or "")


# 「市場如何」 took 46s: nine web searches in a row, each a whole model round,
# re-checking figures it already had. The cap above was only for a turn that makes a
# file; an ordinary question had none. A question that asks for depth keeps it.
_ASKS_FOR_DEPTH_RE = re.compile(
    r"詳細|深入|完整|徹底|全面|研究|分析|比較|報告|整理|彙整|列出(?:所有|全部)|多找幾|多查幾|各家|來源")


def _asks_for_depth(user_message: str) -> bool:
    return bool(_ASKS_FOR_DEPTH_RE.search(user_message or ""))


def _overused_gathering_tool(steps: list[dict],
                             tools: tuple[str, ...] = _GATHERING_TOOLS_FOR_DELIVERABLE) -> str:
    """A gathering tool that has SUCCEEDED past its cap this turn, or "".

    Only successful calls count. Four searches that all failed is not 「you have enough
    material」 — it is a source problem, and the execution budget stops honestly for
    that. Counting failures here pre-empted that stop and told a model with no data
    to go and write the deliverable.
    """
    for name in tools:
        useful = sum(1 for step in steps
                     if step.get("tool") == name and step.get("success"))
        if useful >= MAX_GATHERING_CALLS:
            return name
    return ""

# Freshness gate (§即時資訊): a Tier-A volatile-fact query may NOT end without a real
# web_search. Nudge a bounded number of times, then let the model answer HONESTLY (the
# directive told it to say 「查不到即時資料」) — never an infinite retry, never a fabrication.
MAX_FRESHNESS_NUDGES = 2
# Memory gate: a reply may not say memory changed when it did not. 「已幫您更正為 10 月
# 6 日」 was said with 10 月 5 日 still stored, and the next question got the old date.
MAX_MEMORY_NUDGES = 1
MAX_FILE_NUDGES = 1
# Rounds added while the work keeps moving, and at most how many in all.
STEP_EXTENSION = 8
STEP_EXTENSION_MAX = 32
# Looking is not progress: a turn of snapshots and reads gets no extra rounds.
_LOOKING_TOOLS = frozenset({
    "browser_snapshot", "browser_read_page", "browser_find_candidates", "browser_observe_visual",
    "browser_get_url", "browser_list_tabs", "browser_wait", "browser_verify_media",
    "browser_inspect_dialogs", "browser_inspect_blockers", "browser_inspect_form",
    "browser_get_options", "request_tools", "desktop_snapshot", "desktop_get_active_window",
    "desktop_list_windows", "desktop_screenshot", "desktop_look", "web_search", "web_fetch"})


# Tools that only find or read. A turn that ran nothing else has not started the work.
_ONLY_LOOKS_RE = re.compile(r"(?:^|_)(?:find|list|info|read|search|get|snapshot|status|inspect|transcript)(?:_|$)")


def _asks_to_make(task_profile: dict | None) -> bool:
    """A film, a document or another made thing was asked for."""
    from app.agent import latency_policy

    return str((task_profile or {}).get("intent") or "") in latency_policy._LONG_WRITING_INTENTS


def _only_looked(steps: list[dict]) -> bool:
    """Nothing ran but finding and reading: 「沒問題，我來幫你剪成 2 分鐘的精華」 after one
    video_find ended a free-key turn as done with nothing cut (2026-10-29)."""
    for st in steps or []:
        tool = str((st or {}).get("tool") or "")
        if tool.startswith("web_"):
            return False                  # research ran: the research gates own the reply
        if tool and tool not in _LOOKING_TOOLS and not _ONLY_LOOKS_RE.search(tool):
            return False
    return True


def _keeps_making_progress(steps: list[dict]) -> bool:
    """The last six steps mostly worked and at least two of them DID something."""
    recent = [st for st in steps[-6:] if isinstance(st, dict)]
    if len(recent) < 4:
        return False
    worked = sum(1 for st in recent if st.get("success"))
    # A call skipped as already done ran nothing: counting it let a model repeat one
    # verified navigate every round and grow the turn to its 48-round ceiling.
    acted = sum(1 for st in recent if st.get("success") and st.get("executed", True)
                and st.get("tool") not in _LOOKING_TOOLS)
    return worked >= 4 and acted >= 2
MAX_HANDBACK_NUDGES = 2
MAX_ITEMS_NUDGES = 4
_TYPING_TOOLS = frozenset({"browser_type", "browser_set_field", "browser_steps",
                           "desktop_type_text", "desktop_set_text"})
# A nudge is read by the model as the user speaking unless it says otherwise: a savings
# question came back 「謝謝你的提醒！剛才我是直接提供存錢的觀念…」, the answer replaced
# by a reply to the nudge. Every nudge carries the same 「internal, do not answer it」 lead.
_NUDGE_LEAD = "內部執行規則（不要回覆、道謝或提到這段文字，直接給使用者最後的回答）："
_CLOSE_NUDGE = (
    _NUDGE_LEAD +
    "你剛剛說已經關掉了，但這一輪沒有任何關閉成功：視窗或分頁其實還開著。程式的視窗用 desktop_close_window "
    "（標題或程式名稱）關，瀏覽器分頁用 browser_close_tab 關；不在手上就先用 request_tools 拿。真的關不了，"
    "就照實說還開著、卡在哪裡，不要說已經關了。")
_SWITCH_NUDGE = (
    _NUDGE_LEAD +
    "你剛剛說麥克風／收音／語音已經關掉或打開了（或說你要去待機休息），但這一輪沒有呼叫 voice_switch，"
    "開關其實沒有動，小言還在照原樣聽、照原樣回。要切換就呼叫 voice_switch（listening_off / "
    "listening_on / replies_off / replies_on / standby；不在手上就先用 request_tools 拿），"
    "切換成功後再這樣說；不是要切換就不要說已經切換。")

_FILE_NUDGE = (
    _NUDGE_LEAD +
    "你剛剛說檔案（圖、海報、文件、表格、影片）已經做好、重新產生或改好了，但這一輪沒有任何產生或修改檔案的"
    "工具成功執行過，檔案其實沒有變。要改就真的呼叫工具（圖用 create_image，Word 用 document_edit，"
    "Excel 用 spreadsheet_edit，影片用 video_edit 的 revise_last；工具不在手上就先用 request_tools 拿）；"
    "做不到就照實跟使用者說還沒改。")
_HANDBACK_NUDGE = (
    _NUDGE_LEAD +
    "你剛剛要使用者自己去點、自己輸入，但這些操作你做得到：browser_snapshot 的 forms 裡每個 edit 欄位都有 ref "
    "和目前內容，用 browser_type 帶那一欄的 target_ref 輸入（同一頁好幾欄就用 browser_steps 一次填）；"
    "快照裡真的沒有的欄位才先點它，再不帶 target_ref 輸入到游標所在的欄位。一欄一欄做完，使用者列出的每一項都要做到；輸入有讀回就是成功了，"
    "不是被擋住；剛剛的步驟有在前進，就接著做剩下的。工具不在手上就先用 request_tools 拿。"
    "只有登入、付款、驗證碼或要使用者做決定的地方才交給他；真的卡住就照實說卡在哪一步。")
_REFUSED_NUDGE = (
    _NUDGE_LEAD +
    "你剛剛說這件事沒辦法由你做、要使用者自己動手，但這一輪你還沒試。使用者登入的 Chrome 你可以操作："
    "開網頁、讀頁面、填欄位、從清單選選項、按按鈕（工具不在手上先用 request_tools 拿 browser）；"
    "檔案和資料夾你可以搬、改名、移到資源回收筒（file_move_to_recycle_bin），能不能動由系統判斷、"
    "需要時它會自己問使用者，不要自己猜「受保護、權限不夠」。"
    "現在就做第一步，一步一步做完；要公開、送出、付款的那一步系統會自己問使用者，不用你先擋下來。"
    "只有登入、付款、驗證碼才交給他；真的試過做不到，才照實說卡在哪一步。")
_APPROVE_NUDGE = (
    _NUDGE_LEAD +
    "你剛剛在回覆裡用文字問使用者要不要送出／發布，但使用者已經要你做了，而且文字回覆裡的「確認」系統不會當成授權。"
    "直接把它做完：打開對話或發文框、把內容打進去，再按送出；按下送出的那一步，系統會自己問使用者一次，"
    "那個問題就是確認，不要在文字裡另外問。內容、對象真的不清楚才問那一點。")
MAX_APPROVE_NUDGES = 1
_CONFIRM_NUDGE = (
    _NUDGE_LEAD +
    "使用者已經要你做這件事了，你卻在文字裡問他確不確定。會造成後果的動作（刪除、清空、覆蓋、寄送、付款、發布），"
    "本機在動手前會自己問他一次，那一次就是確認；你再用文字問，他就要回答兩次。直接呼叫做這件事的工具。"
    "也不要說「無法復原」之類你沒查證的話。「先跟你確認一下…要我動手嗎？」是本機自己問的句子，不要自己寫出來。"
    "只有要做的對象或內容真的不清楚時，才只問那一點。")
# The account check offered the screen's account for the owner's one yes and the model wrote
# the question itself instead (owner, 2026-12-06: the first authorization is ONE explicit yes,
# to the local question that shows the account and what it covers).
_ACCOUNT_OFFER_NUDGE = (
    _NUDGE_LEAD +
    "帳號核對讀到了畫面上登入的帳號，結果帶 offer_confirmation。不要用文字問使用者是不是他的帳號，"
    "直接呼叫 social_accounts（action=confirm、platform={platform}、name=「{name}」）：系統會問他一次，"
    "寫出帳號和授權範圍，他同意才記下。")
# The owner asked for a message to be SENT, it was typed, and the turn ended 「已完成」 with
# the text sitting in LINE's box (live LINE test, 2026-11-09).
_SEND_NUDGE = (
    _NUDGE_LEAD +
    "使用者要你把訊息傳出去，但這一輪還沒有按送出：訊息只是打在輸入框裡，還沒有送到對方那裡。"
    "確認輸入框裡是要傳的內容後，按 Enter（desktop_press_key）送出；系統會在送出前問使用者一次，"
    "那就是確認。送出後再說已傳送；做不到就照實說卡在哪裡。")
MAX_SEND_NUDGES = 1
# The owner held it back or wants to look first: neither send gate pushes then
# (「寫一封信寄給客戶，先不要寄」 typed into Gmail must stay unsent).
_OWNER_HOLDS_RE = re.compile(r"先不要|不要(?:寄|傳|送|發)|先別|別(?:寄|傳|送|發)|草稿|先給我看|讓我(?:先)?看|我(?:先)?(?:看|確認)(?:過|一下)?(?:再|後)"
                             r"|確認(?:後|好)?再|我自己(?:傳|寄|送|按|發)|等我")
_ASKS_TO_SEND_RE = re.compile(r"傳(?:個|一則|一封)?訊息|傳給|傳line|傳LINE|發訊息|送出|傳送|傳出去|傳過去|回覆給|寄給|寄出")
_ITEMS_NUDGE = (
    _NUDGE_LEAD +
    "使用者列出的項目還有這些沒輸入：{left}。在同一頁接著一個一個做：需要新的一欄就按新增，再看一次 "
    "browser_snapshot，用 browser_type 帶那一欄（value 空的那一欄）的 target_ref 輸入，"
    "同一頁空著的好幾欄用 browser_steps 一次填。全部做完再回答；"
    "真的做不到，照實說卡在哪一項、試過什麼，"
    "不要把剩下的交給使用者。")
_MEMORY_NUDGE = (
    _NUDGE_LEAD +
    "你剛剛說已經記住／更正／忘記了，但小言的長期記憶其實沒有任何變化。"
    "要記住、更正或忘記，請呼叫 memory_update 真的寫進去；做不到就直接跟使用者說還沒記下來，"
    "不要說已經完成。")
# A reply that PROMISES the work on a turn where no tool ran. 「我現在就幫您處理……請稍等
# 我一下，處理好馬上把檔案交給您」 came back in 4.6 seconds with every tool available and
# none called, and the turn was marked 已完成. One nudge: the model usually does start
# once it is told it has not; if it still only promises, the reply says so plainly.
MAX_PROMISE_NUDGES = 1
_PROMISE_NUDGE = (_NUDGE_LEAD + "你剛才說要去做，但這一回合你還沒有使用任何工具，所以其實什麼都還沒開始。"
                  "工具都在：現在就實際做第一步。如果使用者只是在聊天、不需要動手，"
                  "就直接好好回答，不要承諾稍後會做。如果真的做不到，直接說卡在哪裡。")
_STOPPED_SHORT_NUDGE = (_NUDGE_LEAD + "使用者要你把東西做出來，這一回合你只查看了素材，還沒開始做。"
                        "現在就呼叫製作的工具做；如果做之前真的需要使用者決定一件事（例如要不要另外存專案），"
                        "就用一句問題問他，問完這一輪就停。")
_FRESHNESS_NUDGE = (
    "內部執行規則(不要回覆或複述這段文字,也不要說『我會記住/我知道了/好的』):這題是會變動的"
    "即時資訊。請直接用 web_search 查到『使用者問的時間範圍內的真實結果』(若問的是明天/週末就查那天,"
    "不是今天)再回答——自己挑可靠來源、把重點列出來並附上來源,不要憑記憶或常識,也不要反問要哪個來源。"
    "真的查不到就老實說查不到、再給已知背景,不要編造。")


def _track_publish(ctx: dict, conversation_id: str, name: str, result) -> None:
    """Accumulate honest publish evidence from tool results (§13). A click is NOT
    success; only a verified commit_action counts as publication_verified."""
    pub = ctx.setdefault("publish", {})
    data = getattr(result, "data", None) or {}
    if result.success and (name in _FILL_TOOLS or (name == "browser_steps" and data.get("typed"))):
        pub["content_in_editor"] = True
        pub["correct_editor_target"] = True
    if name in ("browser_upload_file", "browser_upload_image") and result.success:
        pub["file_uploaded"] = True
    if name == "browser_wait_for_signin" and result.success:
        pub.pop("login_required", None)
    # (The page that comes back WITH an action says so too - `page_after` - and since the
    # model no longer asks for a look after each action, it is mostly there that it is said.)
    wall = data.get("obstruction") or (data.get("page_after") or {}).get("obstruction") or {}
    if wall.get("reason") == "login_required" and not pub.get("content_in_editor"):
        # The platform is on its sign-in page: nothing can be posted, and 小言 never
        # types a password. Said as that, not as 「not in the post box yet」.
        pub["login_required"] = True
    if name in ("browser_commit_action", "browser_find_primary_commit_action"):
        # A platform confirmation that introduces a choice the user has not made -
        # who can see this - is not covered by the authorization they gave for the
        # article. Reuse the same revocation 先不要發 uses: the publish stops here and
        # only a fresh 發 re-authorizes it.
        if getattr(result, "error_type", "") == "secondary_confirmation_needs_user":
            pub["secondary_needs_user"] = True
            if conversation_id:
                from app.agent import cancellation

                cancellation.withdraw_publish_authorization(conversation_id)
            pub["publish_authorized"] = False
        if name == "browser_commit_action" and result.executed:
            pub["publish_action_executed"] = True
        # Only the press counts as published. Finding the button is verified too - it
        # was found - and that alone marked the post 「published」 before anything was
        # pressed (2026-10-19: the next press was refused as already published).
        if name == "browser_commit_action" and result.success and (result.verified or data.get("verified")):
            pub["publication_verified"] = True
            ev = data.get("evidence") or list(getattr(result, "verification_evidence", []) or [])
            if ev:
                pub["publication_evidence"] = ev
        if data.get("post_url"):
            pub["post_url"] = data["post_url"]
        if data.get("content_id"):
            pub["content_id"] = data["content_id"]
        if name == "browser_find_primary_commit_action":
            found = data.get("candidates") or ([data["candidate"]] if data.get("candidate") else [])
            pub["commit_candidates"] = found
            pub["intermediate_actions"] = data.get("intermediate_actions") or []
            if result.success and found and pub.get("publish_authorized") and conversation_id:
                from app.agent import cancellation

                cancellation.mark_about_to_post(conversation_id)
    _classify_commit_stage(pub, result)


def _classify_commit_stage(pub: dict, result) -> None:
    """Name the stage a publish is actually at, from the signals we already have.

    external_commit_state has known how to do this for a while and nothing called
    it, so a stalled publish could only be described in the completion gate's four
    coarse words. 「卡在第二個確認視窗」 and 「偵測到發布鈕但還沒按下去」 are
    both 「not published」, and telling the owner which one is the difference between
    a status and an explanation.
    """
    from app.browser import external_commit_state as commit_state

    data = getattr(result, "data", None) or {}
    signals = {
        "content_present": bool(pub.get("content_in_editor")),
        "editor_detected": bool(pub.get("correct_editor_target")),
        "commit_candidates": pub.get("commit_candidates") or [],
        "intermediate_actions": pub.get("intermediate_actions") or [],
        "secondary_confirmation": bool(pub.get("secondary_needs_user")),
        "submitting": bool(data.get("submitting") or data.get("spinner_present")),
        "upload_in_progress": bool(data.get("upload_in_progress")),
        "publication": {"verified": bool(pub.get("publication_verified"))},
        "error": "" if getattr(result, "success", False) else str(
            getattr(result, "error_type", "") or ""),
        "attempts_on_candidate": int(pub.get("commit_attempts") or 0),
    }
    try:
        stage = commit_state.classify_stage(signals)
    except Exception:  # noqa: BLE001 - a description must never break the turn
        return
    pub["commit_stage"] = stage.get("stage", "")
    pub["commit_stage_reason"] = stage.get("reason", "")
    pub["commit_next_action"] = stage.get("next_action", "")


# Tools that produce a saved file we should surface as an Artifact (Phase 2).
_ARTIFACT_TOOLS = {
    "browser_screenshot": ("screenshot", "image/png"),
    "desktop_screenshot": ("screenshot", "image/png"),
    "create_spreadsheet": ("file",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "create_document": ("file",
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "document_edit": ("file",
                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "spreadsheet_edit": ("file",
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "invoice_to_sheet": ("file",
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "spreadsheet_analyze": ("file",
                            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "create_pdf": ("pdf", "application/pdf"),
    "make_chart": ("image", "image/png"),
    "create_presentation": ("file",
                            "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
    "create_speech": ("audio", "audio/wav"),
    "create_music": ("audio", "audio/wav"),
    "create_video": ("video", "video/mp4"),
    "video_edit": ("video", "video/mp4"),
    "video_produce": ("video", "video/mp4"),
    "video_translate": ("video", "video/mp4"),
    "video_download": ("video", "video/mp4"),
    "video_shorts": ("video", "video/mp4"),
}


def _track_artifacts(ctx: dict, conversation_id: str, name: str, result) -> None:
    """Register any saved-file tool output as an Artifact (id + metadata), never
    base64 (§七.1-3). Accumulates artifact_ids in ctx for the envelope."""
    data = getattr(result, "data", None) or {}
    if not result.success:
        return
    # A tool that already created its own artifact (e.g. make_table) just reports the
    # id — accumulate it, never re-register.
    aid = data.get("artifact_id")
    if aid:
        ctx.setdefault("artifacts", []).append(aid)
        return
    local_path = data.get("local_path")
    if not local_path:
        return
    try:
        from app.artifacts import service as _service

        from app.agent import completion_claim as _makes

        # What this turn made, for the work journal (work_journal.note_turn). Paths stay
        # in the local record; the envelope's artifacts carry no path.
        if _makes.makes_a_file(name):
            made = ctx.setdefault("_made_files", [])
            made.append(str(local_path))
            made.extend(str(x["local_path"]) for x in data.get("extra_files") or []
                        if isinstance(x, dict) and x.get("local_path"))
        # The other files the same call made (a 16:9 copy of the film, its cover).
        for extra in data.get("extra_files") or []:
            if isinstance(extra, dict) and extra.get("local_path"):
                art = _service.register_existing(conversation_id or "task", extra["local_path"],
                                                 type=extra.get("artifact_type") or "file",
                                                 mime_type=extra.get("mime_type") or "application/octet-stream",
                                                 ttl_s=7 * 86400, made_here=True)
                if art is not None:
                    ctx.setdefault("artifacts", []).append(art.artifact_id)
    except Exception:  # noqa: BLE001 — artifacts must never break the task
        pass
    try:
        from app.artifacts import model, service

        atype, mime = _ARTIFACT_TOOLS.get(
            name, (data.get("artifact_type") or model.FILE,
                   data.get("mime_type") or "application/octet-stream"))
        # 給預設 TTL:截圖 1 天、其他產出檔 7 天。否則就地索引檔永不過期,24/7 常駐磁碟無限累積。
        ttl_s = 86400 if atype == "screenshot" else 7 * 86400
        from app.agent import completion_claim as _made

        art = service.register_existing(conversation_id or "task", local_path,
                                        type=atype, mime_type=mime, ttl_s=ttl_s,
                                        made_here=_made.makes_a_file(name))
        if art is not None:
            ctx.setdefault("artifacts", []).append(art.artifact_id)
    except Exception:  # noqa: BLE001 — artifacts must never break the task
        pass


# A location the white wall refuses will refuse every time. Asked to read a folder
# under AppData, the model tried file_list, file_list, file_search, file_copy and
# desktop_open_path - six refusals - and the turn ended 「我停在『查資料』這一步」 with
# the owner never told that the folder itself is out of bounds.
_BLOCKED_ERRORS = ("blocked_by_safety", "read_path_blocked", "outside_workspace",
                   "path_not_in_authorized_workspace", "system_path_forbidden",
                   "protected_path_forbidden")


def _refusal(result) -> str:
    """The sentence a safety refusal carries, or ""."""
    if getattr(result, "error_type", "") not in _BLOCKED_ERRORS:
        return ""
    return str(getattr(result, "error_message", "") or getattr(result, "summary", "") or "")


_SOURCE_TOOLS = ("web_search", "web_fetch")
# Tools that bring facts in from outside the model: after one of these has worked, what a
# deck shows as figures can be something that was found (turn_context.note_found).
_FINDS_FACTS = frozenset({
    "web_search", "web_fetch", "browser_read_page", "read_page_text", "browser_snapshot",
    "file_read", "file_read_document", "file_search_text", "docs_search", "spreadsheet_analyze",
    "data_analyze", "office_live_read", "ask_other_ai", "gmail_read", "gmail_list", "stock_quote",
    "exchange_rate", "weather", "air_quality", "real_price_query", "social_insights", "invoice_to_sheet"})
# Tools that fetch live data themselves. A successful call is as fresh as a web
# search: 「今天天氣怎麼樣」 got the real forecast from `weather`, then the freshness
# gate still demanded a web_search twice, and the model's third reply - 「還需要
# 我查什麼嗎？」 - replaced the forecast it had already given.
# exchange_rate / invoice_lottery / today_briefing / ask_other_ai too: 「日幣匯率多少」 got the
# rate and was then asked what to look up (2026-10-19).
_LIVE_PAGE_READS = ("browser_read_page", "social_accounts", "social_inbox", "social_insights")
_LIVE_DATA_TOOLS = ("weather", "taiwan_earthquake", "stock_quote", "exchange_rate", "invoice_lottery",
                    "tw_holidays", "fuel_price",
                    "today_briefing", "ask_other_ai", "air_quality", "security_scan", "security_check")


def _track_sources(ctx: dict, name: str, result) -> None:
    """Collect real source links (title + url) from research tools, so the reply can show
    CLICKABLE sources instead of bare site names. web_search gives results[{title,url}];
    web_fetch gives the page's final_url+title. Deduped by url, capped — accumulated in
    ctx for the envelope (parallels _track_artifacts)."""
    if not getattr(result, "success", False) or name not in _SOURCE_TOOLS:
        return
    data = getattr(result, "data", None) or {}
    found: list[dict] = []
    for row in (data.get("results") or []):                      # web_search (a matched page)
        url, title = row.get("url"), row.get("title")
        if isinstance(url, str) and url.startswith("http"):
            found.append({"title": (title or url).strip(), "url": url, "kind": "found"})
    fu = data.get("final_url")                                   # web_fetch (the page 小言 READ)
    if isinstance(fu, str) and fu.startswith("http"):
        found.append({"title": (data.get("title") or fu).strip(), "url": fu, "kind": "read"})
    for page in (data.get("pages") or []):                       # web_search read=N
        pu = page.get("final_url")
        if isinstance(pu, str) and pu.startswith("http"):
            found.append({"title": (page.get("title") or pu).strip(), "url": pu, "kind": "read"})
    if not found:
        return
    bucket = ctx.setdefault("sources", [])
    by_url = {s["url"]: s for s in bucket}
    for s in found:
        existing = by_url.get(s["url"])
        if existing is not None:
            # same url seen again: a READ (web_fetch) page is more precise than a
            # search hit — upgrade so ranking keeps the exact page 小言 actually read.
            if s.get("kind") == "read":
                existing["kind"] = "read"
                existing["title"] = s["title"] or existing.get("title")
        elif len(bucket) < 12:
            bucket.append(s)
            by_url[s["url"]] = s


_LIST_TOOLS = ("web_search", "file_list", "file_search", "video_find")


def _track_list_candidates(ctx: dict, name: str, result) -> None:
    """Record the items of ANY 'list' tool as last_candidates so a follow-up like
    「第二個 / 那個 / 剛剛那則」 resolves against them next turn (understanding.
    resolve_implicit_context). Generic: web_search hits (with url) and file listings
    (with path) — not just news. Most-recent list wins."""
    if not getattr(result, "success", False) or name not in _LIST_TOOLS:
        return
    data = getattr(result, "data", None) or {}
    cands: list[dict] = []
    for i, row in enumerate(data.get("results") or [], 1):          # web_search
        url = row.get("url")
        if isinstance(url, str) and url.startswith("http"):
            cands.append({"index": i, "name": (row.get("title") or url).strip(),
                          "url": url, "snippet": (row.get("snippet") or "").strip()})
    for i, e in enumerate(data.get("entries") or [], 1):            # file_list
        if e.get("path"):
            cands.append({"index": i, "name": e.get("name", ""), "path": e["path"],
                          "is_dir": bool(e.get("is_dir"))})
    for i, e in enumerate(data.get("matches") or [], 1):            # file_search
        if isinstance(e, dict) and e.get("path"):
            cands.append({"index": i, "name": e.get("name", ""), "path": e["path"],
                          "is_dir": bool(e.get("is_dir"))})
    if cands:
        ctx["last_candidates"] = cands[:20]


_PROGRESS_TAG = "【進度】"


def _with_progress(provider: BaseAgentProvider, messages: list[dict],
                   note: str, previous: dict | None) -> dict | None:
    """Put the current progress in front of the model, replacing the last one.

    The first version built the message itself as {role, content} - the OpenAI
    shape. Gemini takes {role, parts:[{text}]} and answered 400 Unknown name
    "content", which broke every live call on the default brain. Each provider
    owns its own message shape, so the message is built by the provider.

    The previous line is removed by IDENTITY rather than by matching its text,
    for the same reason: this code does not get to know what shape it is in.
    (Measured 2026-10-21: gemini-3.8-flash's implicit cache hits only a request
    identical to an earlier one, never one that extends it, so keeping old lines
    would not buy a cache hit.)
    """
    if previous is not None:
        for index, message in enumerate(messages):
            if message is previous:
                del messages[index]
                break
    provider.append_user_nudge(messages, _PROGRESS_TAG + note)
    return messages[-1]


def _is_publish_task(task_profile: dict | None) -> bool:
    actions = set((task_profile or {}).get("requested_actions") or [])
    return bool(actions & {"publish", "schedule"})


def _publish_gate(ctx: dict, task_profile: dict | None) -> dict:
    """Run the completion gate over the collected publish evidence."""
    prof = task_profile or {}
    ev = dict(ctx.get("publish") or {})
    # The profile's authorization holds unless THIS run withdrew it (a platform's second
    # confirmation): it used to overwrite the withdrawal, and the model was nudged to
    # press commit through the very choice the owner had not made.
    if prof.get("publish_authorized") and ev.get("publish_authorized") is not False:
        ev["publish_authorized"] = True
    if ev.get("publication_evidence"):
        ev["publication_verified"] = True
    if ev.get("publication_verified"):
        # A verified publication proves the steps before it. Nothing records
        # content_composed, so a verified SCHEDULED post could never pass and was
        # narrated 「文章還在準備中」.
        ev.setdefault("content_composed", True)
        ev.setdefault("correct_editor_target", True)
        ev.setdefault("content_in_editor", True)
        ev.setdefault("file_uploaded", True)
        # The press only happens through safety: authorized beforehand, or the owner
        # said yes to its question. A verified post answered 「好」 was still read as
        # 「not authorized」, the gate asked for request_confirmation, and the model
        # was sent to press 發佈 a second time (2026-10-19, stopped by a 2nd question).
        ev["publish_authorized"] = True
    return completion_gate.evaluate(prof.get("requested_actions") or [], ev)


# Honest, non-future-tense narration per outstanding next_action (§13, §15). Never
# "我會繼續處理" while the loop has stopped; never "換個說法".
_PUBLISH_STALL_MSG = {
    "upload_file": "檔案還沒交到平台的上傳欄位，所以還沒有上傳，也沒有發布。",
    "request_confirmation": "文章我已經準備好了，但還需要你授權我才能正式發布。要我發出去就跟我說一聲。",
    "fill_editor": "內容還沒完整放進發文框，我先把它準備好，還沒有發布。",
    "compose": "文章還在準備中，還沒有發布。",
    "publish": "文章已經填好了，但我還沒按下發布，沒有假裝完成；你確認後我就送出。",
    "verify_or_recover": "我送出了發布的動作，但還沒看到成功的證據，所以不會說已經發布；你的文章我完整保留著，"
                         "可以再讓我確認一次或換個方式送出。",
}


# Where it actually stopped, in the owner's words. The completion gate knows four
# coarse next-actions; these say which of them, and are preferred when known.
_COMMIT_STAGE_MSG = {
    "secondary_confirmation": "平台又跳了一個確認視窗（例如要選給誰看），"
                              "那不在你原本授權的範圍裡，所以我停下來。文章還在。",
    "intermediate_step": "還在中間步驟（畫面只有「下一步」，還沒看到真正的發布鈕），"
                         "所以還沒有發出去。",
    "submitting": "發布送出中，還沒看到成功的證據，所以我不會說已經發了。",
    "switch_strategy": "發布鈕我按了兩次都沒反應，不再硬敲同一個。文章完整保留著。",
    "terminal_failure": "這個帳號現在發不了（可能是登入掉了）。我沒有碰它，文章還在。",
    "preflight": "附件還在上傳，沒傳完前我不會按發布。",
}


_SIGNIN_NUDGE = ("內部執行規則（不要回覆或提到這段文字）：網站停在登入頁。呼叫 browser_wait_for_signin "
                 "讓使用者自己登入（你絕不輸入帳號密碼），登入畫面消失後再看一次頁面，接著把原本的事做完。")
_LOGIN_REQUIRED_MSG = ("要發文的網站在 Chrome 上是登出狀態（畫面停在登入頁），我不會替你輸入帳號密碼，"
                       "所以這次沒有發出去。請先在 Chrome 登入，登入後跟我說「發吧」，我就接著發。")


_ASKS_WHAT_TO_POST_RE = re.compile(
    r"(?:寫|發|貼|PO|po)(?:些|點)?什麼|什麼(?:內容|主題)|哪(?:個|一個|方面的?)(?:主題|內容|題目)|"
    r"(?:主題|內容|題目)(?:是|要)(?:什麼|哪)|想(?:寫|發|分享)(?:些|點)?什麼|關於什麼")


def _asks_what_to_post(body: str, typed: list | None) -> bool:
    """The model asks the owner what the post should say, and nothing was typed yet."""
    text = str(body or "").strip()
    if not text or any(len(str(t).strip()) >= 10 for t in typed or []):
        return False
    return ("？" in text or "?" in text) and bool(_ASKS_WHAT_TO_POST_RE.search(text)) and len(text) <= 400


def _publish_stall_message(gate: dict, publish_state: dict | None = None) -> str:
    if (publish_state or {}).get("login_required"):
        return _LOGIN_REQUIRED_MSG
    stage = str((publish_state or {}).get("commit_stage") or "")
    if stage in _COMMIT_STAGE_MSG:
        return _COMMIT_STAGE_MSG[stage]
    return _PUBLISH_STALL_MSG.get(gate.get("next_action"),
                                  "發布還沒完成，我不會假裝成功；你的文章我已經保留著。")


from app.agent import site_catalog  # noqa: E402

_PLATFORM_NAMES = site_catalog.PLATFORM_NAMES       # the one table of what a platform is called


def _with_posted_summary(msg: str, pub: dict | None, typed: list | None, platform: str = "") -> str:
    """A post verified as published says so, where, and what went out. After the owner's
    「好」 the reply was 「目前發文與驗證流程均已全數確認完畢，隨時可進行下一項任務」 - nothing
    about what was posted or where (owner, 2026-11-03: 「把發文回復也弄清楚一點」)."""
    if not (pub or {}).get("publication_verified"):
        return msg
    post = max((str(t).strip() for t in typed or [] if len(str(t).strip()) >= 10), key=len, default="")
    if post and post[:15] in (msg or ""):
        return msg
    where = _PLATFORM_NAMES.get(str(platform or "").lower(), "")
    lead = f"已經發到 {where} 了" if where else "已經發出去了"
    lines = [lead + "，我也確認貼文已經出現在頁面上。"]
    if post:
        lines += ["", "發出的內容：", post]
    if (pub or {}).get("post_url"):
        lines += ["", "貼文網址：" + str(pub["post_url"])]
    return "\n".join(lines)


def _with_written_post(msg: str, body: str = "", typed: list | None = None) -> str:
    """A stopped post's reply carries the post. The stall lines replaced the model's
    reply whole, so 「我想去FB發文…」 came back 「內容還沒完整放進發文框，我先把它準備好」
    with no article anywhere, and the owner had to ask 「我看一下文章」 (2026-10-19).
    What was typed into the composer is shown first (that is what is on the page);
    else what the model wrote, when it is long enough to be the post."""
    in_box = max((str(t).strip() for t in typed or [] if len(str(t).strip()) >= 30), key=len, default="")
    post, lead = (in_box, "已經放進發文框的內容：") if in_box else ("", "")
    text = str(body or "").strip()
    # Never the model's own 「已經發布了」: with nothing in the composer its false claim
    # was shown under 「先幫你寫好的內容：」 as if it were the post (2026-11-14 18:13).
    from app.agent import completion_claim as _claims

    if (not post and len(text) > 60 and text not in msg
            and not _claims.claims_published(text)):
        post, lead = text, "先幫你寫好的內容："
    if not post or post[:20] in msg:
        return msg
    return msg + "\n\n" + lead + "\n" + post


# Refusals that are guidance for the model's next move, not a failure of the task.
_GUIDANCE_ERRORS = ("tool_not_available_this_turn", "gathering_limit_reached", "skipped", "already_published",
                    "use_commit_action",
                    # A table sent back once to use the values that were really read (provenance).
                    "values_without_source",
                    # 「several choices hold these words: which one?」 is a question back, not a
                    # failure - a form finished after it ended 「部分完成」 (live, 2026-11-10).
                    "ambiguous_option",
                    "ambiguous_element", "stale_element_ref", "operation_channel_timed_out")


_PASSWORD_REFUSED = "password_entry_refused"     # app/safety/credential_guard.REFUSED


def _is_password_refusal(step: dict) -> bool:
    return (step.get("error_type") == _PASSWORD_REFUSED
            or (step.get("error_type") == "blocked_by_safety" and step.get("reason") == _PASSWORD_REFUSED))


def _authentication(steps: list[dict]) -> str:
    """How signing in went in this turn, when a password was refused:
    "" - no password was refused;
    "user_assisted" - the owner signed in (browser_wait_for_signin came back done) and a
        later step of the job ran and was verified;
    "waiting" - the sign-in is still the owner's to do (never waited, or the wait did not
        end in a sign-in);
    "not_finished" - the owner signed in, but nothing of the job was done and verified after.
    The password rule itself never changes here: a refusal stays a refusal."""
    steps = steps or []
    refused = [i for i, s in enumerate(steps) if _is_password_refusal(s)]
    if not refused:
        return ""
    signed = [i for i, s in enumerate(steps) if i > refused[0] and s.get("success")
              and s.get("tool") == "browser_wait_for_signin"]
    if not signed:
        return "waiting"
    after = steps[signed[-1] + 1:]
    if any(s.get("success") and s.get("verified") for s in after):
        return "user_assisted"
    return "not_finished"


def _unrecovered_failure(steps: list[dict]) -> bool:
    """A failed step the turn did not get past.

    Any failure used to mark the whole turn PARTIAL: a video verified playing after one
    refused click, or a page read through the browser after web_fetch failed, ended
    「not completed」. A failure counts when it is not guidance for the next move and no
    later step of the same tool succeeded."""
    handed_over = _authentication(steps) == "user_assisted"
    for i, s in enumerate(steps or []):
        if s.get("success"):
            continue
        kind = str(s.get("error_type") or "")
        if kind in _GUIDANCE_ERRORS or kind.startswith("media_flow_blocked"):
            continue
        # A refused password is not a failure once the owner signed in and the job went
        # on: the sign-in was handed over, as it must be (Chrome verification, 2026-11-15).
        if handed_over and _is_password_refusal(s):
            continue
        tool = s.get("tool")
        # Recovered by the same KIND of action too: a form whose first browser_type hit
        # a COM error and was then typed through desktop_type_text ended 「部分完成」
        # with every field in place (2026-10-16).
        kind_of = _ACTION_FAMILY.get(str(tool), str(tool))
        if any(t.get("success") and _ACTION_FAMILY.get(str(t.get("tool")), str(t.get("tool"))) == kind_of
               for t in steps[i + 1:]):
            continue
        return True
    return False


_ACTION_FAMILY = {
    **{t: "type" for t in ("browser_type", "browser_set_field", "browser_steps",
                           "desktop_type_text", "desktop_set_text")},
    **{t: "click" for t in ("browser_click", "browser_click_candidate", "browser_click_visual_target",
                            "desktop_click", "desktop_click_visual")},
    **{t: "open" for t in ("browser_navigate", "browser_open_new_tab")},
    **{t: "key" for t in ("browser_press_key", "desktop_press_key")},
}


def _fresh_request_state(conversation_id: str, task_profile: dict | None) -> None:
    """What one request decided does not decide the next.

    「The current task」 is the conversation, which on the orb lasts for days, so state
    kept per task outlived the request it belonged to: a yes to 「還要繼續搬剩下的嗎」
    covered the next request's moves too; a window brought forward once was never
    brought forward again in that conversation; a vision target rejected on one page
    (ids are screen positions, visual:000…) was skipped on every later page. A
    confirmation resume is not a new request and does not come through here.
    """
    try:
        from app.agent import executor
        from app.agent import operation_visibility_controller as ovc
        from app.browser import runtime_router

        executor.forget_task(str((task_profile or {}).get("task_id") or ""))
        ovc.reset(conversation_id)
        runtime_router.forget_rejected(conversation_id)
    except Exception:  # noqa: BLE001 - never stops a request
        pass


# Looking is not operating: a turn whose tools only read, checked or looked things up
# has nothing to hand back. 「這封簡訊是不是詐騙」 ran the scam check, answered with its
# three signals and 「到官網自己查，不要點連結」 - the right advice - and the hand-back
# gate sent it back; the second answer dropped the signals (2026-10-18).
_ONLY_LOOKS = frozenset({"browser_read_page", "browser_snapshot", "browser_get_url",
                         "browser_screenshot", "browser_list_tabs", "browser_observe_visual",
                         "browser_inspect_form", "browser_inspect_dialogs", "browser_inspect_blockers",
                         "browser_find_candidates", "browser_get_options", "browser_verify_media",
                         "desktop_get_active_window", "desktop_list_windows", "desktop_snapshot",
                         "desktop_screenshot", "desktop_list_apps"})


def _indexed_docs_note(schemas: list[dict]) -> str:
    """Which of the owner's folders are indexed (doc_index), when docs_search may be used."""
    if not any(s.get("name") == "docs_search" for s in schemas or []):
        return ""
    try:
        import os

        from app.files import doc_index

        kept = doc_index.folders()
    except Exception:  # noqa: BLE001 - a note is never worth a failed turn
        return ""
    if not kept:
        return ""
    names = "、".join(f"{os.path.basename(f['folder'].rstrip(os.sep)) or f['folder']}（{f['files']} 個檔）"
                     for f in kept[:6])
    return ("\n\n使用者讓你建過索引的文件資料夾：" + names + "。問到他自己的資料（合約、保單、帳單、"
            "通知、證件上的日期或金額…）先用 docs_search 從這些文件找，根據找到的段落回答並說出處；"
            "沒找到就說沒找到，不要猜。")


def _deck_note(schemas: list[dict], user_message: str = "", allowed: list | None = None) -> str:
    """How a deck is made here and what the last few looked like, when a deck may be made
    this turn (deck_memory): the tool is on hand, or the owner's words ask for a deck and
    the tool can be asked for."""
    try:
        from app.tools import deck_memory

        on_hand = any(s.get("name") == "create_presentation" for s in schemas or [])
        asked = bool(deck_memory.ASKS_FOR_A_DECK_RE.search(user_message or "")) and any(
            s.get("name") == "create_presentation" for s in allowed or [])
        if not (on_hand or asked):
            return ""
        return deck_memory.note()
    except Exception:  # noqa: BLE001 - a note is never worth a failed turn
        return ""


def _background_note(conversation_id: str) -> str:
    """What is being done behind this conversation right now (background_jobs)."""
    try:
        from app.agent import background_jobs

        return background_jobs.note_for_turn(conversation_id)
    except Exception:  # noqa: BLE001 - a note is never worth a failed turn
        return ""


def _routine_run() -> bool:
    try:
        from app.runtime import proactive

        return bool(proactive.executing_routine())
    except Exception:  # noqa: BLE001
        return False


def _note_followup(user_message: str, conversation_id: str, result: dict) -> None:
    """A job that operated something and stopped half way is followed up in the morning
    briefing (app/agent/followups.py); the same job finished later clears it."""
    try:
        from app.agent import followups
        from app.runtime import proactive

        if proactive.executing_routine():
            return
        status = result.get("status")
        if status == progress.DONE:
            followups.note_finished(user_message)
        elif status == progress.PARTIAL and _operated_something(result.get("steps") or []):
            followups.note_unfinished(user_message, conversation_id=conversation_id,
                                      where=str(result.get("friendly_message") or "")[:100])
    except Exception:  # noqa: BLE001 - a note is never worth a failed turn
        pass


def _lane_note(user_message: str) -> str:
    """The owner's own way for this kind of work (work_journal lanes), when they set one."""
    try:
        from app.agent import work_journal

        return work_journal.how_note(turn_context.owner_text() or user_message, routine=_routine_run())
    except Exception:  # noqa: BLE001 - a note is never worth a failed turn
        return ""


def _work_note(user_message: str, schemas: list[dict]) -> str:
    """How a request like this one got done before (work_notes), only for a turn that
    can operate a page or a program."""
    if not any(str(s.get("name") or "").startswith(("browser_", "desktop_", "request_tools"))
               for s in schemas or []):
        return ""
    try:
        return work_notes.hint(user_message)
    except Exception:  # noqa: BLE001 - a hint is never worth a failed turn
        return ""


def _acted(steps: list) -> bool:
    """Did this turn already do something - a successful step that is not only a read?"""
    from app.agent import safety

    return any((st or {}).get("success") and safety._TOOL_ACTION.get(str(st.get("tool") or "")) != "read"
               and str(st.get("tool") or "") not in _ONLY_LOOKS for st in steps or [])


# Refusals about WHICH browser window, or of a desktop tool reaching for one (P0f F8): the
# owner has to bring the window forward. Sending the model back to 「try another way」 after
# one of these is exactly what the other tools must not be used for.
_WINDOW_REFUSALS = frozenset({"browser_window_ambiguous", "browser_window_not_on_desktop",
                              "browser_window_unverifiable", "browser_window_fronted_by_desktop_tool",
                              "browser_through_browser_tools", "use_browser_tools", "window_owner_unknown",
                              "switch_or_launch_key", "browser_dialog_without_permit", "drop_on_another_window"})


def _refused_for_the_window(steps: list) -> bool:
    return any(str((st or {}).get("error_type") or "") in _WINDOW_REFUSALS
               or str((st or {}).get("reason") or "") in _WINDOW_REFUSALS for st in steps or [])


def _operated_something(steps: list) -> bool:
    """Did this turn click, type or press in a browser or a desktop program?"""
    for st in steps or []:
        tool = str((st or {}).get("tool") or "")
        if tool.startswith(("browser_", "desktop_")) and tool not in _ONLY_LOOKS:
            return True
    return False


def run_tool_loop(provider: BaseAgentProvider, user_message: str, *, conversation_id: str = "",
                  max_steps: int = MAX_STEPS_DEFAULT, allowed_roots: list[str] | None = None,
                  history: list[dict] | None = None, context_note: str = "",
                  emitter: Emitter | None = None, metrics: TaskMetrics | None = None,
                  task_profile: dict | None = None) -> dict:
    turn_context.set_owner_text(user_message)
    registry.ensure_loaded()
    metrics = metrics or TaskMetrics()
    metrics.mark("request_accepted_ms")
    schemas = _cached_schemas(metrics)
    from app.agent import tool_access_policy

    access_policy = (task_profile or {}).get("tool_access_policy")
    schemas = tool_access_policy.filter_schemas(schemas, access_policy)
    # Hand over the tools there is evidence for, not all of them (tool_selection):
    # every request used to carry all 100 definitions, ~18,600 input tokens a call.
    # `allowed_schemas` is what the turn's policy permits; request_tools widens
    # toward it and can never reach past it.
    from app.agent import tool_selection

    allowed_schemas = schemas
    if not access_policy or access_policy.get("mode") in (None, "unrestricted"):
        families = tool_selection.select_families(
            user_message, {"intent": (task_profile or {}).get("intent")}, conversation_id)
        if any(s.get("name") == "run_python" for s in allowed_schemas):
            families.add("code")      # the policy already decided code was asked for
        schemas = tool_selection.narrow(allowed_schemas, families)
    docs_note = _indexed_docs_note(allowed_schemas)
    if docs_note and not any(s.get("name") == "docs_search" for s in schemas):
        # The owner's own documents are indexed: a question about them (「我的租約什麼時候
        # 到期」) names no file family, and without the tool it was answered from memory.
        schemas = schemas + [s for s in allowed_schemas if s.get("name") == "docs_search"]
    behind_note = _background_note(conversation_id)
    if behind_note and not any(s.get("name") == "background_work" for s in schemas):
        schemas = schemas + [s for s in allowed_schemas if s.get("name") == "background_work"]
    metrics.tools_exposed = len(schemas)
    # What stays the same from turn to turn comes first and what changes comes last.
    # (Measured 2026-10-21: gemini-3.8-flash's implicit cache only hits a request
    # identical to an earlier one, so this order is tidiness, not a cache gain.)
    system = (_identity_line() + SYSTEM_PROMPT + _outbound_capability_note() + _voice_capability_note()
              + _workspace_note(allowed_schemas))
    if len(schemas) < len(allowed_schemas):
        system += ("\n\n這一回合先給你最可能用到的工具。要做的事需要清單上沒有的工具時"
                   "（例如操作瀏覽器、檔案、桌面程式、做文件），先呼叫 request_tools "
                   "要那一類，下一步就能用；不要因為清單上沒有就說做不到。")
    # A provider handed ZERO tools while the system prompt tells it that it operates
    # this computer does not degrade politely — Gemini answers MALFORMED_FUNCTION_CALL
    # with empty text, which the user sees as 「這次的回應被截斷了」. Whenever the tool
    # surface is empty, say so, so the turn is answered in words instead.
    if not schemas:
        system += ("\n\n這一回合沒有可用的工具，你無法操作這台電腦。"
                   "請直接用文字回答使用者；需要更多資訊就直接問，不要嘗試呼叫任何工具。")
    system += (_handout_note(user_message, allowed_schemas)
               + (("\n\n目前情境：\n" + context_note) if context_note else "")
               + _work_note(user_message, allowed_schemas) + docs_note + _lane_note(user_message)
               + _deck_note(schemas, user_message, allowed_schemas)
               + (("\n\n" + behind_note) if behind_note else "")
               + "\n\n" + _now_line())
    messages = provider.build_initial_messages(system, user_message, history)
    cancellation.start(conversation_id)
    task_generation = cancellation.generation(conversation_id)
    cancellation.set_active(conversation_id)  # this task now drives the worker (§3)
    # Phase 1: reflect the running task in the shared service state + heartbeat so
    # the UI / tray / mobile show a real "busy" status. Best-effort; never fatal.
    try:
        from app.runtime import heartbeat, lifecycle

        lifecycle.set_current_task(conversation_id)
        heartbeat.beat("agent_loop", healthy=True, detail="running")
        heartbeat.set_service(current_task=conversation_id)
    except Exception:  # noqa: BLE001
        pass
    _fresh_request_state(conversation_id, task_profile)
    ctx: dict = {}
    if access_policy and access_policy.get("mode") != "unrestricted":
        ctx["tool_access_policy"] = {
            "mode": access_policy.get("mode"),
            "reason": access_policy.get("reason"),
            "allowed_tools": list(access_policy.get("allowed_tools") or []),
        }
    # Media "play something" task: activate the monotonic flow + search guard so a
    # successful first search is NOT re-run because playback isn't confirmed yet
    # (UNKNOWN != FAILURE). Site-agnostic; the LLM still decides each step.
    if media_task_flow.is_media_play_task(user_message):
        ctx["media_flow"] = media_task_flow.new_state()
    # Honor a publish authorization only if it was NOT revoked by an abort_publish
    # interrupt for this conversation (§7: 先不要發 must stop the commit).
    if (task_profile or {}).get("publish_authorized") and not cancellation.publish_revoked(conversation_id):
        ctx.setdefault("publish", {})["publish_authorized"] = True
    if (task_profile or {}).get("upload_task") and not cancellation.publish_revoked(conversation_id):
        ctx.setdefault("publish", {})["upload_task"] = task_profile["upload_task"]
    if (task_profile or {}).get("publish_authorized") or (task_profile or {}).get("upload_task") \
            or _is_publish_task(task_profile or {}):
        # It will do something that leaves the computer: its window is never swapped for
        # another one, and no other task moves the browser under it.
        try:
            from app.browser import task_binding

            task_binding.mark_consequential(conversation_id, "publish_task")
        except Exception:  # noqa: BLE001
            pass
    from app.agent import requested_items

    ctx["listed_items"] = requested_items.listed_items(user_message)
    try:
        from app.social import composer_workflow

        with composer_workflow.active((task_profile or {}).get("composer_workflow")):
            result = _drive(provider, messages, schemas, conversation_id, max_steps, allowed_roots, [],
                            time.monotonic(), ctx, emitter=emitter or progress_bus.NULL_EMITTER,
                            metrics=metrics, task_profile=task_profile,
                            wants_deliverable=_wants_a_deliverable(user_message),
                            quick_question=not _asks_for_depth(user_message),
                            all_schemas=allowed_schemas,
                            simple_lookup=_is_simple_lookup(user_message))
        # So that 「那第二個呢」 next turn starts with the tools this one needed.
        tool_selection.remember_used(
            conversation_id, [st.get("tool") for st in (result.get("steps") or [])])
        _note_followup(user_message, conversation_id, result)
        preflight_gate.forget(conversation_id)    # a turn that never needed the page
        try:
            from app.agent import work_journal

            work_journal.note_turn(turn_context.owner_text() or user_message, result,
                                   conversation_id=conversation_id, routine=_routine_run())
        except Exception:  # noqa: BLE001 - a record is never worth a failed turn
            pass
        return result
    except Exception:
        cancellation.finish(conversation_id, failed=True, generation=task_generation)
        raise
    finally:
        if cancellation.active() == conversation_id:
            cancellation.set_active(None)
            _release_browser(conversation_id)
        try:
            from app.runtime import heartbeat, lifecycle

            if lifecycle.current_task() == conversation_id:
                lifecycle.set_current_task(None)
                heartbeat.beat("agent_loop", healthy=True, detail="idle")
                heartbeat.set_service(current_task=None)
        except Exception:  # noqa: BLE001
            pass


def _pending_has_commit(pending: confirmation.Pending) -> bool:
    """A user-approved confirmation whose pending calls include a publish/commit IS the
    authorization for that commit — even on the resume path where task_profile is not
    reconstructed (§3: approval-is-authorization, never an LLM-supplied string)."""
    return any((c or {}).get("name") == "browser_commit_action" and not (c or {}).get("skip_reason")
               for c in (pending.pending_calls or []))


def _release_browser(conversation_id: str) -> None:
    """This run ended or waits for the owner: it no longer holds the browser."""
    try:
        from app.browser import task_binding

        task_binding.release(conversation_id)
    except Exception:  # noqa: BLE001
        pass


def _grant_what_was_approved(conversation_id: str, pending: confirmation.Pending) -> None:
    """The owner said yes to a question that named a platform, an account, content and a
    window: make exactly those authorizations, and put the task back in THAT window. The
    press itself is checked again against them (runtime_router). A paused call that carried
    no such proposal authorizes no outward press (P0 audit, 2026-11-30)."""
    try:
        from app.browser import task_binding, window_identity
        from app.safety import action_authorization as aa

        aa.new_request(conversation_id)
        for call in pending.pending_calls:
            if not isinstance(call, dict) or call.get("skip_reason"):
                continue
            proposal = call.get("authorization")
            asked_in = call.get("reply_window")
            if not isinstance(proposal, dict) and not isinstance(asked_in, dict):
                continue
            window = window_identity.WindowIdentity.from_dict(
                proposal.get("window") if isinstance(proposal, dict) else asked_in)
            if window is None:
                continue
            # The yes is for THAT window, as it was when the question was asked: read again
            # now, before anything is granted. Gone, another program behind the handle, a
            # restarted browser, an identity that cannot be read - the confirmation is void:
            # nothing granted, the paused call not run, and no other window instead, however
            # alike its title, address, account and content (P0d L2; P0c K25).
            from app.browser import runtime_router

            why = runtime_router.why_window_no_longer_counts(window)
            if why:
                # Answered as refused when the turn resumes; the yes never runs it.
                call["skip_reason"] = "bound_window_lost"
                call["skip_summary"] = runtime_router.leave_task_with_its_lost_window(conversation_id, window, why)
                try:
                    from app.social import replies as _replies

                    _replies.note_window(conversation_id, "", None)
                except Exception:  # noqa: BLE001
                    pass
                continue
            if task_binding.get(conversation_id) is None:
                task_binding.bind(conversation_id, window)
                if isinstance(proposal, dict):
                    task_binding.note_inputs_restored(conversation_id, int(proposal.get("inputs") or 0))
            if not isinstance(proposal, dict):
                # A list of replies: its handler makes the approval, for this window.
                from app.social import replies as _replies

                _replies.note_window(conversation_id, str((call.get("arguments") or {}).get("platform") or "").lower(),
                                     asked_in)
                continue
            task_binding.mark_consequential(conversation_id, str(proposal.get("action") or "outward"))
            if proposal.get("action") == aa.UPLOAD:
                # The yes is for handing THIS file over (a picker that was not open yet may
                # be retried). It never covers the publish that follows (P0b S6).
                aa.grant(conversation_id, {**proposal, "scope": "upload"}, source="owner_confirmation",
                         ttl_s=aa.LIST_TTL_S, uses=3, void_on_input=False)
            else:
                aa.grant(conversation_id, proposal, source="owner_confirmation")
    except Exception:  # noqa: BLE001 - no authorization is the safe result: the press is refused
        pass


def _publish_authorized(ctx: dict) -> bool:
    """The LOCAL publish-authorization signal (set from external_action_policy via the
    task_profile / approved confirmation). Safety uses THIS, never an LLM-supplied
    authorization_id string — a publish runs without re-asking only when it is locally
    authorized for this task."""
    return bool((ctx.get("publish") or {}).get("publish_authorized"))


def _upload_task(ctx: dict) -> dict | None:
    """The owner named the platform the file goes to (「上傳到 YouTube」)."""
    return (ctx.get("publish") or {}).get("upload_task") or None


def _approved_upload(pending: confirmation.Pending) -> dict | None:
    """The upload question the owner said yes to, if this confirmation was one. It was
    stamped on the locally stored call when the question was asked."""
    for c in pending.pending_calls or []:
        if (c or {}).get("covers_publish") and not (c or {}).get("skip_reason"):
            return c.get("upload_task") or {}
    return None


def resume_with_confirmation(pending: confirmation.Pending, provider: BaseAgentProvider, *,
                             approved: bool, allowed_roots: list[str] | None = None,
                             max_steps: int = MAX_STEPS_DEFAULT,
                             emitter: Emitter | None = None,
                             metrics: TaskMetrics | None = None,
                             task_profile: dict | None = None) -> dict:
    """Resume a paused task. Executes the awaited calls (confirmed) then continues."""
    t0 = time.monotonic()
    emitter = emitter or progress_bus.NULL_EMITTER
    metrics = metrics or TaskMetrics()
    schemas = _cached_schemas(metrics)
    messages = _restore_pending_messages(provider, pending.messages)
    steps = list(pending.completed_steps)
    pending_tool_calls = [ToolCall(c.get("name", ""), c.get("arguments") or {}, c.get("id", ""))
                          for c in pending.pending_calls]

    ctx: dict = {}
    from app.agent import requested_items

    # What the paused turn was doing comes back with it: without its task profile the
    # resumed run had no publish / freshness / graph gate and no task type (a confirmed
    # FB upload could end 「已發布」 with nothing pressed), and the listed items were
    # re-read from the OLDEST message of a days-long conversation.
    saved = pending.task or {}
    turn_context.set_owner_text(str(saved.get("owner_text") or ""))
    if task_profile is None and saved.get("task_profile"):
        task_profile = dict(saved["task_profile"])
    ctx["listed_items"] = list(saved.get("listed_items") or [])
    ctx["typed_before"] = requested_items.typed_in(pending.messages, _TYPING_TOOLS)
    # An approved confirmation of an external action IS the user's authorization — including
    # on the resume path where task_profile isn't reconstructed: if the user approved a turn
    # whose pending calls include a commit, that approval authorizes THAT commit (§3).
    # Only a confirmation that actually contained the commit authorizes it. Approving
    # an image upload or a file write inside a publish task used to authorize the
    # publish too, so browser_commit_action then ran without ever being asked about.
    if approved and _pending_has_commit(pending):
        ctx.setdefault("publish", {})["publish_authorized"] = True
    approved_upload = _approved_upload(pending) if approved else None
    if approved_upload is not None:
        ctx.setdefault("publish", {})["publish_authorized"] = True
        # The yes covers THIS upload: handing the same task's file to the picker again
        # (the picker was not open yet, a retry) does not ask a second time.
        ctx["publish"]["upload_task"] = {**approved_upload, "approved": True}
        if task_profile is None:
            # The resume carries no profile; without one the completion gate would let
            # the run end at 「file picked」. The upload owes these steps.
            from app.agent import publish_intent as _pi

            task_profile = {"intent": "upload_media", "content_task_level": "publish_content",
                            "requested_actions": list(_pi.UPLOAD_ACTIONS), "publish_authorized": True,
                            "upload_task": {**approved_upload, "approved": True}}
    if not approved:
        # User cancelled: complete the tool turn with a cancellation result so the
        # provider history stays valid, then stop.
        emitter.emit(progress_bus.CANCELLED)
        outcomes = [{"call_id": c["id"], "name": c.get("name", ""),
                     "content": '{"success": false, "error_type": "cancelled"}',
                     "success": False} for c in pending.pending_calls]
        provider.append_tool_results(messages, outcomes)
        return _envelope(progress.CANCELLED, "好的，已取消這個操作，沒有執行。", steps, provider, t0,
                         metrics=metrics)

    conversation_id = pending.conversation_id
    cancellation.start(conversation_id)
    cancellation.set_active(conversation_id)
    token = CancelToken(conversation_id)
    _grant_what_was_approved(conversation_id, pending)
    try:
        answered: dict[int, dict] = {}
        for index, c in enumerate(pending.pending_calls):
            if token.is_cancelled():
                emitter.emit(progress_bus.CANCELLED)
                cancellation.finish(conversation_id)
                return _cancel_envelope(steps, provider, t0, ctx, metrics)
            if c.get("skip_reason"):
                # Refused when the turn paused (not offered this turn / cut off). The
                # yes covered the calls that needed it, never these.
                from app.tools.results import ToolResult

                refused = ToolResult(success=False, summary=str(c.get("skip_summary") or ""),
                                     executed=False, verified=False,
                                     error_type=str(c["skip_reason"]))
                _trace(steps, "planning", c["name"], refused)
                answered[index] = _outcome(refused, pending_tool_calls[index])
                continue
            emitter.emit(progress_bus.EXECUTING, tool=c["name"])
            sw = Stopwatch()
            with progress_bus.tool_scope(emitter, c["name"]):
                result = executor.run_tool(
                    c["name"],
                    c.get("arguments", {}),
                    confirmed=True,
                    allowed_roots=allowed_roots,
                    cancel_token=token,
                    task_type=(task_profile or {}).get("task_type"),
                    publish_authorized=_publish_authorized(ctx),
                    upload_task=_upload_task(ctx),
                    # The same task as the calls around it: its moves undo with them, and
                    # a yes to a bulk pause is remembered for the rest of the task.
                    task_id=str((task_profile or {}).get("task_id") or ""),
                )
            metrics.tool_latency_ms += sw.total_ms()
            metrics.tool_calls += 1
            spec = registry.get(c["name"])
            _trace(
                steps,
                progress.phase_for_domain(spec.domain if spec else "general"),
                c["name"],
                result,
            )
            _track_context(ctx, result, c["name"])
            _track_publish(ctx, conversation_id, c["name"], result)
            _track_artifacts(ctx, conversation_id, c["name"], result)
            provenance.note(ctx, c["name"], result)
            link_places.note(ctx, c["name"], c.get("arguments") or {}, result)
            _note_account_check(ctx, c["name"], result)
            _note_security_challenge(ctx, c["name"], result)
            work_notes.note_call(ctx, c["name"], c.get("arguments", {}), result)
            _log_tool_result(c["name"], result)
            answered[index] = _outcome(result, pending_tool_calls[index])
        _answer_every_call(provider, messages, pending_tool_calls, answered, "")
        # The yes covered the calls it was shown. Past them, publishing is authorized
        # only if the owner said so for the whole task (external_action_policy); a
        # second commit later in the same run asks again.
        ctx.setdefault("publish", {})["publish_authorized"] = bool(
            (task_profile or {}).get("publish_authorized")
            and not cancellation.publish_revoked(conversation_id))
        if approved_upload is not None and not cancellation.publish_revoked(conversation_id):
            # The yes to the upload question covered publishing that upload.
            ctx["publish"]["publish_authorized"] = True
        from app.social import composer_workflow

        with composer_workflow.active((task_profile or {}).get("composer_workflow")):
            result = _drive(
                provider,
                messages,
                schemas,
                conversation_id,
                max_steps,
                allowed_roots,
                steps,
                t0,
                ctx,
                emitter=emitter,
                metrics=metrics,
                task_profile=task_profile,
                # A resumed confirmation carries on from work already under way; the
                # gathering cap belongs to a fresh turn, and the original wording is not
                # in scope here. Not guessing it.
                wants_deliverable=False,
            )
        # What ran after the yes is the job's tools as well, and its end is when the
        # job ended: 「下一步」 after a page job that asked once carried nothing.
        from app.agent import tool_selection

        tool_selection.remember_used(
            conversation_id, [st.get("tool") for st in (result.get("steps") or [])])
        return result
    except Exception:
        cancellation.finish(conversation_id, failed=True)
        raise
    finally:
        if cancellation.active() == conversation_id:
            cancellation.set_active(None)
            _release_browser(conversation_id)


_SAYS_ACCOUNT_UNCONFIRMED_RE = re.compile(r"(沒有|沒能|無法|不能|還沒|未)(確認|確定|核對).{0,8}(帳號|身分|帳戶)|"
                                          r"(帳號|身分|帳戶).{0,8}(沒有|沒能|無法|不能|還沒|未)(確認|確定|核對)")
_PLATFORM_SHOWN = {"facebook": "Facebook", "threads": "Threads", "instagram": "Instagram"}


def _account_unconfirmed_line(ctx: dict) -> str:
    where = _PLATFORM_SHOWN.get(str(ctx.get("account_unconfirmed") or ""), "平台")
    return f"{where} 已登入，但尚未確認帳號身分。"


def _account_unconfirmed_note(ctx: dict) -> str:
    return ("（" + _account_unconfirmed_line(ctx) + "頁面上看不出現在登入的是哪個帳號，所以上面讀到的內容"
            "沒有記成你的資料；要確認，請跟我說「我的 Facebook 帳號是○○」。）")


# A reply that says the signed-in account IS the owner's: 「已登入你的個人 Facebook 帳號」 was
# written while the account had not been confirmed at all (live run, 2026-12-04).
_CLAIMS_OWNERS_ACCOUNT_RE = re.compile(
    r"(?:已登入|登入的是|登入了|就是|確認是|確定是)[^。\n，,]{0,6}你的[^。\n]{0,16}帳號|"
    r"你的(?:個人)?\s*(?:Facebook|FB|臉書|Threads|Instagram|IG)\s*帳號(?:已|正在)?登入", re.I)
_ACCOUNT_NUDGE = ("內部執行規則（不要回覆或提到這段文字，直接給使用者最後的回答）：這個平台的帳號身分還沒有確認"
                  "（頁面上沒有寫出登入的是誰；「你的個人檔案」和大頭貼都不算）。不要說登入的是使用者的帳號。"
                  "請明確寫「已登入，但尚未確認帳號身分」，其他內容照實回報。")


_CHALLENGE_ERRORS = ("security_challenge", "verification_code_entry_refused")


def _note_security_challenge(ctx: dict, name: str, result) -> None:
    """A page asked the account holder for a security verification (an SMS / e-mail code, an
    authenticator, a security check), or a typing call met a verification-code field: the turn
    ENDS here with that said (2026-12-07). No further step, no further model round - nothing
    is typed, pasted, pressed or resent; the holder verifies on the official page and says
    so before anything on that account goes on."""
    from app.browser import account_challenge

    data = getattr(result, "data", None) or {}
    obstruction = data.get("obstruction") if isinstance(data.get("obstruction"), dict) else {}
    page_after = data.get("page_after") if isinstance(data.get("page_after"), dict) else {}
    after_obstruction = page_after.get("obstruction") if isinstance(page_after.get("obstruction"), dict) else {}
    seen = (getattr(result, "error_type", "") in _CHALLENGE_ERRORS
            or (obstruction or {}).get("reason") == "security_challenge"
            or (after_obstruction or {}).get("reason") in ("security_challenge", "two_factor_required")
            or bool(data.get("security_challenge")))
    if seen and not ctx.get("account_stop"):
        ctx["account_stop"] = account_challenge.MESSAGE
        ctx["security_challenge"] = True


def _note_account_check(ctx: dict, name: str, result) -> None:
    """social_accounts read a list it could not tie to the owner's confirmed account. In a
    turn that must see the account confirmed before acting (making a Page), a check that did
    not say ok ENDS the turn: `ctx["account_stop"]` is the reply (2026-12-05: the check said
    「unknown」 and the model went on to open the creation form and type into it - only the
    live test's own fence stopped it). One exception (owner, 2026-12-06): a check that read the
    account at its own profile and OFFERS it (`offer_confirmation`) leaves the turn waiting on
    the one question - safety asks it when the model calls confirm, and refuses every other
    tool until a check says ok."""
    if name != "social_accounts":
        return
    data = getattr(result, "data", None) or {}
    if getattr(result, "success", False) and data.get("bound_to_profile") is not None:
        ctx.pop("account_offer", None)           # the owner answered the one question: yes
    if getattr(result, "success", False) and "pages_unconfirmed" in data and not data.get("pages"):
        ctx["account_unconfirmed"] = str(data.get("platform") or "facebook")
    account = data.get("account")
    if account is not None and not isinstance(account, dict):
        return                                   # recording a name (action confirm), not a check
    account = account or {}
    from app.agent import turn_context

    status = str(account.get("status") or "")
    offer = str(account.get("offer_confirmation") or "") if status in ("seen", "mismatch") else ""
    if offer:
        # The check read the account at its own profile: the ONE question is safety's, asked
        # when the model calls social_accounts confirm (pushed once if it writes it instead).
        ctx["account_offer"] = {"platform": str(data.get("platform") or "facebook"), "name": offer}
    elif status:
        ctx.pop("account_offer", None)           # checked again: ok, or nothing to offer now
    platform = turn_context.needs_verified_account()
    if not platform or turn_context.account_check(platform) == "ok":
        return
    if not status and getattr(result, "success", False):
        return                                   # not an account check (a single-identity platform)
    if not status and getattr(result, "error_type", "") in ("blocked_by_safety", "needs_confirmation"):
        return                                   # the call never ran
    ctx["account_unconfirmed"] = platform
    if offer:
        # A Page-making turn waits on that question instead of ending; nothing else runs in the
        # meantime (safety refuses every other tool until a check says ok).
        return
    note = str(account.get("note") or "").strip() or _why_not_checked(result)
    ctx["account_stop"] = (note + chr(10) * 2 if note else "") + (
        "建立粉絲專頁要先在畫面上確認登入的是你的帳號，這一步沒有通過，所以這件事先停在這裡："
        "沒有打開建立表單，也沒有填寫或按下任何東西。")


def _why_not_checked(result) -> str:
    msg = str(getattr(result, "error_message", "") or "").strip()
    return ("帳號核對沒有完成：" + msg) if msg else "帳號核對沒有完成。"


def _cancel_envelope(steps, provider, t0, ctx, metrics) -> dict:
    # A turn taken over by what the owner said next (the rest of the sentence, or a new
    # request) did not stop at their word: 「第一個頁面的」 + 「幫我發FB文章」 answered the
    # first half 「我已經停下來了」 (owner's log, 2026-11-05).
    from app.agent import interrupt_controller as _ic

    why = str((cancellation.status(cancellation.active() or "") or {}).get("interrupt") or "")
    # A correction, a limit or a redirect is followed at once by the corrected turn too:
    # 「不是不是，是你之前…」 left 「好的，我已經停下來了…」 saved in the conversation between
    # the sentence and its answer (installed log, 2026-11-10).
    taken_over = (why in (_ic.NEW_TASK, _ic.AMEND, _ic.CORRECT, _ic.CONSTRAIN, _ic.REDIRECT)
                  # The turn that took over has already begun (its record replaced this
                  # one's while a slow tool held this turn): still taken over.
                  or cancellation.newer_turn_started())
    text = ("好，照你剛剛說的接著做。" if taken_over
            else "好的，我已經停下來了，沒有繼續後面的步驟；先前安全完成的部分我保留著。")
    env = _envelope(progress.CANCELLED, text,
                    steps, provider, t0, context_update=ctx, metrics=metrics)
    if taken_over:
        # Not a reply the owner should read: the next turn answers the whole sentence.
        # 「好，照你剛剛說的接著做。」 was saved three times in a row while the owner was
        # still talking (2026-11-05).
        env.setdefault("meta", {})["superseded"] = True
    return env


def _nudge_text(gate: dict, publish_state: dict | None = None) -> str:
    # 「缺少 request_confirmation」 was read as 「ask the owner in words」: a post typed
    # into the composer ended 「還需要你授權我才能正式發布…跟我說一聲」, with no question
    # anyone could answer (2026-10-19). The question comes from pressing the button.
    ask = ("發文的人還沒對這一篇說「可以發」：直接用 browser_commit_action 按發布鈕，"
           "系統會在按下去之前自己跳出確認問使用者一次（他說好才會真的按），"
           "不要用文字叫使用者「授權」或「跟我說一聲」。"
           if gate.get("next_action") == "request_confirmation" else "")
    # The button is already known: say exactly which call presses it.
    primary = next((c for c in (publish_state or {}).get("commit_candidates") or [] if c.get("primary")), None)
    if (primary and gate.get("next_action") in ("request_confirmation", "publish")
            and (publish_state or {}).get("content_in_editor")):
        ask += (f"文章已經在發文框裡，發布鈕是「{primary.get('name')}」：下一步就呼叫 "
                f"browser_commit_action(target_ref=\"{primary.get('ref')}\")。還沒按之前不可以說已發佈。")
    return ask + (
        f"發布任務還沒完成（目前缺少：{gate.get('next_action')}）。"
        "請不要給出最終回覆說『已完成』或用未來式說『稍後／會繼續處理』。"
        "請依序確認目前發布介面的階段（必要時 browser_snapshot / browser_inspect_dialogs），"
        "用 browser_find_primary_commit_action 找出真正的發布按鈕，"
        "處理可能的『下一步／繼續』或二次確認，再用 browser_commit_action 送出並驗證真實結果。"
        "把內容複製到剪貼簿不算完成，也不要叫使用者自己貼上或自己按發佈；"
        "若已送出但還沒看到成功證據，先重新觀察驗證，不要在無法確認的情況下重複發布。"
        "若已授權發布就不要再問一次；只有所有合理方法都失敗，才誠實說明卡在哪、文章已保留。"
    )


_WRAPUP_DIRECTIVE = (
    "（系統提示）這次任務到達處理上限或偵測到重複卡關，現在要收尾。"
    "請用你自己的話、一到兩句、自然且具體地說明：目前真實進度、實際卡在哪、以及真正可行的下一步"
    "（例如改用我已登入的瀏覽器、改從目前頁面直接搜尋、換一個可信來源、重新確認地點）。"
    "不要用固定句型（例如『我換個方式』『我先停下來』），不要提到工具名稱、步數、元素數量等技術細節，"
    "也不要假裝完成。"
    # A stopped Google Form ended 「建議您直接…手動填上標題並新增…欄位」 (2026-10-16): the
    # people 小言 is for cannot do that part themselves.
    "下一步要是你可以做的事（例如『要我再試一次嗎』），不要教使用者自己點、自己輸入、自己新增；"
    "只有登入、付款、驗證碼這類只有他本人能做的才交給他。"
)


_PARTIAL_DEADLINE_S = 20.0
_PARTIAL_DIRECTIVE = (
    "時間到了，不能再查。用你現在手上已經查到的資料，直接給出你現在能給的答案，"
    "並說清楚哪一部分還沒查完。不要捏造你沒看到的數字，也不要說你會繼續處理。"
)


def _partial_wrapup(provider: BaseAgentProvider, messages: list[dict], steps: list[dict],
                    emitter: Emitter, metrics: TaskMetrics, token, *,
                    schemas: list[dict] | None = None) -> str:
    """One bounded call for the answer the gathered data already supports.

    Deliberately short-deadlined and tool-free: the turn is already over time, so
    this either lands quickly or the caller falls back to the honest 「too slow」
    message. Never a promise to continue - the loop has stopped.

    The tools stay DECLARED (a history holding tool calls without them is rejected
    by Anthropic) while the request forbids calling them.
    """
    if not any(s.get("verified") or s.get("executed") for s in steps):
        return ""
    try:
        provider.append_user_nudge(messages, _PARTIAL_DIRECTIVE)
        resp = _generate_with_heartbeat(
            provider, messages, list(schemas or []), emitter or progress_bus.NULL_EMITTER,
            metrics, cancel_token=token,
            timeout_s=_PARTIAL_DEADLINE_S,
            hard_deadline_at=time.monotonic() + _PARTIAL_DEADLINE_S,
            forbid_tool_calls=True)
        text = (resp.text or "").strip()
        return (text + _TRUNCATED_NOTICE) if (text and getattr(resp, "is_incomplete", False)) \
            else text
    except Exception:  # noqa: BLE001 - the honest failure message is the fallback
        return ""


# Steps that only look at the screen. They are how the work was done, not what it found.
_PLUMBING_READS = frozenset({"desktop_snapshot", "desktop_list_windows", "desktop_get_active_window",
                             "desktop_screenshot", "browser_snapshot", "browser_get_url"})


def _stopped_at_step_limit(steps: list[dict]) -> str:
    """The reply when the step budget ran out and the model gave no wrap-up.

    It used to be one fixed sentence. 「電腦沒聲音」 spent its budget trying to unmute
    after system_check had already found the machine muted, and the reply said only
    that there had been more steps than expected - the one thing learned was lost.
    What verified reads found is said, in their own words.
    """
    from app.agent import safety

    found: list[str] = []
    for step in steps:
        tool = step.get("tool")
        if not (step.get("success") and step.get("verified")) or tool in _PLUMBING_READS:
            continue
        if safety._TOOL_ACTION.get(tool) != "read":
            continue
        text = str(step.get("summary") or "").strip()
        if text and text not in found:
            found.append(text)
    # What was DONE is said too. Sorting 12 files spent the budget on the moves
    # themselves, and the reply reported only the folder listing and asked where to
    # carry on - the work had all been done, and the user was told it had not.
    done: dict[str, int] = {}
    for step in steps:
        tool = str(step.get("tool") or "")
        if step.get("success") and safety._TOOL_ACTION.get(tool) not in (None, "read"):
            done[tool] = done.get(tool, 0) + 1
    did = [(_DONE_WORDS.get(tool) or "完成了 {n} 個動作").format(n=n) for tool, n in done.items()]
    lead = "這次的步驟比預期多，我先停在這裡，沒有假裝完成。"
    if did:
        lead += "已經做好的：" + "、".join(did) + "。"
    if found:
        lead += "目前查到的是：" + " ".join(found[:3])
    return lead + "接下來想從哪裡繼續再跟我說。"


_DONE_WORDS = {
    "file_move": "移動了 {n} 個檔案", "file_move_many": "搬了 {n} 批檔案", "file_rename": "改名了 {n} 個檔案",
    "file_copy": "複製了 {n} 個檔案", "file_create_directory": "建立了 {n} 個資料夾",
    "file_write": "寫了 {n} 個檔案", "file_move_to_recycle_bin": "把 {n} 個項目移到資源回收筒",
    "create_document": "做了 {n} 份 Word", "create_spreadsheet": "做了 {n} 份 Excel",
    "create_presentation": "做了 {n} 份簡報", "document_edit": "修改了 {n} 次文件",
    "spreadsheet_analyze": "分析了 {n} 份表格",
}


def _model_tier(provider) -> str:
    """'reasoning' when this turn is answered by the slow, deliberate model."""
    from app.agent import model_router

    name = str(getattr(provider, "name", "") or "")
    model = str(getattr(provider, "model", "") or "")
    return "reasoning" if model_router.is_reasoning_model(name, model) else ""


def _blocked_wrapup(ctx: dict) -> str:
    """When every step was refused by the white wall, its reason IS the answer."""
    reasons = (ctx or {}).get("blocked_reasons") or []
    return reasons[0] if reasons else ""


_WRAPUP_DEADLINE_S = 20.0


def _final_wrapup(provider: BaseAgentProvider, messages: list[dict], hint: str, *,
                  schemas: list[dict] | None = None, emitter: Emitter | None = None,
                  metrics: TaskMetrics | None = None, token=None) -> str:
    """Ask the model for ONE short, situational wrap-up instead of a canned failure
    template (人格 §九 / 本輪 §一,§九,§十). Returns '' on any error so the caller
    uses a minimal honest fallback.

    Runs through the same bounded, per-request-cancellable call as every round. It
    used to call provider.generate directly, which inherited the cancel event the
    previous round had left set: the request was sent, cancelled on its first line,
    and every wrap-up fell back to canned text. Tools stay declared for a history
    that holds tool calls, but the request forbids calling them."""
    try:
        provider.append_user_nudge(messages, _WRAPUP_DIRECTIVE + f"（情況：{hint}）")
        resp = _generate_with_heartbeat(
            provider, messages, list(schemas or []), emitter or progress_bus.NULL_EMITTER,
            metrics, cancel_token=token, timeout_s=_WRAPUP_DEADLINE_S,
            hard_deadline_at=time.monotonic() + _WRAPUP_DEADLINE_S,
            forbid_tool_calls=True)
        text = (resp.text or "").strip()
        return (text + _TRUNCATED_NOTICE) if (text and resp.is_incomplete) else text
    except Exception:  # noqa: BLE001
        return ""


def _drive(provider: BaseAgentProvider, messages: list[dict], schemas: list[dict],
           conversation_id: str, max_steps: int, allowed_roots: list[str] | None,
           steps: list[dict], t0: float, ctx: dict | None = None, *,
           emitter: Emitter | None = None, metrics: TaskMetrics | None = None,
           task_profile: dict | None = None,
           wants_deliverable: bool = False, quick_question: bool = False,
           all_schemas: list[dict] | None = None, simple_lookup: bool = False) -> dict:
    # A quick question paces web searching like a deliverable does; browser tools are
    # left alone there, since driving a page legitimately takes many reads.
    paced_tools = (_GATHERING_TOOLS_FOR_DELIVERABLE if wants_deliverable
                   else _GATHERING_TOOLS if quick_question else ())
    seen_signatures: dict[str, int] = {}
    # The screens seen this turn and what was done from each: coming back to one after acting,
    # and doing the same thing there again, is a circle (app.agent.recovery).
    situation = recovery.Tracker()
    # the same call again with nothing else done in between (a key pressed between edits is not a loop)
    repeats_since_progress: dict[str, int] = {}
    verified_signatures: set[str] = set()
    # The signatures held because their input went out and the result was not confirmed -
    # the page changed, or it is uncertain (typing stopped part way, unreadable): repeated,
    # they are not sent again (a press is `verified` only when application-confirmed since
    # 2026-11-30). sig -> the state that held it.
    unconfirmed_signatures: dict[str, str] = {}
    ctx = ctx if ctx is not None else {}
    # Attached before the first round, not inside it: a turn that fails early -
    # provider unavailable, cancelled - is exactly when the person wants to see
    # which step it stopped on, and there the loop never reaches a round at all.
    _initial_plan = task_graph.public_steps((task_profile or {}).get("task_graph") or {})
    if _initial_plan:
        ctx["task_plan"] = _initial_plan
    emitter = emitter or progress_bus.NULL_EMITTER
    metrics = metrics or TaskMetrics()
    publish_nudges = 0
    composer_nudges = 0                # the Page composer workflow's end check (composer_workflow)
    commit_nudges = 0                  # the press-the-button stage has its own budget
    gather_nudges = 0
    fresh_nudges = 0
    graph_nudges = 0
    promise_nudges = 0
    memory_nudges = 0
    file_nudges = 0
    switch_nudges = 0
    close_nudges = 0
    link_nudges = 0
    account_nudges = 0
    wrong_links: list = []
    handback_nudges = 0
    approve_nudges = 0
    confirm_nudges = 0
    send_nudges = 0
    items_nudges = 0
    # what this turn typed (never carried to the next; a resume starts from what the
    # paused part had typed)
    typed_texts: list[str] = list((ctx or {}).pop("typed_before", None) or [])
    chosen_texts: list[str] = []          # what this turn picked in lists (browser_select_option)
    items_missing_before: int | None = None
    from app.agent import user_memory as _user_memory

    memory_before = _user_memory.fingerprint()
    token = CancelToken(conversation_id)
    truncated_call_nudges = 0

    def _wrapup(hint: str) -> str:
        return _final_wrapup(provider, messages, hint, schemas=schemas, emitter=emitter,
                             metrics=metrics, token=token)
    # Execution budget (架構收斂 §三): single budget for round / source-failure /
    # dead-source tracking, surfaced in 查看執行過程. max_llm_rounds is aligned to
    # max_steps so it never cuts a task shorter than today (no regression); it adds
    # an honest stop once too many sources fail. Local (not in ctx) so the budget
    # object never leaks into the serialized context_update.
    _budget = execution_budget.ExecutionBudget()
    _budget.max_llm_rounds = max_steps
    # One ceiling for the whole turn, set once here rather than per provider call.
    turn_started = time.monotonic()
    turn_hard_deadline = turn_started + PROVIDER_HARD_LIMIT_S

    def _ret(env: dict) -> dict:
        # What was read is for this turn's checks only: never carried out in the envelope.
        ctx.pop("_provenance_sources", None)
        # Unfinished work keeps where it got stuck, so the next try goes another way.
        # Not a stop, not a question waiting for the owner, not a booked run.
        if (env.get("status") in (progress.PARTIAL, progress.FAILED) and not env.get("confirmation")
                and not token.is_cancelled() and _operated_something(steps)
                and not _routine_run()):
            try:
                work_notes.remember_setback(turn_context.owner_text(), ctx.get("_work_log") or [],
                                            ended=str((env.get("meta") or {}).get("reason") or ""),
                                            rounds=metrics.llm_rounds)
            except Exception:  # noqa: BLE001 - never break a turn over a note
                pass
        cancellation.finish(
            conversation_id,
            failed=env.get("status") == progress.FAILED,
            generation=token.generation,
        )
        return env

    _progress_msg: dict | None = None      # the line we injected last round
    round_limit = max_steps
    round_i = -1
    stall_retries = 0                      # a stalled round goes on to another model

    def _can_extend() -> bool:
        return (round_limit < max_steps + STEP_EXTENSION_MAX and _keeps_making_progress(steps)
                and time.monotonic() < turn_hard_deadline - 30)

    def _more_rounds() -> bool:
        # A gate may send the model back only when another round can follow: one left
        # in this budget, or the budget is about to grow (a hand-back on the 24th round
        # of a form still being filled went out unchecked, 2026-10-15).
        return round_i < round_limit - 1 or _can_extend()

    while True:
        round_i += 1
        # Time follows progress too: while the work keeps moving, a deadline about to
        # pass is moved out; a turn that stalls keeps the one it has.
        if (time.monotonic() > turn_hard_deadline - 60 and _keeps_making_progress(steps)
                and turn_hard_deadline < turn_started + PROVIDER_HARD_LIMIT_S + TURN_TIME_EXTENSION_MAX_S):
            turn_hard_deadline = min(turn_started + PROVIDER_HARD_LIMIT_S + TURN_TIME_EXTENSION_MAX_S,
                                     time.monotonic() + 90)
        if round_i >= round_limit:
            # A long job that keeps moving gets more rounds (a six-question Google Form
            # used all 16 one click or keystroke at a time and stopped half done,
            # 2026-10-15); one that stalls stops here as before. The turn's time limit
            # still holds.
            if _can_extend():
                round_limit = min(round_limit + STEP_EXTENSION, max_steps + STEP_EXTENSION_MAX)
                _budget.max_llm_rounds = round_limit
            else:
                break
        # The graph tracked every step and the model saw none of it, so it had no
        # way to know it was two steps into a three-step job - which is how a run
        # ended with the question typed into ChatGPT and never sent. Refreshed each
        # round because a note written once, before the first tool ran, can only
        # ever say 'step 1'.
        # The same plan the model reads, for the person to see in 查看執行過程.
        _plan = task_graph.public_steps((task_profile or {}).get("task_graph") or {})
        if _plan:
            ctx["task_plan"] = _plan
        _progress = task_graph.progress_note((task_profile or {}).get("task_graph") or {})
        if _progress:
            _progress_msg = _with_progress(provider, messages, _progress, _progress_msg)

        # Cancellation (§6): stop cleanly between rounds; keep safe progress.
        if cancellation.is_cancelled(conversation_id):
            emitter.emit(progress_bus.CANCELLED)
            return _ret(_cancel_envelope(steps, provider, t0, ctx, metrics))
        if ctx.get("account_stop"):
            # Set by a check that ran outside this round (a confirmed call resumed).
            emitter.emit(progress_bus.FAILED)
            return _ret(_envelope(progress.PARTIAL, str(ctx["account_stop"]), steps, provider, t0,
                                  context_update=ctx, metrics=metrics))

        if metrics.time_to_ack_ms is None:
            metrics.time_to_ack_ms = int((time.monotonic() - t0) * 1000)
        if round_i > 0 and steps and all(s.get("success") for s in steps[-3:]):
            # The last steps worked: the model is reading results, not changing course.
            # 「正在依目前狀況調整做法」 after a finished video read like a failure.
            emitter.emit(progress_bus.REPLANNING, message="這一步完成了，我正在看結果、決定下一步。")
        else:
            emitter.emit(progress_bus.REPLANNING if round_i > 0 and steps else progress_bus.PLANNING)
        sw = Stopwatch()
        try:
            metrics.mark("provider_started_ms")
            # After a stall the round has already waited once: the model it stepped to is
            # given the task's own window, not the reasoning model's longer one. On a free
            # key the walk landed on gemini-3.8-flash (503), went on inside the provider to
            # 3.6-flash and that model held the round 57 s under 3.8-flash's 45 s window
            # (benchmark, 2026-11-07).
            provider_timeout = latency_policy.provider_timeout_s(
                task_profile, model_tier="" if stall_retries else _model_tier(provider))
            if _writes_a_film(schemas):
                # The film tools are on hand (「要」 answering 「要存 CapCut 專案嗎？」 is not
                # itself a film request): a film's whole cut arrives in one function call.
                provider_timeout = max(provider_timeout, latency_policy.LONG_WRITING_TIMEOUT_S)
            # A long page job does not carry every page it ever read (context_compaction):
            # only the newest reads can be acted on; the older ones become one line each.
            try:
                from app.agent import context_compaction

                context_compaction.stub_old_page_reads(messages)
            except Exception:  # noqa: BLE001 - the full history still works
                logger.exception("old page reads were not compacted")
            try:
                # The page sent back with the last action's result is, from this round
                # on, the read the model saw (its refs are what the next calls mean).
                from app.tools import browser as _browser_tools

                _browser_tools.new_model_round()
            except Exception:  # noqa: BLE001
                pass
            resp: ProviderResponse = _generate_with_heartbeat(
                provider, messages, schemas, emitter, metrics,
                cancel_token=token, timeout_s=provider_timeout,
                hard_deadline_at=turn_hard_deadline,
                may_say_early=(_early_speech_check(steps, task_profile, memory_before) if steps
                               else _first_round_speech_check(task_profile, memory_before)))
        except CancelledError:
            metrics.provider_latency_ms += sw.total_ms()
            emitter.emit(progress_bus.CANCELLED)
            return _ret(_cancel_envelope(steps, provider, t0, ctx, metrics))
        except Exception as e:  # noqa: BLE001 — a model timeout must fail honestly, not hang
            metrics.provider_latency_ms += sw.total_ms()
            # Said in the log, every time: 「想太久」 on another person's free key could not be
            # told apart from a connection that never opened (2026-10-29).
            logger.warning("provider call failed: %s: %s (model=%s round=%d waited=%.1fs)",
                           type(e).__name__, str(e)[:300], getattr(provider, "model", ""), round_i,
                           sw.total_ms() / 1000.0)
            if request_limit_reached(e):
                # A limit on this run's model use, not a provider that cannot be reached:
                # said as the limit, the work done kept, and nothing offered or retried.
                emitter.emit(progress_bus.FAILED)
                done_some = any(s.get("success") for s in steps)
                return _ret(_envelope(progress.PARTIAL if done_some else progress.FAILED,
                                      _kept_when_limit_reached(steps, e), steps, provider, t0,
                                      context_update=ctx, metrics=metrics))
            if _allowance_ran_out(e) and any(s.get("success") for s in steps):
                # The free allowance ran out partway, after real work was done (a film
                # cut and saved). The router would have answered only 「今天的額度用完
                # 了」 and the person never learned the film was there (2026-11-02:
                # 「他想剪另一部，小言就罷工」). The model cannot be asked again, so the
                # steps say what was done; the files ride the context as usual.
                emitter.emit(progress_bus.FAILED)
                return _ret(_envelope(progress.PARTIAL, _kept_when_allowance_ran_out(steps, e), steps,
                                      provider, t0, context_update=ctx, metrics=metrics))
            # Another model is tried first: the busy answer below ended a turn after ONE
            # read timeout while two more models were left (free key, 2026-11-07).
            # Not once the reply's first sentence has gone to the voice: asked again on
            # another model, the owner hears the opening twice, in different words
            # (review, 2026-11-11).
            may_step_aside = (_nothing_came_back(e) and stall_retries < MAX_STALL_RETRIES
                              and not getattr(e, "said_early", False)
                              and time.monotonic() < turn_hard_deadline - 30
                              and hasattr(provider, "step_aside_from_a_stalled_model"))
            ready = _answer_in_hand(steps, simple_lookup)
            if ready and (_brain_was_busy(e) or _nothing_came_back(e)) and not may_step_aside:
                # The answer was already in hand: it is the reply, not 「Google 太忙」.
                emitter.emit(progress_bus.COMPLETED, message=ready)
                return _ret(_envelope(progress.DONE, ready, steps, provider, t0,
                                      context_update=ctx, metrics=metrics))
            if _brain_was_busy(e) and not may_step_aside and any(
                    s.get("success") for s in steps if s.get("tool") not in _PLUMBING_READS):
                emitter.emit(progress_bus.FAILED)
                return _ret(_envelope(progress.PARTIAL, _kept_when_brain_was_busy(steps), steps,
                                      provider, t0, context_update=ctx, metrics=metrics))
            if _never_connected(e):
                emitter.emit(progress_bus.FAILED)
                partial = _partial_wrapup(provider, messages, steps, emitter, metrics,
                                          token, schemas=schemas) if steps else ""
                if partial:
                    return _ret(_envelope(progress.PARTIAL, partial, steps, provider, t0,
                                          context_update=ctx, metrics=metrics))
                return _ret(_envelope(
                    progress.FAILED,
                    "這次連不上 Google 的 AI 服務（連線沒有建立起來），不是想太久。可能是網路不穩，"
                    "或防毒軟體、公司網路擋住了加密連線；過一下再說一次，還是不行的話可以先暫停防毒的「網頁加密掃描」。",
                    steps, provider, t0, context_update=ctx, metrics=metrics))
            if may_step_aside:
                # Nothing came back from this model: on a free key Google held gemini-3.8-flash
                # requests 19-90 s and then said 503 「high demand」 while other free models
                # answered in 1-4 s (2026-10-29). The same round goes once to another model.
                # More than once: on another computer's free key both 3.8-flash and
                # 3.7-flash held the round (45 s, 20 s) and the turn said 「想太久」
                # while 3-flash-preview answered the same minute (2026-11-02).
                stall_retries += 1
                switched = provider.step_aside_from_a_stalled_model()
                if switched:
                    logger.warning("model stalled, round %d retried on %s", round_i, switched)
                    emitter.emit(progress_bus.REPLANNING, message="這個 AI 模型現在太忙，我換一個模型接著做。")
                    round_i -= 1
                    continue
            elif (_nothing_came_back(e)
                    and hasattr(provider, "step_aside_from_a_stalled_model")):
                # Not retried this time, but the next turn must not start on the same model:
                # the last one to stall was never marked, and the next turn began on it and
                # waited 71 s (free key, 2026-10-29).
                try:
                    provider.step_aside_from_a_stalled_model()
                except Exception:  # noqa: BLE001 - bookkeeping must not hide the failure
                    pass
            if _is_timeout_error(e):
                emitter.emit(progress_bus.FAILED)
                # Which of the two happened matters to the person reading it. A stall
                # is 「nothing came back」 and retrying is sensible. Hitting the overall
                # ceiling while text was still arriving means the answer was long, and
                # telling them to shorten the QUESTION is the wrong diagnosis — it was
                # the reply that ran long, which is what this whole change was about.
                if "exceeded hard limit" in str(e):
                    friendly = ("這題的回答比較長，寫到一半就碰到我單次回覆的時間上限了。"
                                "你可以說「繼續」讓我接著寫，或把範圍縮小一點，我就答得完。")
                else:
                    friendly = ("抱歉，我這次想太久、超過時間了，先停在這——不是當掉，是這個回應太慢。"
                                "你可以再說一次，或把問題講短一點，我會比較快。")
                # Work already done must not be thrown away. A live research turn spent
                # 57 seconds, ran five searches that DID find the right data, hit the
                # ceiling and answered 「我想太久」 - so the person got nothing from a
                # minute of work. If any tool has produced something, ask for a short
                # wrap-up from what is already in hand, under a tight deadline of its
                # own; the honest message above stands if that also fails.
                partial = _partial_wrapup(provider, messages, steps, emitter, metrics,
                                          token, schemas=schemas) if steps else ""
                if partial:
                    return _ret(_envelope(progress.PARTIAL, partial, steps, provider, t0,
                                          context_update=ctx, metrics=metrics))
                return _ret(_envelope(progress.FAILED, friendly, steps, provider, t0,
                                      context_update=ctx, metrics=metrics))
            raise
        metrics.provider_latency_ms += sw.total_ms()
        if resp.text:
            metrics.mark("provider_first_token_ms")
        metrics.llm_rounds += 1
        metrics.add_usage(resp.usage)
        # Token counts came back on every response and were dropped when the turn
        # ended, so 小言 could not answer 「我這個月花了多少」 about its own spending.
        # Counts only - no prompt, no reply, no key.
        api_usage.record(getattr(provider, "name", ""),
                         getattr(provider, "model", "") or "", resp.usage)
        _budget.record_round()
        ctx["execution_budget"] = _budget.to_dict()       # surfaced in 查看執行過程
        # A stop that came while the model was answering (the request was already out and
        # is counted above): nothing it asked for is run and its words are not the reply
        # (P0, 2026-12-04).
        if cancellation.is_cancelled(conversation_id) or token.is_cancelled():
            emitter.emit(progress_bus.CANCELLED)
            return _ret(_cancel_envelope(steps, provider, t0, ctx, metrics))
        provider.append_assistant(messages, resp)

        if not resp.has_tool_calls:
            emitter.emit(progress_bus.RESPONDING)
            # Never present a truncated half-sentence as a finished answer: if the model
            # turn ended on a token limit / abnormal finish (e.g. Gemini thinking ate the
            # output budget → MAX_TOKENS), mark it honestly so the user can ask 小言 to
            # continue, instead of silently showing 「…需要」 mid-word.
            body = resp.text.strip()
            if not steps and (task_profile or {}).get("maybe_aside"):
                from app.agent import addressed as _addressed

                if _addressed.is_aside_mark(body):
                    # The model read this sentence as said to someone else (the owner on
                    # the phone): the turn ends here. No gate sends it back, nothing is
                    # previewed or spoken; the router makes it the quiet reply.
                    return _ret(_envelope(progress.DONE, _addressed.ASIDE_MARK, steps, provider, t0,
                                          context_update=ctx, metrics=metrics))
            if body:
                metrics.mark("response_first_text_ms")
            if resp.is_incomplete:
                friendly = (body + _TRUNCATED_NOTICE) if body else _TRUNCATED_EMPTY
            else:
                friendly = body or _reply_from_steps(steps)
            failed = _unrecovered_failure(steps)
            blocked_only = (steps and not any(s.get("success") for s in steps)
                            and ctx.get("blocked_reasons"))
            if blocked_only and not body:
                friendly = ctx["blocked_reasons"][0]
            from app.social import composer_workflow as _composer_workflow

            _asks_first = (not any(str(t).strip() for t in typed_texts or [])
                           and body.rstrip().endswith(("？", "?")))
            if _composer_workflow.current() and not _asks_first and not _asks_what_to_post(body, typed_texts):
                # The first Facebook Page workflow ends only on what the screen shows: the
                # composer open, the requested Page as the poster, the post in it - read
                # again now, with nothing pressed. The reply says that, and that 「發佈」 is
                # the owner's.
                check = _composer_workflow.finish_check(typed_texts)
                ctx["composer_check"] = check
                if (not check["verified"] and composer_nudges < 1 and _more_rounds()
                        and not {"page_not_named", "wrong_identity"} & set(check["reasons"])):
                    composer_nudges += 1
                    metrics.nudge("composer")
                    provider.append_user_nudge(messages, _composer_workflow.NUDGE.format(
                        why=_composer_workflow.reasons_text(check)))
                    emitter.emit(progress_bus.REPLANNING)
                    continue
                msg = _composer_workflow.report(check, typed_texts)
                status = progress.DONE if check["verified"] else progress.PARTIAL
                emitter.emit(progress_bus.COMPLETED if check["verified"] else progress_bus.FAILED, message=msg)
                return _ret(_envelope(status, msg, steps, provider, t0, context_update=ctx, metrics=metrics))
            # Completion gate (§13): a publish task may NOT end with an early or
            # future-tense 'done' while the publication is unverified. Keep going
            # if there is still budget; otherwise narrate honestly (尚未完成).
            if _is_publish_task(task_profile):
                gate = _publish_gate(ctx, task_profile)
                if not gate.get("goal_completed"):
                    login_wall = bool((ctx.get("publish") or {}).get("login_required")
                                      or (ctx.get("publish") or {}).get("secondary_needs_user"))
                    # Filling the box and pressing 發佈 are counted apart: a post typed
                    # in on the second nudge had none left for the press, and the turn
                    # ended with the model saying 「已成功發佈」 over an unpressed button.
                    at_commit = gate.get("next_action") in ("request_confirmation", "publish")
                    budget_left = (commit_nudges < MAX_COMMIT_NUDGES if at_commit
                                   else publish_nudges < MAX_PUBLISH_NUDGES)
                    signin_wall = bool((ctx.get("publish") or {}).get("login_required"))
                    if _asks_what_to_post(body, typed_texts):
                        # 「幫我去FB發文」 names no topic. The model asked what to write and
                        # the stall line 「內容還沒完整放進發文框，我先把它準備好」 replaced the
                        # question (owner's log, 2026-11-05): nothing had been written.
                        emitter.emit(progress_bus.WAITING_CLARIFICATION, message=body)
                        return _ret(_envelope(progress.PARTIAL, body, steps, provider, t0,
                                              context_update=ctx, metrics=metrics))
                    if (signin_wall and not ctx.get("_signin_waited") and _more_rounds()
                            and any(s.get("name") == "browser_wait_for_signin" for s in schemas)):
                        # A sign-in wall is the owner's to pass, not the end of the job:
                        # wait for them and carry on (it used to stop with 「登入後跟我說」).
                        ctx["_signin_waited"] = True
                        metrics.nudge("signin")
                        provider.append_user_nudge(messages, _SIGNIN_NUDGE)
                        emitter.emit(progress_bus.REPLANNING)
                        continue
                    if not login_wall and budget_left and _more_rounds():
                        if at_commit:
                            commit_nudges += 1
                        else:
                            publish_nudges += 1
                        metrics.nudge("publish")
                        provider.append_user_nudge(messages, _nudge_text(gate, ctx.get("publish")))
                        emitter.emit(progress_bus.REPLANNING)
                        continue
                    # What was written is shown, whatever stopped it (a sign-in wall,
                    # a question still to answer, a field not filled).
                    msg = _with_written_post(_publish_stall_message(gate, ctx.get("publish")),
                                             body, typed_texts)
                    emitter.emit(progress_bus.FAILED, message=msg)
                    return _ret(_envelope(progress.PARTIAL, msg, steps, provider, t0,
                                          context_update=ctx, metrics=metrics))
            graph = (task_profile or {}).get("task_graph") or {}
            if graph and not _is_publish_task(task_profile):
                graph_gate = task_graph.completion_decision(graph)
                if not graph_gate["completed"]:
                    if (not graph_gate.get("stop") and graph_nudges < 2
                            and _more_rounds()):
                        graph_nudges += 1
                        metrics.nudge("graph")
                        provider.append_user_nudge(
                            messages,
                            "任務尚未通過步驟驗證。請依 next_action 改變策略，"
                            "不可重複相同工具參數，也不可宣稱完成："
                            + json.dumps(graph_gate, ensure_ascii=False),
                        )
                        emitter.emit(progress_bus.REPLANNING)
                        continue
                    # Until now this path could not run - the loop's graph was
                    # always empty - so it still carried a canned line: 「任務尚未
                    # 完成，已停在未通過驗證的步驟。」. That is the engineer-facing
                    # phrasing this project replaced everywhere else. Say which step,
                    # in the user's terms, and let the model write the sentence.
                    stuck = task_graph.current(graph) or {}
                    where = task_graph.step_label(stuck)
                    hint = "停在「" + where + "」這一步，還沒有驗證到它真的完成"
                    if graph_gate.get("failure_reason"):
                        hint += "（" + str(graph_gate["failure_reason"]) + "）"
                    msg = _wrapup(hint) or (
                        "我停在「" + where + "」這一步，還沒真的完成，所以不能說好了。")
                    emitter.emit(progress_bus.FAILED, message=msg)
                    return _ret(_envelope(
                        progress.PARTIAL, msg, steps, provider, t0,
                        context_update={**ctx, "task_graph_gate": graph_gate},
                        metrics=metrics,
                    ))
            # Freshness gate (§即時資訊): a Tier-A volatile-fact query must not end on a
            # from-memory answer / 打太極 reply without a real web_search. Nudge a bounded
            # number of times, then fall through to an HONEST answer (never block forever).
            from app.agent import freshness as _freshness
            if (_freshness.should_enforce((task_profile or {}).get("freshness"))
                    and not ctx.get("did_fresh_search")):
                if fresh_nudges < MAX_FRESHNESS_NUDGES and _more_rounds():
                    fresh_nudges += 1
                    metrics.nudge("freshness")
                    provider.append_user_nudge(messages, _FRESHNESS_NUDGE)
                    emitter.emit(progress_bus.REPLANNING)
                    continue
                # nudges exhausted → let the model answer honestly (the directive told it
                # to say 「查不到即時資料」); do NOT fabricate, do NOT loop again.
            # Promise gate: a turn where no tool ran may not end on a promise to do the
            # work. Nudge once; if it still only promises, correct it and do not report
            # it as done. Scoped to zero steps on purpose -- once something has run, the
            # reply is about that, and the other gates own it.
            from app.agent import completion_claim as _claims

            unkept = _only_looked(steps) and _claims.promises_future_work(body)
            if unkept and promise_nudges < MAX_PROMISE_NUDGES and _more_rounds():
                promise_nudges += 1
                metrics.nudge("promise")
                provider.append_user_nudge(messages, _PROMISE_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            if unkept:
                friendly = _claims.correct_unbacked_promise(friendly, acted=False)
            # A making request answered after only looking, with no question asked: 「沒問題，
            # 我可以用資料夾裡的影片幫你剪一支 2 分鐘的精華。」 ended a free-key turn as done
            # with nothing cut and nothing asked (2026-10-29).
            stopped_short = (not unkept and steps and _only_looked(steps) and _asks_to_make(task_profile)
                             and "？" not in body and "?" not in body)
            if stopped_short and promise_nudges < MAX_PROMISE_NUDGES and _more_rounds():
                promise_nudges += 1
                metrics.nudge("stopped_short")
                provider.append_user_nudge(messages, _STOPPED_SHORT_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            # File gate: 「日期改成10月26日」 after a poster was answered 「海報已重新產生並
            # 覆蓋儲存」 with no tool run; the poster on disk still said the 25th. A reply
            # that says a file was made or changed needs a tool that made or changed one
            # in THIS turn. Sent back once to do it; else the router corrects the claim.
            file_unbacked = (_claims.claims_a_local_file(body, steps)
                             and not any(_claims.step_made_a_file(s) for s in steps))
            if file_unbacked and file_nudges < MAX_FILE_NUDGES and _more_rounds():
                file_nudges += 1
                metrics.nudge("file")
                provider.append_user_nudge(messages, _FILE_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            # Switch gate: 「我已經停止語音收音了」 with no voice_switch run - the
            # microphone kept listening for two hours (2026-11-05). Sent back once to
            # press the switch; a reply about it is then backed by the switch itself.
            if (_claims.claims_a_voice_switch(body) and not any(_claims.step_switched_voice(s) for s in steps)
                    and switch_nudges < 1 and _more_rounds()):
                switch_nudges += 1
                metrics.nudge("voice_switch")
                provider.append_user_nudge(messages, _SWITCH_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            # Close gate: 「關掉了。」 with Notepad still open - the closing key had been
            # refused and nothing else closed it (Jarvis benchmark, 2026-11-15).
            if (_claims.claims_closed(body) and not any(_claims.step_closed_something(s) for s in steps)
                    and close_nudges < 1 and _more_rounds()):
                close_nudges += 1
                metrics.nudge("close")
                provider.append_user_nudge(messages, _CLOSE_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            # Link gate: a link given as matching the districts the owner named, whose page
            # (opened this turn) showed another district - 591 links labelled 新店 / 深坑
            # whose own title said 泰山區 (installed log, 2026-12-04). Sent back once to
            # get there through the site's own filters; still wrong, it is said.
            wrong_links = link_places.misplaced(body, turn_context.owner_text(), ctx.get("_pages_seen") or {})
            if wrong_links and link_nudges < 1 and _more_rounds():
                link_nudges += 1
                metrics.nudge("link_place")
                provider.append_user_nudge(messages, link_places.nudge(wrong_links))
                emitter.emit(progress_bus.REPLANNING)
                continue
            # Account gate: the account was not confirmed and the reply says it is the
            # owner's - sent back once to say it as it is.
            if (ctx.get("account_unconfirmed") and account_nudges < 1 and _more_rounds()
                    and _CLAIMS_OWNERS_ACCOUNT_RE.search(body or "")):
                account_nudges += 1
                metrics.nudge("account")
                provider.append_user_nudge(messages, _ACCOUNT_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            # Listed-items gate: the owner named the items (「社區名子、戶別、…、備註」) and
            # this turn typed some of them - the rest are still to do, whatever the reply
            # calls it. Sent back while each pass gets more of them in.
            if ctx.get("listed_items") and (typed_texts or chosen_texts) and _more_rounds():
                from app.agent import requested_items

                left = requested_items.missing(ctx["listed_items"], typed_texts + chosen_texts)
                logger.info("listed-items gate: %d listed, %d typed, %d left (nudges %d)",
                            len(ctx["listed_items"]), len(typed_texts), len(left), items_nudges)
                if (left and items_nudges < MAX_ITEMS_NUDGES
                        and (items_missing_before is None or len(left) < items_missing_before)):
                    items_nudges += 1
                    items_missing_before = len(left)
                    metrics.nudge("items")
                    provider.append_user_nudge(messages, _ITEMS_NUDGE.format(left="、".join(left)))
                    emitter.emit(progress_bus.REPLANNING)
                    continue
            # Hand-back gate: 「請您直接看 Chrome 畫面，照著以下幾步點擊輸入」 with click and
            # type in its own hands - sent back once to do it.
            # Wording alone never covers it (「建議直接由您接續…」 went past the list), so a
            # reply that says work is LEFT while the job was still moving goes back too.
            # Approval asked in words: the system's own question at the press is the
            # approval; a typed 「確認傳送」 is not, and nothing had been typed yet.
            if (_operated_something(steps) and send_nudges < MAX_SEND_NUDGES and _more_rounds()
                    and _ASKS_TO_SEND_RE.search(turn_context.owner_text() or "")
                    and not _OWNER_HOLDS_RE.search(turn_context.owner_text() or "")
                    and any(st.get("tool") in _TYPING_TOOLS and st.get("success") for st in steps)
                    and not _claims.message_was_sent(steps)
                    and not _claims.asks_to_approve_in_words(body)):
                send_nudges += 1
                metrics.nudge("send_not_pressed")
                provider.append_user_nudge(messages, _SEND_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            if (_operated_something(steps) and approve_nudges < MAX_APPROVE_NUDGES and _more_rounds()
                    and not _OWNER_HOLDS_RE.search(turn_context.owner_text() or "")
                    and _claims.asks_to_approve_in_words(body)):
                approve_nudges += 1
                metrics.nudge("approve_in_words")
                provider.append_user_nudge(messages, _APPROVE_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            offer = ctx.get("account_offer") or {}
            if offer and not ctx.get("_account_offer_nudged") and _more_rounds():
                ctx["_account_offer_nudged"] = True
                metrics.nudge("account_offer")
                provider.append_user_nudge(messages, _ACCOUNT_OFFER_NUDGE.format(**offer))
                emitter.emit(progress_bus.REPLANNING)
                continue
            # Any instruction, asked about in words before anything was done: 「請確認是否要清空
            # 目前的對話紀錄？確認後將無法復原」 for a clearing that deletes nothing (2026-11-09).
            # The local check asks before anything with consequences; asked in words too, the
            # owner answers twice. Once a turn; a real doubt about the object is still asked.
            if (confirm_nudges < 1 and _more_rounds()
                    and not _OWNER_HOLDS_RE.search(turn_context.owner_text() or "")
                    and (_claims.imitates_the_check(body)
                         or (not _acted(steps)
                             and _claims.confirms_in_words(body, turn_context.owner_text() or "")))):
                confirm_nudges += 1
                metrics.nudge("confirm_in_words")
                provider.append_user_nudge(messages, _CONFIRM_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            # Turned down before it was tried: 「沒辦法由我…建立，您只要複製貼上」 to a job the
            # same conversation had half done a minute earlier (2026-11-10). Sent back once.
            if (not _operated_something(steps) and handback_nudges < MAX_HANDBACK_NUDGES and _more_rounds()
                    and not _OWNER_HOLDS_RE.search(turn_context.owner_text() or "")
                    and not _refused_for_the_window(steps)
                    and _claims.refuses_without_trying(body, turn_context.owner_text() or "")):
                handback_nudges += 1
                metrics.nudge("refused_untried")
                provider.append_user_nudge(messages, _REFUSED_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            if (_operated_something(steps) and handback_nudges < MAX_HANDBACK_NUDGES and _more_rounds()
                    and not _refused_for_the_window(steps)
                    and (_claims.hands_work_back(body)
                         or (_claims.admits_work_left(body) and _keeps_making_progress(steps)))):
                handback_nudges += 1
                metrics.nudge("handback")
                provider.append_user_nudge(messages, _HANDBACK_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            # Only when the owner asked for a change. 「我叫什麼名字」 was answered 「我記得
            # 你叫阿明」, read as a claim to have just stored it, and the nudge made the
            # model apologise that the earlier 「記住了」 had been 「只是嘴上說說」 - it had
            # been stored. Recalling is not changing.
            # A reminder or calendar booking made this turn is what 「幫你記下了，下週二會
            # 提醒你」 refers to - not long-term memory - and was nudged and then
            # 「corrected」 although it had been booked.
            from app.agent import completion_claim as _kept_claim

            booked = any(_kept_claim.step_kept_something(s) for s in steps)
            memory_unchanged = (_user_memory.claims_memory_change(body)
                                and not booked
                                and not (task_profile or {}).get("user_is_asking")
                                and not (task_profile or {}).get("memory_captured")
                                and _user_memory.fingerprint() == memory_before)
            if memory_unchanged and memory_nudges < MAX_MEMORY_NUDGES and _more_rounds():
                memory_nudges += 1
                metrics.nudge("memory")
                provider.append_user_nudge(messages, _MEMORY_NUDGE)
                emitter.emit(progress_bus.REPLANNING)
                continue
            if memory_unchanged:
                friendly = (friendly.rstrip() + "\n\n（更正一下：這件事其實還沒寫進我的長期記憶。"
                            "要我記下來，請再說一次「記住：…」。）")
            friendly = _with_owner_notes(friendly, steps)
            friendly = _with_posted_summary(friendly, ctx.get("publish"), typed_texts,
                                            str((task_profile or {}).get("target_platform") or ""))
            friendly = _with_sentence_numbers(friendly, steps)
            friendly = _with_quota_heads_up(friendly, provider)
            # A turn the model never finished is not a completed one. Reporting
            # 已完成 beside 「這次的回應被截斷了」 contradicts itself, and the orb and
            # the quality metrics both read this status as success.
            # Nor is one that ends with items the owner listed still not typed, or with
            # the work handed back once the nudges ran out.
            from app.agent import requested_items as _requested

            items_left = bool(ctx.get("listed_items") and (typed_texts or chosen_texts) and _requested.missing(
                ctx["listed_items"], typed_texts + chosen_texts))
            handed_back = bool(_operated_something(steps) and _claims.hands_work_back(body))
            # A table saved with values nobody read: said, and not a finished job.
            unsourced = ctx.get("unsourced_values") or {}
            if unsourced:
                friendly = friendly.rstrip() + "\n\n" + provenance.disclosure(unsourced)
            if wrong_links:
                friendly = friendly.rstrip() + "\n\n" + link_places.disclosure(wrong_links)
            # The account a list belongs to was not confirmed on the page: what was read is
            # not the owner's confirmed list, and the turn is not a finished one (2026-12-04
            # live run: 「已完成」 beside an account nobody confirmed).
            unconfirmed = bool(ctx.get("account_unconfirmed"))
            if unconfirmed and _CLAIMS_OWNERS_ACCOUNT_RE.search(friendly):
                # Still said to be the owner's after being sent back: the status comes first.
                friendly = _account_unconfirmed_line(ctx) + "\n\n" + friendly.lstrip()
            if unconfirmed and not _SAYS_ACCOUNT_UNCONFIRMED_RE.search(friendly):
                friendly = friendly.rstrip() + "\n\n" + _account_unconfirmed_note(ctx)
            status = (progress.PARTIAL if (failed or resp.is_incomplete or unkept
                                           or items_left or handed_back or unsourced or wrong_links
                                           or unconfirmed)
                      else progress.DONE)
            # A password was refused and the sign-in handed to the owner: finished WITH the
            # owner's sign-in (never counted as fully autonomous), still waiting for it, or
            # not finished after it - never a plain 「done」 the job did not earn.
            auth = _authentication(steps)
            if auth == "waiting":
                status = progress.NEEDS_USER_ATTENTION
                if "登入" not in friendly:
                    friendly = friendly.rstrip() + "\n\n登入還沒完成：請你在瀏覽器自己登入，登入好跟我說，我再接著做。"
            elif auth == "not_finished" and status == progress.DONE:
                status = progress.PARTIAL
            elif auth == "user_assisted" and status == progress.DONE:
                friendly = friendly.rstrip() + "\n\n（登入由你自己完成，其餘步驟由小言完成並確認。）"
            # The model turn is now known to be terminal: no tool calls remain and
            # publish/freshness gates have passed. Only now is it safe for the orb
            # to begin reading the first sentence without speaking an unverified plan.
            from app.agent import read_aloud as _read_aloud

            first_sentence = (_read_aloud.first_sentence(friendly)
                              or friendly.strip()[:220])
            spoken_preview = str(getattr(resp, "_speaking_preview_emitted", "") or "")
            if first_sentence and not spoken_preview:
                spoken_preview = first_sentence[:220]
                emitter.emit(progress_bus.SPEAKING_PREVIEW, message="開始回覆。",
                             data=_preview_data(spoken_preview))
            # Carry what was actually spoken early, so the composer can work out what is
            # left to say. Without it the opening line is either read twice or the rest
            # of the reply is dropped.
            if spoken_preview:
                ctx["spoken_preview"] = spoken_preview
            # The progress event has to agree with the status: emitting COMPLETED for
            # a turn reported as 部分完成 left the UI, the voice and the task record
            # each claiming something different.
            emitter.emit(progress_bus.FAILED if status != progress.DONE
                         else progress_bus.COMPLETED, message=friendly)
            if status == progress.DONE and _operated_something(steps):
                work_notes.remember(turn_context.owner_text(), ctx.get("_work_log") or [],
                                    conversation_id=conversation_id, rounds=metrics.llm_rounds,
                                    seconds=time.monotonic() - t0)
            env = _envelope(status, friendly, steps, provider, t0, context_update=ctx, metrics=metrics)
            if auth:
                # Who signed in: the owner. A turn finished this way is user-assisted, not
                # fully autonomous (owner, 2026-11-15).
                env["meta"]["authentication"] = auth
                env["meta"]["autonomy"] = "user_assisted" if auth == "user_assisted" else "incomplete"
            return _ret(env)

        calls = list(resp.tool_calls)
        # Every call this turn must be answered before anything else is appended
        # (see _answer_every_call). `answered` holds outcomes by call position;
        # nudges gathered during the round go in only after all the results.
        answered: dict[int, dict] = {}
        round_nudges: list[str] = []

        # A tool call cut off by the output limit carries arguments that were never
        # finished. The provider turns them into {} - running that would be acting on
        # something the model did not say. Nothing in the turn runs.
        if resp.is_incomplete or any(getattr(tc, "arguments_invalid", False) for tc in calls):
            _answer_every_call(provider, messages, calls, answered,
                               "這個呼叫的參數在輸出上限被截斷，沒有執行")
            if truncated_call_nudges < 1 and _more_rounds():
                truncated_call_nudges += 1
                metrics.nudge("truncated_call")
                provider.append_user_nudge(
                    messages,
                    "你上一個工具呼叫在輸出上限被截斷了，參數不完整，所以沒有執行。"
                    "請把內容縮短或分成幾次，再重新呼叫一次。")
                emitter.emit(progress_bus.REPLANNING)
                continue
            msg = ("這次要執行的動作內容太長，送出來時被截斷了，所以我沒有執行它，也沒有假裝完成。"
                   "可以讓我把內容分成幾段再做一次。")
            emitter.emit(progress_bus.FAILED, message=msg)
            return _ret(_envelope(progress.PARTIAL, msg, steps, provider, t0,
                                  context_update=ctx, metrics=metrics))

        # A provider may hallucinate a tool name that was not exposed this turn.
        # Enforce the same per-turn boundary at execution time so an informational
        # request can never turn into an accidental browser/desktop/file action.
        # Only THOSE calls are refused: the allowed calls beside them still run, and
        # every call gets its result (an allowed web_fetch used to be left unanswered
        # and never run, while the envelope said 已完成).
        access_policy = (task_profile or {}).get("tool_access_policy") or {}
        exposed_this_turn = {schema.get("name") for schema in schemas}
        unavailable: dict[int, object] = {}
        if access_policy.get("mode") not in (None, "unrestricted"):
            from app.tools.results import ToolResult

            for index, tc in enumerate(calls):
                if tc.name in exposed_this_turn:
                    continue
                unavailable[index] = ToolResult(
                    success=False,
                    summary="這個工具不適用於目前的唯讀任務，未執行任何電腦操作。",
                    executed=False,
                    verified=False,
                    error_type="tool_not_available_this_turn",
                    data={
                        "requested_tool": tc.name,
                        "allowed_tools": sorted(exposed_this_turn),
                        "policy_mode": (access_policy or {}).get("mode", "contract_exposure"),
                    },
                )
            if unavailable:
                round_nudges.append(
                    "目前任務是提供分析與建議，不是操作電腦。請只使用本回合提供的唯讀工具，"
                    "把查到的資料整理成直接、有判斷力的答案；不要開啟網站、點擊頁面或要求可操作頁面。")

        # In a publish task the publish button is pressed with browser_commit_action,
        # which reads afterwards whether the post really went out. A plain click on it
        # posted with nothing checked (2026-10-19, the test page): refused here, before
        # any question, with the call to use instead.
        if _is_publish_task(task_profile):
            from app.agent import safety as _safety
            from app.tools import browser as _browser_tools
            from app.tools.results import ToolResult

            for index, tc in enumerate(calls):
                if tc.name not in ("browser_click", "browser_click_candidate") or index in unavailable:
                    continue
                word = _safety.commit_word(_browser_tools.target_label(tc.arguments or {}))
                if word and word.lower() in {w.lower() for w in _safety._PUBLISH_WORDS}:
                    ref = (tc.arguments or {}).get("target_ref") or (tc.arguments or {}).get("candidate_id") or ""
                    unavailable[index] = ToolResult(
                        success=False, executed=False, verified=False, error_type="use_commit_action",
                        summary=(f"發文的「{word}」鈕要用 browser_commit_action(target_ref=\"{ref}\") 按："
                                 "還沒同意的會先問使用者一次，按之後確認真的發出去。這次沒有點。"))

        # A post already verified as published is not pressed again in the same turn -
        # refused before safety, so the owner is not asked to approve a second copy.
        if (ctx.get("publish") or {}).get("publication_verified"):
            from app.tools.results import ToolResult

            for index, tc in enumerate(calls):
                if tc.name == "browser_commit_action" and index not in unavailable:
                    unavailable[index] = ToolResult(
                        success=False, executed=False, verified=False, error_type="already_published",
                        summary="這一篇已經發出去、也確認過了，不會再按一次發布。直接跟使用者說發好了。")

        # A table whose values were never read is sent back ONCE, unsaved; saved anyway, the
        # reply has to say which values have no source (app/agent/provenance).
        if provenance.has_reads(ctx):
            from app.tools.results import ToolResult

            for index, tc in enumerate(calls):
                if index in unavailable or tc.name not in provenance.CHECKED_TOOLS:
                    continue
                report = provenance.unsourced(ctx, tc.name, tc.arguments or {},
                                              owner_text=turn_context.owner_text() or "",
                                              conversation_id=conversation_id)
                if not (report["values"] or report["local_only"]):
                    ctx.pop("unsourced_values", None)
                    continue
                if not ctx.get("_provenance_sent_back"):
                    ctx["_provenance_sent_back"] = True
                    metrics.nudge("provenance")
                    unavailable[index] = ToolResult(
                        success=False, executed=False, verified=False,
                        error_type=provenance.REFUSED, summary=provenance.send_back_message(report))
                else:
                    ctx["unsourced_values"] = report

        # Pre-flight: does any requested call require confirmation? If so, pause the
        # whole turn (so the provider tool-turn is completed atomically on resume).
        needs = []
        for index, tc in enumerate(calls):
            if index in unavailable:
                continue
            spec = registry.get(tc.name)
            from app.agent import safety
            verdict = safety.evaluate(tc.name, tc.arguments,
                                      declared_risk=spec.risk_level if spec else None,
                                      allowed_roots=allowed_roots,
                                      publish_authorized=_publish_authorized(ctx),
                                      upload_task=_upload_task(ctx))
            if verdict["allow"] and verdict["requires_confirmation"]:
                needs.append((tc, verdict))
        if needs:
            pending_calls = []
            covers = {tc.id for tc, v in needs if v.get("covers_publish")}
            # What leaves this computer (a payment / delete / send button, a chat
            # message, an upload that publishes, an install) is marked on the paused
            # call: a phone may never approve it (router._pending_is_outward). These
            # verdicts are medium risk, and a phone's 「好」 had published a video.
            outward = {tc.id for tc, v in needs if v.get("reason") in safety.OUTWARD_REASONS}
            for index, tc in enumerate(calls):
                entry = {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                if tc.id in outward:
                    entry["outward"] = True
                if tc.id in covers:
                    entry["covers_publish"] = True
                    entry["upload_task"] = _upload_task(ctx) or {}
                proposed = next((v.get("authorization") for t, v in needs if t.id == tc.id), None)
                if proposed:
                    # What the question NAMED (platform, account, content, window): the yes
                    # authorizes exactly that, and nothing when the question named none.
                    entry["authorization"] = proposed
                account = next((v.get("reply_account") for t, v in needs if t.id == tc.id), None)
                if account:
                    entry["reply_account"] = account
                asked_in = next((v.get("reply_window") for t, v in needs if t.id == tc.id), None)
                if asked_in:
                    # The window a list of replies was asked about: the yes is for that one.
                    entry["reply_window"] = asked_in
                if index in unavailable:
                    # Answered as refused on resume; the yes never runs it.
                    entry["skip_reason"] = "tool_not_available_this_turn"
                    entry["skip_summary"] = unavailable[index].summary
                pending_calls.append(entry)
            risk = max((v["risk"] for _, v in needs), key=lambda r: ["low", "medium", "high"].index(r))
            # Name the action and its target. The summary used to be the raw tool
            # names, so the person approving 「delete everything on the desktop」 saw
            # the same prompt as someone approving 「list a folder」.
            from app.agent import confirmation_summary

            described = [{"name": tc.name, "arguments": tc.arguments,
                          "description": (registry.get(tc.name).description
                                          if registry.get(tc.name) else "")}
                         for tc, _ in needs]
            # A verdict that knows WHAT is about to happen (「在 LINE 送出訊息」) says it;
            # the generic line would only have said 「按下按鍵」.
            summary = ("；".join(v["summary"] for _, v in needs if v.get("summary"))
                       or confirmation_summary.describe(described))
            pending_token = confirmation.save(conversation_id, provider.name, provider.model,
                                      _messages_for_pending(provider, messages),
                                      pending_calls, steps,
                                      summary=summary, risk=risk,
                                      task={"task_profile": task_profile or {},
                                            "listed_items": ctx.get("listed_items") or [],
                                            "owner_text": turn_context.owner_text()})
            emitter.emit(progress_bus.WAITING_CONFIRMATION)
            question = (confirmation_summary.ask(summary)
                        if any(v.get("summary") for _, v in needs)
                        else confirmation_summary.prompt(described))
            if any(v.get("reason") in ("publish_requires_authorization", "commit_button_click")
                   for _, v in needs):
                # A 「發佈 - 要繼續嗎？」 is answered about the post: it is shown with it.
                question = _with_written_post(question, "", typed_texts)
            return _ret(_envelope(
                progress.WAITING_CONFIRMATION,
                # The question names what the verdict knows (「在這台電腦安裝 VLC，來源
                # winget；用途…」); it used to be rebuilt from the tool's description and
                # asked 「安裝 Windows 程式。要繼續嗎？」 with the stored summary unused.
                question,
                steps, provider, t0,
                confirmation_payload={"token": pending_token, "summary": summary, "risk": risk},
                context_update=ctx, metrics=metrics,
            ))

        # Execute all calls (none need confirmation).
        strategy_nudge = ""
        mflow = ctx.get("media_flow")
        for index, tc in enumerate(calls):
            if index in unavailable:
                _trace(steps, "planning", tc.name, unavailable[index])
                answered[index] = _outcome(unavailable[index], tc)
                continue
            sig = tc.signature()
            seen_signatures[sig] = seen_signatures.get(sig, 0) + 1
            if seen_signatures[sig] > 1:
                metrics.retries += 1
            spec = registry.get(tc.name)
            phase = progress.phase_for_domain(spec.domain if spec else "general")
            channel = operation_budget.tool_channel(tc.name)
            failed_channels = ctx.setdefault("timed_out_operation_channels", [])
            if channel and channel in failed_channels:
                from app.tools.results import ToolResult

                blocked = ToolResult(
                    success=False,
                    summary="這個操作通道剛才已逾時，本次任務不再重複等待。",
                    executed=False,
                    verified=False,
                    error_type="operation_channel_timed_out",
                    data={"channel": channel, "switch_strategy": True},
                )
                _trace(steps, phase, tc.name, blocked)
                answered[index] = _outcome(blocked, tc)
                continue

            # Once the exact action and arguments were executed and verified, running
            # them again cannot advance the goal.  This is especially important for
            # opening apps, typing, uploads and submit-like actions: the previous
            # repeat guard waited until the third execution, so users saw the same
            # task happen several times.  Return an honest idempotent outcome to the
            # provider without touching the computer again.
            if tc.name in _DEDUP_AFTER_VERIFIED and sig in verified_signatures:
                from app.tools.results import ToolResult

                was_confirmed = sig not in unconfirmed_signatures
                held_state = unconfirmed_signatures.get(sig, "")
                skipped = ToolResult(
                    success=True,
                    summary=("相同動作先前已完成並驗證，本次未重複執行。" if was_confirmed else
                             "相同動作先前已經送出過，結果不確定（可能只做了一部分）；這次沒有再送一次。"
                             "先看一次頁面確認，再告訴主人實際的狀態，不要直接重做。"
                             if held_state == "uncertain" else
                             "相同動作先前已經送出過、頁面也有變化，但結果還沒確認；這次沒有再送一次。"
                             "先看一次頁面確認，不要直接重做。"),
                    executed=False,
                    verified=was_confirmed,
                    data={
                        "deduplicated": True,
                        "reason": ("already_executed_and_verified" if was_confirmed
                                   else "already_sent_result_uncertain" if held_state == "uncertain"
                                   else "already_sent_result_not_confirmed"),
                    },
                    verification_evidence={"source": "same_turn_verified_signature"},
                )
                _trace(steps, phase, tc.name, skipped)
                answered[index] = _outcome(skipped, tc)
                continue

            # Media-flow guard (UNKNOWN != FAILURE): block an illegal repeat search /
            # guessed watch URL once results are already visible, steering the model to
            # select a candidate instead of searching again. Not a tool bug — a guiding
            # outcome the model self-corrects from.
            if mflow:
                media_task_flow.note_typed_text(mflow, tc.name, tc.arguments)
                guard = media_task_flow.guard_tool_call(mflow, tc.name, tc.arguments)
                if not guard.get("allowed"):
                    from app.tools.results import ToolResult

                    blocked = ToolResult(
                        success=False, summary=guard.get("message", ""),
                        executed=False, verified=False,
                        error_type=f"media_flow_blocked:{guard.get('reason')}",
                        data={"next_action": guard.get("next_action"),
                              "candidate_pool": mflow.get("candidate_pool", []),
                              "stage": mflow.get("stage")})
                    _trace(steps, phase, tc.name, blocked)
                    answered[index] = _outcome(blocked, tc)
                    continue

            # Hard gathering limit. The nudge is advice and a model may simply carry
            # on: one run took six searches and eight rounds past a cap of three,
            # 44.6s, and still ended 部分完成. So past a firm ceiling the call is
            # refused rather than run — honestly, as a limit of ours that the model
            # can act on, not a fake success and not a silent drop.
            # Counts EVERY call, not just the useful ones. The soft nudge counts
            # successes because 「you have enough material」 is about material; this
            # ceiling is about not burning the turn, and a search that finds nothing
            # costs a model round exactly like one that works. Measured: 12 searches
            # of which 7 failed, 16 rounds, 83s, no document — the success-only count
            # never reached the limit while the turn ran away.
            if (tc.name in paced_tools
                    and sum(1 for st in steps if st.get("tool") == tc.name)
                    >= MAX_GATHERING_CALLS_HARD):
                from app.tools.results import ToolResult

                refused = ToolResult(
                    success=False,
                    summary=f"這一輪的資料蒐集已達上限（{MAX_GATHERING_CALLS_HARD} 次）。"
                            + ("請用手上的資料完成使用者要的產出。" if wants_deliverable
                               else "請用手上的資料直接回答。"),
                    executed=False,
                    verified=False,
                    error_type="gathering_limit_reached",
                    data={"tool": tc.name, "limit": MAX_GATHERING_CALLS_HARD},
                )
                _trace(steps, phase, tc.name, refused)
                answered[index] = _outcome(refused, tc)
                continue

            # The same action from the same screen as last time, when that brought the screen
            # back here: refused once with the reason (the model re-plans), then the turn stops.
            from app.agent import safety as _labels

            acted_on = (_labels._click_target_label(tc.name, tc.arguments or {})
                        if tc.name in _labels._CLICK_TOOLS else "")
            circle = situation.before(tc.name, tc.arguments or {}, label=acted_on)
            if circle is not None:
                from app.tools.results import ToolResult

                refused = ToolResult(success=False, summary=circle["message"], executed=False, verified=False,
                                     error_type="same_action_on_the_same_screen", data=circle["data"])
                _trace(steps, phase, tc.name, refused)
                answered[index] = _outcome(refused, tc)
                if circle.get("stop"):
                    _answer_every_call(provider, messages, calls, answered, "同一個畫面重複同樣的做法，任務已停止")
                    emitter.emit(progress_bus.FAILED)
                    return _ret(_envelope(progress.PARTIAL, circle["message"], steps, provider, t0,
                                          context_update=ctx, metrics=metrics))
                continue

            opened_note = ""
            if preflight_gate.pending(conversation_id) and preflight_gate.drives_the_screen(tc.name):
                # The page the router is opening in the background: this step waits for
                # it, so the two never open tabs at once.
                emitter.emit(progress_bus.EXECUTING, message="正在等網頁開好。")
                opened = preflight_gate.wait(conversation_id) or {}
                if opened.get("stop"):
                    env = dict(opened.get("envelope") or {})
                    emitter.emit(progress_bus.FAILED)
                    return _ret(_envelope(env.get("status") or progress.PARTIAL,
                                          str(env.get("friendly_message") or ""), steps, provider, t0,
                                          context_update=ctx, metrics=metrics))
                opened_note = str(opened.get("note_addition") or "").strip()
            emitter.emit(progress_bus.EXECUTING, tool=tc.name)
            metrics.mark("first_tool_started_ms")
            sw = Stopwatch()
            graph = (task_profile or {}).get("task_graph") or {}
            graph_step = task_graph.current(graph)
            graph_step_id = str((graph_step or {}).get("step_id") or "")
            with progress_bus.tool_scope(emitter, tc.name):
                result = executor.run_tool(tc.name, tc.arguments, confirmed=False,
                                           allowed_roots=allowed_roots, cancel_token=token,
                                           task_type=(task_profile or {}).get("task_type"),
                                           publish_authorized=_publish_authorized(ctx),
                    upload_task=_upload_task(ctx),
                                           task_id=str((task_profile or {}).get("task_id") or ""),
                                           step_id=graph_step_id)
            tool_duration_ms = sw.total_ms()
            metrics.tool_latency_ms += tool_duration_ms
            metrics.mark("tool_completed_ms")
            metrics.tool_calls += 1
            if opened_note:
                # What the background opening found reaches the model with this step.
                result.summary = opened_note + "\n" + str(result.summary or "")
            recovery_note = ""
            if result.executed:
                recovery_note = situation.acted(tc.name, tc.arguments or {}, label=acted_on,
                                                verified=bool(result.verified))
            elif not result.success:
                # An attempt whose intended outcome was not reached: said to the model at once -
                # what was meant, what happened - and the same intention is not tried again until
                # something changed (app.agent.recovery).
                recovery_note = situation.failed(tc.name, tc.arguments or {}, label=acted_on,
                                                 error_type=str(result.error_type or ""),
                                                 error=str(result.error_message or result.summary or ""))
            if result.success:
                recovery_note = (recovery_note + chr(10) + situation.observed(tc.name, result.data or {})).strip()
            after = (result.data or {}).get("page_after") if result.executed else None
            if isinstance(after, dict) and not after.get("still_changing"):
                # A browser action brings the page as it is afterwards, and the model acts on
                # it without looking again (2026-11-12) - so it is this turn's look at the
                # screen: without it the tracker never knew which page an action came from,
                # and the same action on the same page was never noticed in browser work.
                came_back = situation.observed("browser_snapshot", after)
                if tc.name not in _TYPING_TOOLS and tc.name != "browser_steps":
                    # Typing changes what a box holds, which accessibility cannot always read
                    # back (Facebook's composer): an unchanged read is no sign it did nothing.
                    # The page is still known, so typing the same again there is still caught.
                    recovery_note = (recovery_note + chr(10) + came_back).strip()
            if recovery_note:
                result.summary = (str(result.summary or "") + chr(10) + recovery_note).strip()
            _trace(steps, phase, tc.name, result)
            work_notes.note_call(ctx, tc.name, tc.arguments, result)
            _log_tool_result(tc.name, result, tool_duration_ms)
            if tc.name == "browser_wait_for_signin":
                # The owner's time signing in is not the turn's own time.
                waited = float((result.data or {}).get("waited_s") or 0)
                turn_started += waited
                turn_hard_deadline += waited
            elif tc.name in _LONG_MAKING_TOOLS and result.success:
                # Nor is the minutes a film takes to render: a 2-minute production took
                # ~4 min, and the reply after it hit the turn's ceiling - the film was
                # made and the owner was told 「碰到時間上限」 (2026-10-26).
                spent = tool_duration_ms / 1000.0
                turn_started += spent
                turn_hard_deadline += spent
            # Counted here, where the call really ran: refused or skipped attempts before
            # it made the first real run trip the repeat guard.
            repeats_since_progress[sig] = repeats_since_progress.get(sig, 0) + 1
            if result.success and tc.name not in _LOOKING_TOOLS:
                # Something else got done: earlier calls repeated after it are new attempts.
                for other in repeats_since_progress:
                    if other != sig:
                        repeats_since_progress[other] = 0
                if not _sends_something(tc.name, tc.arguments):
                    # An uncertain write (typing stopped part way, unreadable) stays held for
                    # the rest of the turn: other work done meanwhile does not make sending it
                    # again safe (2026-11-30).
                    for done in [v for v in verified_signatures
                                 if v != sig and v.split(":", 1)[0] in _DEPENDS_ON_WHERE_YOU_ARE
                                 and unconfirmed_signatures.get(v) != "uncertain"]:
                        verified_signatures.discard(done)
                        unconfirmed_signatures.pop(done, None)
            if tc.name == "browser_steps":
                # Only the steps that ran: a batch stopped at step 3 typed steps 1-2.
                typed_texts.extend(str(t) for t in (result.data or {}).get("typed") or [])
                chosen_texts.extend(str(t) for t in (result.data or {}).get("chosen") or [])
            elif result.success and tc.name in _TYPING_TOOLS:
                typed_texts.append(str((tc.arguments or {}).get("text") or ""))
            elif result.success and tc.name == "browser_select_option":
                # Picked in a list: the item the owner listed is provided, though not typed.
                chosen_texts.append(str((tc.arguments or {}).get("label")
                                        or (tc.arguments or {}).get("value") or ""))
            if graph and graph_step_id:
                updated_graph = task_graph.note_tool_result(
                    graph,
                    signature=sig,
                    success=result.success,
                    verified=result.verified,
                    evidence=result.verification_evidence,
                    error=result.error_type or result.error_message,
                    artifacts=(result.data or {}).get("artifact_ids") or [],
                    tool=tc.name,
                    input_hash=hashlib.sha256(
                        json.dumps(
                            tc.arguments,
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ).encode("utf-8")
                    ).hexdigest(),
                    executed=result.executed,
                    duration_ms=tool_duration_ms,
                )
                task_profile["task_graph"] = updated_graph
                state = database.get_task_state(conversation_id) or {}
                if state.get("task_id") == updated_graph.get("task_id"):
                    state["task_graph"] = updated_graph
                    database.save_task_state(conversation_id, state)
            if channel and operation_budget.timed_out(result.error_type):
                if channel not in failed_channels:
                    failed_channels.append(channel)
                ctx["timed_out_operation_channels"] = failed_channels
                # Remember it, so the next plan for this kind of task does not open
                # with the approach that just timed out.
                _remember_strategy(task_profile, channel, "timeout")
            _track_media_metrics(metrics, ctx, tc.name, result, t0)
            if mflow:
                media_task_flow.record_search(mflow, tc.name, tc.arguments)
                prev_stage = mflow.get("stage")
                media_task_flow.update_from_result(mflow, tc.name, result)
                # One-time directive the moment results become visible.
                if (media_task_flow.stage_index(mflow["stage"])
                        >= media_task_flow.stage_index("results_visible")
                        and media_task_flow.stage_index(prev_stage)
                        < media_task_flow.stage_index("results_visible")):
                    round_nudges.append(media_task_flow.directive(mflow))
            _track_context(ctx, result, tc.name)
            if tc.name == "request_tools" and result.success and all_schemas:
                from app.agent import tool_selection

                tool_selection.widen(schemas, all_schemas,
                                     (result.data or {}).get("families") or [])
            _track_publish(ctx, conversation_id, tc.name, result)
            _track_artifacts(ctx, conversation_id, tc.name, result)
            _track_sources(ctx, tc.name, result)
            provenance.note(ctx, tc.name, result)        # what was really read, for tables
            link_places.note(ctx, tc.name, tc.arguments or {}, result)
            _note_account_check(ctx, tc.name, result)
            _note_security_challenge(ctx, tc.name, result)
            if ctx.get("account_stop"):
                # The account was not confirmed in a turn that needed it: no further step and
                # no further model round (the form is not opened, nothing is filled).
                _answer_every_call(provider, messages, calls, answered, "帳號沒有確認，任務已停止")
                emitter.emit(progress_bus.FAILED)
                return _ret(_envelope(progress.PARTIAL, str(ctx["account_stop"]), steps, provider, t0,
                                      context_update=ctx, metrics=metrics))
            _track_list_candidates(ctx, tc.name, result)   # 「第N個」指代用
            refusal = _refusal(result)
            if refusal:
                blocked = ctx.setdefault("blocked_reasons", [])
                if refusal not in blocked:
                    blocked.append(refusal)
                    round_nudges.append(
                        "這個位置被安全規則擋下，換工具或重試同一個位置都不會過。"
                        "請改用使用者授權的資料夾，或直接把原因告訴使用者："
                        + refusal)
            if tc.name in _FINDS_FACTS and getattr(result, "success", False):
                turn_context.note_found(conversation_id)     # figures may now be findings
            if tc.name in _SOURCE_TOOLS:   # a real web search/fetch was attempted (even if 0 hits)
                ctx["did_fresh_search"] = True
            elif tc.name in _LIVE_DATA_TOOLS and getattr(result, "success", False):
                ctx["did_fresh_search"] = True
            elif tc.name in _LIVE_PAGE_READS and getattr(result, "success", False):
                # The page itself, read live in the browser this turn, is as current as it
                # gets: 「確認…現在的狀態」 read on the site was sent back twice to search the
                # web for it (phase 1 of 小言's own Page, 2026-12-04).
                ctx["did_fresh_search"] = True
            # Execution budget: count an unusable/dead source so a task that keeps
            # hitting bad sources stops honestly instead of spinning (§三).
            if _budget is not None:
                rdata = getattr(result, "data", None) or {}
                if rdata.get("skip_source") or result.error_type in (
                        "source_unreachable", "source_unusable", "invalid_source_url"):
                    _budget.record_source_failure(rdata.get("url", ""))
                ctx["execution_budget"] = _budget.to_dict()
            _out = (result.data or {}).get("outcome") if isinstance(result.data, dict) else None
            _held = (isinstance(_out, dict) and result.executed
                     and _out.get("state") in ("state_changed_unconfirmed", "uncertain")
                     and _out.get("dispatched") not in (False, None))
            if tc.name in _DEDUP_AFTER_VERIFIED and _held and not result.verified:
                verified_signatures.add(sig)
                unconfirmed_signatures[sig] = str(_out.get("state"))
            if (tc.name in _DEDUP_AFTER_VERIFIED
                    and result.executed and result.verified):
                verified_signatures.add(sig)
                unconfirmed_signatures.pop(sig, None)
                metrics.verification_latency_ms += 0  # verification done inside tool
                metrics.mark("verification_completed_ms")
                emitter.emit(progress_bus.VERIFYING, tool=tc.name)
            answered[index] = _outcome(result, tc)

            # Exposed tool returned a local contract error == local bug. Stop honestly.
            if (not result.success and result.error_type in LOCAL_CONTRACT_ERRORS
                    and tc.name in registry.exposed_tool_names()):
                logger.error("local contract error from exposed tool %s: %s",
                             tc.name, result.error_type)
                _answer_every_call(provider, messages, calls, answered,
                                   "前一個動作發生本機錯誤，任務已停止")
                emitter.emit(progress_bus.FAILED)
                return _ret(_envelope(
                    "local_capability_error",
                    "抱歉，我這台電腦的一項功能目前無法執行，已停止以免出錯。",
                    steps, provider, t0, context_update=ctx, metrics=metrics,
                ))

            # Identical-signature backstop (§14): a tool repeated 3× with the same
            # args is a real loop guard — but it must read as a strategy change, not
            # 「換個說法」(which blames a user who already stated the goal). For a
            # publish task, defer to the honest completion-gate narration.
            # A Google Form's Backspace, pressed three times among clicks and typing, stopped
            # the turn as a loop (2026-10-16): only repeats with nothing done in between
            # count, and twice the limit in one turn still stops a loop that alternates.
            # Looking again after each action is how a page is worked: a snapshot taken a
            # sixth time between edits is not a loop (a form stopped at question five,
            # 「策略已用盡」, on browser_snapshot:{} - 2026-10-16). Looking tools count only
            # when nothing was done in between.
            if (repeats_since_progress[sig] >= LOOP_REPEAT_LIMIT
                    or (seen_signatures[sig] >= 2 * LOOP_REPEAT_LIMIT
                        and tc.name not in _LOOKING_TOOLS)):
                runtime = ctx.setdefault("strategy_runtime", {
                    "switches_done": 0,
                    "dead_action_signatures": [],
                })
                dead = runtime.setdefault("dead_action_signatures", [])
                if sig not in dead:
                    dead.append(sig)
                plan_state = (task_profile or {}).get("strategy_plan") or {}
                decision = strategy_controller.decide_next(
                    plan_state=plan_state,
                    switches_done=int(runtime.get("switches_done") or 0),
                    repeated=True,
                    candidate_failed=not bool(result.success and result.verified),
                    budget_stop=_budget.over_hard_time(),
                    official_api_available=False,
                    last_error=str(result.error_type or ""),
                )
                # A refusal about which browser window is for the owner to settle, not a
                # reason to switch to another channel (P0f F8): the loop stops instead.
                if (not decision.get("stop") and decision.get("strategy")
                        and str(result.error_type or "") not in _WINDOW_REFUSALS):
                    runtime["switches_done"] = int(runtime.get("switches_done") or 0) + 1
                    runtime["active_strategy"] = decision.get("strategy")
                    runtime["last_reason"] = decision.get("reason")
                    _budget.record_repeat()
                    _budget.record_strategy_switch()
                    metrics.strategy_switches = _budget.strategy_switches
                    ctx["execution_budget"] = _budget.to_dict()
                    strategy_nudge = (
                        "（系統策略切換）同一個動作已重複且沒有推進，不可再用相同工具與參數。"
                        f"請重新觀察目前狀態，改用策略「{decision.get('strategy')}」完成原始目標。"
                        "不要向使用者重問已經清楚的需求，也不要宣稱已完成。"
                    )
                    emitter.emit(progress_bus.REPLANNING, message=decision.get("message"))
                    break

                _answer_every_call(provider, messages, calls, answered,
                                   "同一動作重複未推進，任務已停止")
                emitter.emit(progress_bus.FAILED)
                if _is_publish_task(task_profile):
                    msg = _with_written_post(
                        _publish_stall_message(_publish_gate(ctx, task_profile), ctx.get("publish")),
                        typed=typed_texts)
                else:
                    msg = (_blocked_wrapup(ctx)
                           or _wrapup("同一動作重複未推進且策略已用盡")
                           or "這一步一直沒推進，可行方法也已用完；我先停在這裡，沒有假裝完成。")
                return _ret(_envelope(progress.PARTIAL, msg, steps, provider, t0,
                                      context_update=ctx, metrics=metrics))

            # Cancellation between tool calls (§6): abort remaining work cleanly.
            if cancellation.is_cancelled(conversation_id):
                _answer_every_call(provider, messages, calls, answered, "使用者已停止任務")
                emitter.emit(progress_bus.CANCELLED)
                return _ret(_cancel_envelope(steps, provider, t0, ctx, metrics))

        # A strategy switch leaves the calls after it unrun; they are still answered.
        _answer_every_call(provider, messages, calls, answered,
                           "同一動作重複未推進，已改用其他策略，這個動作沒有執行")
        for nudge in round_nudges:
            metrics.nudge("round")
            provider.append_user_nudge(messages, nudge)
        # A lookup that already answered the question (the tool marked its words
        # answer_ready): 「我後天有什麼行程？」 spent a second model round, ~40% of the
        # turn, rephrasing a list that was already the answer. Only a short simple
        # question, only one call, only on the first round, and only a clean success.
        round_steps = steps[-len(calls):] if calls else []
        if (len(calls) == 1 and not round_nudges and round_steps
                and _one_action_done(round_steps[-1])):
            # One action was the whole request and it is done and verified: its own
            # words are the reply. 「把…會議紀錄.txt 改名成 2026會議紀錄.txt」 was renamed in
            # 2 s and then waited 60 s for a model to say so - two free models held the
            # round (free key, accuracy benchmark, 2026-11-09).
            friendly = round_steps[-1].get("answer_text") or round_steps[-1]["summary"]
            emitter.emit(progress_bus.COMPLETED, message=friendly)
            return _ret(_envelope(progress.DONE, friendly, steps, provider, t0,
                                  context_update=ctx, metrics=metrics))
        if (simple_lookup and round_i == 0 and len(calls) == 1 and not round_nudges
                and round_steps and round_steps[-1].get("success")
                and round_steps[-1].get("answer_ready") and round_steps[-1].get("summary")):
            friendly = round_steps[-1].get("answer_text") or round_steps[-1]["summary"]
            emitter.emit(progress_bus.COMPLETED, message=friendly)
            return _ret(_envelope(progress.DONE, friendly, steps, provider, t0,
                                  context_update=ctx, metrics=metrics))
        # Gathering has to end so the deliverable can start. A single request for
        # 「今天的房地產新聞…整理成 Word」 ran nine searches and three fetches before
        # reaching create_document — 39 seconds, and often the step budget was gone
        # before the file was ever written. The identical-signature guard does not see
        # this: every query is different. So the cap is on the tool, not its arguments,
        # and it nudges once rather than stopping — the point is to finish the job, not
        # to abandon it.
        # Only when the user asked for something to be PRODUCED. A pure research
        # question may legitimately want more than four sources, and hurrying it along
        # would be answering a different question than the one asked; the point of the
        # cap is that gathering must yield to producing, which presupposes a產出.
        if gather_nudges < MAX_GATHER_NUDGES and paced_tools:
            overused = _overused_gathering_tool(steps, paced_tools)
            if overused:
                gather_nudges += 1
                metrics.nudge("gather")
                if strategy_nudge:
                    provider.append_user_nudge(messages, strategy_nudge)
                provider.append_user_nudge(
                    messages,
                    f"你已經用 {overused} 蒐集了足夠的資料。不要再搜尋了，"
                    + ("請用手上的內容完成使用者要的產出（例如建立檔案），再回覆。"
                       if wants_deliverable else
                       "請用手上的資料直接、簡短地回答使用者。"))
                emitter.emit(progress_bus.REPLANNING)
                continue
        if strategy_nudge:
            metrics.nudge("strategy")
            provider.append_user_nudge(messages, strategy_nudge)
            continue

        # Execution-budget stop: too many sources failed -> stop honestly rather than
        # keep opening dead sources (§三). Round/time caps stay governed by max_steps.
        if _budget is not None and _budget.source_failures > _budget.max_source_failures:
            emitter.emit(progress_bus.FAILED)
            msg = _wrapup("多個資料來源都打不開或無法使用") \
                or "我試了幾個資料來源都打不開或不能用，先停下來，沒有硬湊資料；你可以給我一個來源或換個方向。"
            return _ret(_envelope(progress.PARTIAL, msg, steps, provider, t0,
                                  context_update=ctx, metrics=metrics))

        if (sum(1 for st in steps if st.get("error_type") == "gathering_limit_reached")
                >= GATHER_REFUSALS_BEFORE_STOP):
            emitter.emit(progress_bus.FAILED)
            msg = (_blocked_wrapup(ctx)
                   or _wrapup("資料蒐集已達上限，繼續搜尋也不會有新進展")
                   or "我查到這裡就沒有新的進展了，先停下來，把手上有的告訴你；"
                      "要我換個方向，或你給我一個線索都可以。")
            return _ret(_envelope(progress.PARTIAL, msg, steps, provider, t0,
                                  context_update=ctx, metrics=metrics))

    emitter.emit(progress_bus.FAILED)
    # Step budget reached. Honest, non-future-tense (§3/§15): never imply the
    # backend keeps working ("請我接續完成"). Publish tasks narrate via the gate.
    if _is_publish_task(task_profile):
        msg = _with_written_post(
            _publish_stall_message(_publish_gate(ctx, task_profile), ctx.get("publish")), typed=typed_texts)
    else:
        msg = (_blocked_wrapup(ctx) or _wrapup("達到單次任務步數上限")
               or _stopped_at_step_limit(steps))
    return _ret(_envelope(progress.PARTIAL, msg, steps, provider, t0,
                          context_update=ctx, metrics=metrics))
