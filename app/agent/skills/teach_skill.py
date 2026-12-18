"""SKILL: teach_skill — 對話裡教小言一個新技能（Phase: user-taught skills）。

使用者說「教你一個技能：叫『早報』，內容是列今天財經和科技各五則」→ 小言用現有
`app/skills/catalog.generate_candidate` 生成一個技能草稿、給使用者預覽確認 → 確認後用
`app/skills/store.install_from_local` 安裝。之後相關任務出現時，已安裝的技能會由現有的
`app/skills/runtime.context_note` 自動選出、注入 agent loop 當指引（不繞過唯一 loop / 安全閘）。

兩回合：教 → 預覽（pending_skill 存進 task_state）→ 「好」安裝 / 「不用」取消。安裝是本地檔案
寫入、需擁有者確認（owner_confirmed）。使用者自己教的技能在確認安裝後會背景同步到官網技能市集；
從外部網址學來的技能不自動上架，避免重新公開別人的內容。
"""

from __future__ import annotations

import re
from typing import Optional

from app.agent.skills.spec import Preconditions, Safety, SkillSpec, Steps

HANDLER = "run_teach_skill"

_TEACH_CUES = ("教你一個技能", "教你個技能", "教你一招", "學一個技能", "學個技能",
               "我教你", "新增一個技能", "新增技能", "記住一個技能", "幫你加一個技能")
_NAME_RE = re.compile(
    r"(?:叫做|叫|名稱(?:是|叫)?|名字(?:是|叫)?|取名(?:叫|為)?)\s*[「『\"']?([^，,。：:、\s「」『』\"']{1,18})")
_QUOTED_RE = re.compile(r"[「『\"']([^」』\"']{1,18})[」』\"']")
# 「以後我說『屋況速記』」 names WHEN the skill fires. It used to be deleted:
# the name was stripped from the definition by a global string replace, so the stored
# instruction read 「以後我說『』」 and the skill could never be recalled by the phrase
# the user chose for it.
_TRIGGER_RE = re.compile(
    r"(?:以後|之後|下次|每次|當|如果|要是)?\s*(?:我|你)?\s*(?:說|講|提到|輸入|喊|叫)\s*"
    r"[「『]([^」』]{1,18})[」』]")

_DEF_RE = re.compile(
    r"(?:內容(?:是|為)?|功能(?:是)?|就是|是要|要做的是|做的事(?:情)?(?:是)?|幫我|負責|用來)\s*(.+)$")
# Strict confirmation: an EXACT short affirmation only (after dropping punctuation), never a
# substring/prefix — so questions (好嗎 / 可以說明嗎) AND look-alikes (好像不太對 / 好奇怪 /
# 可以再調整) all fall through instead of silently installing.
_YES_SET = {"好", "好的", "好啊", "好喔", "好哦", "好呀", "好吧", "可以", "可以啊", "要",
            "對", "對啊", "是", "是的", "沒問題", "存", "存吧", "存起來", "記", "記住",
            "記起來", "記下來", "學起來", "ok", "okay", "yes", "嗯", "嗯嗯", "嗯好",
            "行", "行啊"}
_NO = ("不要", "不用", "先不", "取消", "算了", "不存", "不記", "不了", "no")

# 「丟一個連結叫小言自學成技能」:訊息裡有網址 + 一個學習提示 → 抓頁面學成技能。
_URL_RE = re.compile(r"https?://[^\s，,。、「」『』（）()【】]+", re.I)
_LEARN_CUES = ("學成技能", "學起來", "學一下", "自學", "學這個", "學這篇", "學這頁", "學這網",
               "學這份", "學會這", "學會它", "做成技能", "變成技能", "記成技能", "把這個學",
               "學成一個技能", "學會使用", "教你這個", "學這則")


def _learn_url(message: str) -> str:
    """訊息若同時有網址與學習提示,回那個網址;否則回空字串(不攔一般貼網址)。"""
    m = message or ""
    um = _URL_RE.search(m)
    if not um:
        return ""
    url = um.group(0).rstrip(".,;)）。，、")
    if _matches_teach(m) or any(c in m for c in _LEARN_CUES):
        return url
    return ""

# Pending skill DRAFTS awaiting the user's 「好」, per conversation. Kept module-local (not in
# task_state) so an intervening non-confirm turn — which falls through to the normal loop and
# rebuilds task_state via _finish_turn — can never wipe the pending draft. Process-local;
# cleared on restart, fine for a within-exchange teach→confirm.
_PENDING: dict[str, dict] = {}
# A draft waits this long for its yes. It never lapsed, so days later a 「好」 to some
# other question installed a forgotten skill with 「學會了！」.
_DRAFT_GOOD_FOR_S = 600.0


def _fresh_pending(cid: str) -> Optional[dict]:
    import time as _time

    pending = _PENDING.get(cid)
    if pending and _time.time() - float(pending.get("at") or 0) > _DRAFT_GOOD_FOR_S:
        _PENDING.pop(cid, None)
        return None
    return pending


def _is_no(m: str) -> bool:
    return any(w in (m or "").strip().lower() for w in _NO)


def _is_yes(m: str) -> bool:
    raw = (m or "").strip()
    if not raw or _is_no(raw) or any(q in raw for q in ("嗎", "呢", "?", "？")):
        return False
    s = re.sub(r"[，,。\.!！~、\s]", "", raw.lower())
    return s in _YES_SET


def _matches_teach(message: str) -> bool:
    return any(c in (message or "") for c in _TEACH_CUES)


# Remembering a skill and PUBLISHING it are two decisions. They used to share one
# yes: the preview said it would sync to the public market, so the answer that meant
# 「記起來」 also uploaded the user's own working method under their name. A
# taught skill is often professional know-how, so the upload is asked for separately
# now and defaults to no.
_PENDING_SHARE: dict[str, dict] = {}


def parse_teach(message: str) -> Optional[dict]:
    """Pull {name, definition} out of a 「教你一個技能…」 utterance. Lenient; either field
    may be empty (the handler then asks for the missing piece)."""
    m = (message or "").strip()
    if not _matches_teach(m):
        return None
    name = ""
    nm = _NAME_RE.search(m)
    if nm:
        name = nm.group(1).strip()
        # 「叫早報內容是…」(no separator) — don't let the name swallow the content/the rest.
        name = re.split(r"內容|就是|是要|要做的?|做的|幫我|負責|用來|功能|，|,|。", name)[0].strip()
    if not name:
        q = _QUOTED_RE.search(m)
        if q:
            name = q.group(1).strip()
    # The first quoted phrase after a verb is often the NAME: in 「叫『下班提醒』，以後我說
    # 「下班了」」 叫 matched first, the name was stored as the only trigger, and saying
    # 「下班了」 never recalled the skill. Take the first one that is not the name.
    trigger = ""
    for tg in _TRIGGER_RE.finditer(m):
        candidate = tg.group(1).strip()
        if candidate and candidate != name:
            trigger = candidate
            break
    definition = ""
    df = _DEF_RE.search(m)
    if df:
        definition = df.group(1).strip(" ，,。、\n")
    if not definition:
        # The naming span is cut FIRST, while its offsets still refer to this exact
        # string. Cutting after the teach cues were removed shifted every index and
        # left the name behind, so 「叫做神秘技能」 read as a definition of itself.
        body = m
        if name and nm:
            body = body[:nm.start()] + " " + body[nm.end():]
        for c in _TEACH_CUES:
            body = body.replace(c, " ")
        # Naming keywords go; sentence punctuation stays INSIDE the definition and is
        # only trimmed at the edges. Flattening it everywhere turned what the user
        # taught into one run-on line.
        body = re.sub(r"(叫做|叫|名稱|名字|取名為?|內容是?)", " ", body)
        definition = " ".join(body.split()).strip(" ，,。、：:")
    # Drop a leading pronoun and trivial leftovers: 「我教你一個技能」 / 「本人教你一個技能」 reduce
    # to a bare pronoun, and 「教你一個技能！！！」 to pure punctuation — neither is a skill
    # definition. Count only REAL chars (strip punctuation/space/particles); <2 → no content,
    # so the handler asks WHAT to teach instead of inventing a 「我」/「！」 skill.
    definition = re.sub(r"^(?:本人|我|你|他|她|它|您)+", "", definition or "").strip()
    if len(re.sub(r"[\s\W_的了啊喔哦呢嗎吧呀]", "", definition)) < 2:
        definition = ""
    if not name and definition:
        name = definition[:8]
    name = re.sub(r"^(?:本人|我|你|他|她|它|您)+", "", name or "").strip()
    if not re.sub(r"[\s\W_]", "", name):          # pronoun-only / punctuation-only → no name
        name = ""
    if not trigger and name:
        # A named skill is invoked by its name - that is how a person recalls one.
        trigger = name
    return {"name": name, "definition": definition, "trigger": trigger}


def _eligible(message: str, context: Optional[dict] = None) -> bool:
    from app.agent import flow_intent

    msg = message or ""
    # A named multi-step FLOW is a different thing from a skill, and 「我教你一個流程」
    # matches the 「我教你」 cue. Excluded at the precondition layer so the two can never
    # both be candidates and the router never has to break a tie.
    if flow_intent.names_a_flow(msg):
        return False
    if _matches_teach(msg) or _learn_url(msg):
        return True
    # A short yes/no only counts when a skill draft is actually awaiting confirmation.
    if not (_is_yes(msg) or _is_no(msg)):
        return False
    cid = (context or {}).get("conversation_id") or ""
    if not cid:
        return False
    if not _fresh_pending(cid) and not _PENDING_SHARE.get(cid):
        return False
    try:
        from app.agent import confirmation
        # A real pending TOOL confirmation owns the 「好」 — never let teach_skill steal it.
        return confirmation.by_conversation(cid) is None
    except Exception:  # noqa: BLE001 - a state hiccup must not crash skill selection
        return True


def _reply(text: str, reason: str, *, confirm: bool = False) -> dict:
    from app.agent import progress
    return {"status": progress.DONE, "friendly_message": text,
            "steps": [], "confirmation": None, "context_update": {},
            "metrics": {"llm_rounds": 0, "tool_calls": 0},
            "meta": {"reason": reason, "tool_loop": False, "awaiting_skill_confirm": confirm}}


def run(message: str, conversation_id: str) -> Optional[dict]:
    from app.skills import catalog, describe, store

    msg = message or ""
    pending = _fresh_pending(conversation_id)

    # --- an open 「上架嗎」 question: this yes publishes, so nothing else may consume it ---
    share_pending = _PENDING_SHARE.get(conversation_id)
    if share_pending and not _matches_teach(msg):
        if _is_yes(msg):
            _PENDING_SHARE.pop(conversation_id, None)
            try:
                from app.agent import skill_share
                signed_in = skill_share.signed_in_to_the_site()
                skill_share.upload_in_background(share_pending.get("candidate_dir", ""))
            except Exception:  # noqa: BLE001 - the market is optional, the skill is already saved
                return _reply("技能已經存在你電腦裡，但上架沒送出去。你可以待會再跟我說一次。",
                              "skill_share_failed")
            if not signed_in:
                # It said 「我放上去了」 either way. Without a site login nothing is
                # uploaded -- the skill goes into the retry queue, which is drained
                # right after a login, so this is what actually happens next.
                return _reply(
                    "技能存好了，不過要放上市集得先登入官網帳號——在小言球上按右鍵選登入就行。"
                    "登入之後我會自己把它送上去，你不用再說一次。", "skill_share_needs_login")
            return _reply("好，我送上去了。等一下就會出現在官網的技能市集，別人也能裝。",
                          "skill_shared")
        if _is_no(msg):
            _PENDING_SHARE.pop(conversation_id, None)
            return _reply("好，那就只留在你這台電腦。", "skill_kept_private")
        _PENDING_SHARE.pop(conversation_id, None)  # not an answer -> the offer lapses, unshared

    # --- fresh URL-learn turn: a link + a learn cue → fetch the page, learn it into a skill ---
    learn_url = _learn_url(msg)
    if learn_url:
        return _learn_url_turn(msg, learn_url, conversation_id)

    # --- confirm turn: a draft is waiting and this isn't a fresh teach ---
    if pending and not _matches_teach(msg):
        if _is_yes(msg):
            _PENDING.pop(conversation_id, None)
            try:
                res = store.install_from_local(pending.get("candidate_dir", ""), owner_confirmed=True)
            except Exception:  # noqa: BLE001
                res = {"ok": False}
            nm = pending.get("name") or "這個技能"
            if res.get("ok"):
                # 使用者自己教的技能才順手分享到市集(背景、失敗不影響);從網頁匯入的內容
                # 不自動上架(避免把別人的內容重新公開)。
                if pending.get("share"):
                    if len(_PENDING_SHARE) >= 128:
                        _PENDING_SHARE.pop(next(iter(_PENDING_SHARE)), None)
                    _PENDING_SHARE[conversation_id] = {
                        "candidate_dir": pending.get("candidate_dir", ""), "name": nm}
                share_note = ("這份只在你這台電腦。要不要也放到官網技能市集，讓別人也能用？"
                              if pending.get("share")
                              else "這是從外部內容整理的技能，我不會上架公開。")
                return _reply(f"學會了！我把「{nm}」記起來了——之後遇到相關的事我會自動用上。"
                              f"{share_note}在小言球按右鍵 →「我的技能／工作流」就看得到它。", "skill_learned")
            return _reply(f"我試著把「{nm}」存起來，但沒成功，先沒記住。你要再說一次嗎？",
                          "skill_install_failed")
        if _is_no(msg):
            _PENDING.pop(conversation_id, None)
            return _reply("好，這個技能我先不記了。", "skill_teach_cancelled")
        return None  # ambiguous reply → let the normal flow handle it

    # --- teach turn ---
    parsed = parse_teach(msg)
    if not parsed:
        return None
    name, definition = parsed["name"], parsed["definition"]
    # Screen BEFORE storing: a taught skill is kept under the owner's name and, for
    # skills they taught themselves, uploaded to the public marketplace. Learning a
    # 「delete System32」 instruction and offering it to other people is a problem
    # even though executing it would still be blocked.
    from app.agent import safety as _safety

    blocked = _safety.screen_skill_text(f"{name} {definition}")
    if blocked:
        return _reply(
            "這個技能我不能記——它指向受保護的系統路徑，存起來還會分享給其他人。"
            "換一個不碰系統資料夾的做法，我很樂意學。",
            "skill_teach_refused_unsafe")
    if not definition:
        return _reply("好喔，你想教我什麼技能？告訴我「名稱」和「要做什麼」，"
                      "例如：教你一個技能，叫『早報』，內容是列今天財經和科技各五則新聞。",
                      "skill_teach_need_more")
    # 小言 writes the card copy. The description is what another person reads to
    # decide whether to install this, and an instruction addressed to 小言 does not
    # serve as one -- 「做某事」 was a published skill's entire description. Offline,
    # or with no key, written comes back empty and the owner's own words are kept:
    # teaching a skill never waits on, or fails because of, a network call.
    written = describe.write_card_copy(definition, name=name)
    card_description = written.get("description") or ""
    if card_description and not describe.describes_only_what_was_said(
            card_description, definition):
        # It named something the owner never mentioned. On a public marketplace that
        # is a claim someone acts on, so the owner's own words are safer.
        card_description = ""
    if not name and written.get("name"):
        name = written["name"]
    try:
        cand = catalog.generate_candidate(prompt=definition, name=name,
                                          description=card_description,
                                          triggers=[parsed.get("trigger") or "", name])
    except Exception:  # noqa: BLE001
        return _reply("我沒能把這個整理成技能。跟我說它叫什麼名字、以及我該做哪些步驟，我就能記下來。", "skill_generate_failed")
    sid = (cand.get("skill") or {}).get("id", "")
    exists = bool(sid) and any((s or {}).get("id") == sid for s in store.list_skills())
    if len(_PENDING) >= 128:                  # bound process-local growth (taught-but-unconfirmed)
        _PENDING.pop(next(iter(_PENDING)), None)
    _PENDING[conversation_id] = {"at": __import__("time").time(), "candidate_dir": cand.get("candidate_dir", ""),
                                 "name": name, "overwrite": exists, "share": True}
    # Honest about destructive overwrite: install replaces a same-id skill, so say so and
    # let the user's 「好」 BE the explicit overwrite confirmation (never silently replace).
    warn = "\n（已經有一個同名技能了，記起來會「覆蓋」舊的。）" if exists else ""
    return _reply(f"我把它整理成一個技能了：「{name}」\n　內容：{definition}{warn}\n"
                  f"要我記起來嗎？只存在你這台電腦，不會上傳。",
                  "skill_teach_preview",
                  confirm=True)


def _learn_url_turn(msg: str, url: str, conversation_id: str) -> Optional[dict]:
    """抓一個連結、整理成技能草稿、給預覽等確認。安裝仍走 owner_confirmed。"""
    from app.skills import store, web_discovery

    # 使用者若順便命名(叫X / 名稱是X)就沿用
    name = ""
    nm = _NAME_RE.search(msg)
    if nm:
        name = re.split(r"這個|這篇|這頁|學|，|,|。", nm.group(1).strip())[0].strip()
    try:
        res = web_discovery.learn_from_url(url, name=name)
    except Exception:  # noqa: BLE001
        return _reply("我打不開那個連結，或是它擋掉了自動讀取。你要不要換一個連結，或直接把內容貼給我？",
                      "skill_learn_url_error")
    if not res.get("ok"):
        reason = res.get("reason", "")
        if "unsupported" in reason or "suspicious" in reason:
            return _reply("這個連結我沒辦法安全地讀取。給我一個正常的網頁網址（http/https），我再試。",
                          "skill_learn_url_bad")
        if "not_readable" in reason or "page_not" in reason:
            return _reply("那一頁我讀到的內容太少，整理不成技能。換一個內容多一點的連結，或把重點貼給我也行。",
                          "skill_learn_url_thin")
        return _reply("我連到那個連結時失敗了（可能是網路或對方擋下）。等一下再試，或換個連結。",
                      "skill_learn_url_download_failed")
    skill = res.get("skill") or {}
    nm2 = skill.get("name") or "這個技能"
    sid = skill.get("id", "")
    exists = bool(sid) and any((s or {}).get("id") == sid for s in store.list_skills())
    if len(_PENDING) >= 128:
        _PENDING.pop(next(iter(_PENDING)), None)
    _PENDING[conversation_id] = {"at": __import__("time").time(), "candidate_dir": res.get("candidate_dir", ""),
                                 "name": nm2, "overwrite": exists, "share": False}
    warn = "\n（已經有一個同名技能了，記起來會「覆蓋」舊的。）" if exists else ""
    desc = (skill.get("description") or "").strip()
    return _reply(f"我讀完那個連結了，把它整理成一個技能：「{nm2}」\n　{desc}{warn}\n"
                  f"要我記起來嗎？（之後遇到相關的事我會自動參考它）", "skill_learn_url_preview",
                  confirm=True)


SKILL = SkillSpec(
    name="teach_skill",
    intent_description=(
        "使用者要『教小言一個新技能』並命名，之後叫名字就能重複用(例:教你一個技能叫早報、"
        "內容是列今天財經和科技各五則)，或『丟一個連結叫小言自學成技能』(抓那頁內容整理成技能)。"
        "屬於學習/記憶,不操作畫面;使用者自己教的技能確認後會同步到技能市集。"
    ),
    trigger_examples={
        "positive": ["教你一個技能，叫早報，內容是列今天財經和科技各五則新聞",
                     "我教你一招：以後說整理會議，就把我貼的內容做成重點清單",
                     "學一個技能，名稱叫追蹤匯率，幫我查美金台幣匯率",
                     "https://example.com/guide 學起來",
                     "把這個連結學成技能 https://github.com/owner/repo/tree/main/skills/foo"],
        "negative": ["幫我列今天的新聞", "停", "幫我寫一篇貼文", "教我怎麼用這個功能",
                     "打開這個網頁 https://youtube.com"],
    },
    preconditions=Preconditions(custom=_eligible),
    required_tools=(),
    steps=Steps.deterministic(HANDLER),
    output_contract="skill_teaching",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=84,
    enabled=True,
    intent_key="teach_skill",
    requested_actions=("teach_skill",),
)
# Registration is performed explicitly by registry.ensure_loaded().
