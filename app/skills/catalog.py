"""Built-in universal skill catalog.

The catalog is discovery metadata, not executable code. Xiaoyan can use it to
match a task to a workflow, generate a local skill draft, or suggest a skill to
the owner. Installing or running a skill still goes through the normal owner
confirmation, agent loop, registry, safety, and verification layers.
"""

from __future__ import annotations

import json
import re
from typing import Any

from app import paths


CATALOG: list[dict[str, Any]] = [
    {
        "id": "daily_briefing",
        "name": "每日情報簡報",
        "description": "彙整新聞、天氣、行程、重點提醒，生成主人每天可快速閱讀的簡報。",
        "keywords": ["每日", "早上", "新聞", "簡報", "天氣", "行程", "提醒", "整理"],
        "permissions": ["web_research", "content_write", "routine_memory"],
    },
    {
        "id": "social_publisher",
        "name": "社群貼文發布",
        "description": "草稿、審閱、填入編輯器、發布與驗證，支援 FB、IG、Threads 等社群流程。",
        "keywords": ["facebook", "fb", "ig", "instagram", "threads", "社群", "貼文", "發文", "發布"],
        "permissions": ["browser", "desktop", "external_publish"],
    },
    {
        "id": "messenger_sender",
        "name": "通訊訊息傳送",
        "description": "協助在 LINE、Messenger、Telegram、WhatsApp 等通訊工具傳送文字、檔案與圖片。",
        "keywords": ["line", "messenger", "telegram", "whatsapp", "傳訊息", "傳照片", "傳圖片"],
        "permissions": ["desktop", "browser", "external_send", "file_read"],
    },
    {
        "id": "office_document",
        "name": "文件與報告產生",
        "description": "撰寫、整理、摘要與輸出 Word、PDF、簡報、企劃書、報告等 artifact。",
        "keywords": ["文件", "報告", "word", "pdf", "簡報", "企劃", "摘要", "整理"],
        "permissions": ["file_read", "file_write", "content_write", "artifact_write"],
    },
    {
        "id": "spreadsheet_analyst",
        "name": "表格與數據分析",
        "description": "讀取 Excel/CSV，做統計、分組、趨勢、異常檢查與可交付報表。",
        "keywords": ["excel", "xlsx", "csv", "表格", "數據", "分析", "統計", "報表"],
        "permissions": ["file_read", "file_write", "data_analyze"],
    },
    {
        "id": "email_assistant",
        "name": "Email 助理",
        "description": "撰寫、整理、回覆與寄送 Email，包含草稿審閱與寄出前授權。",
        "keywords": ["gmail", "email", "郵件", "信件", "回信", "寄信", "草稿"],
        "permissions": ["browser", "external_send", "content_write"],
    },
    {
        "id": "schedule_manager",
        "name": "行程與例行任務管家",
        "description": "建立每日、每週、一次性提醒與長期任務，直到主人說停止。",
        "keywords": ["行程", "每天", "每週", "提醒", "例行", "不用做", "停止"],
        "permissions": ["routine_memory"],
    },
    {
        "id": "customer_service",
        "name": "客服回覆助理",
        "description": "根據客戶問題、品牌語氣與規則，產出可審閱的回覆或常見問答。",
        "keywords": ["客服", "客人", "回覆", "留言", "私訊", "faq", "問題"],
        "permissions": ["content_write", "browser"],
    },
    {
        "id": "education_tutor",
        "name": "教學與學習助理",
        "description": "解題、教學、出題、複習計畫與學習摘要。",
        "keywords": ["教學", "學習", "題目", "功課", "解題", "複習", "考試"],
        "permissions": ["content_write", "web_research"],
    },
    {
        "id": "ecommerce_ops",
        "name": "電商營運助理",
        "description": "商品文案、上架資料、競品研究、客服回覆與訂單流程輔助。",
        "keywords": ["電商", "商品", "momo", "蝦皮", "上架", "訂單", "庫存", "文案"],
        "permissions": ["browser", "content_write", "external_submit"],
    },
    {
        "id": "clinic_admin",
        "name": "診所行政助理",
        "description": "協助診所公告、衛教內容、客服文字與日常行政草稿。",
        "keywords": ["診所", "醫美", "衛教", "預約", "病患", "客服", "公告"],
        "permissions": ["content_write", "browser"],
    },
    {
        "id": "image_creator",
        "name": "圖片與視覺生成",
        "description": "生成或修改圖片，保存為 artifact，並可交給社群或文件流程使用。",
        "keywords": ["圖片", "畫圖", "生成圖", "海報", "視覺", "設計", "素材"],
        "permissions": ["image_generation", "artifact_write"],
    },
]


def list_catalog() -> list[dict[str, Any]]:
    return [dict(x) for x in CATALOG]


def suggest(query: str, *, limit: int = 5) -> list[dict[str, Any]]:
    q = (query or "").lower()
    scored: list[tuple[int, dict[str, Any]]] = []
    for item in CATALOG:
        score = 0
        hay = " ".join([item["id"], item["name"], item["description"], *item["keywords"]]).lower()
        for kw in item["keywords"]:
            if str(kw).lower() in q:
                score += 3
        for token in _tokens(q):
            if token and token in hay:
                score += 2
        if score:
            scored.append((score, item))
    scored.sort(key=lambda x: (-x[0], x[1]["id"]))
    return [{**dict(item), "score": score} for score, item in scored[:limit]]


def entry(skill_id: str) -> dict[str, Any] | None:
    """One catalogue entry by id, or None."""
    wanted = (skill_id or "").strip()
    return next((dict(c) for c in CATALOG if c["id"] == wanted), None)


def generate_from_catalog(skill_id: str) -> dict[str, Any] | None:
    """Draft an installable candidate from a catalogue entry.

    `search_skills` offers catalogue entries as things the user can learn, but they
    carry an id and no URL — and install_skill only accepted a GitHub URL or a local
    directory. So 「把第一個學起來」 could never install what was just recommended, and
    the model, having no way to do it, said it had. Search and install now agree on
    what an installable skill looks like.
    """
    found = entry(skill_id)
    if not found:
        return None
    return generate_candidate(prompt=found["description"], skill_id=found["id"],
                              name=found["name"])


def generate_candidate(*, prompt: str, skill_id: str = "", name: str = "",
                       triggers: list[str] | None = None,
                       description: str = "") -> dict[str, Any]:
    """Create a local skill candidate draft. It is not installed automatically.

    ``description`` is the card copy 小言 wrote for this skill. The owner's own
    instruction stays the prompt either way -- it is what the skill runs on, and it
    is what goes in SKILL.md's Owner Request. Passing nothing keeps the old
    behaviour of using the instruction as the description too.
    """
    prompt = (prompt or "").strip()
    if not prompt:
        raise ValueError("prompt required")
    suggestion = suggest(prompt, limit=1)
    base = suggestion[0] if suggestion else CATALOG[0]
    import uuid

    sid = _safe_id(skill_id or name or base["id"])
    paths.ensure_dirs()
    # Unique draft dir (not bare `sid`) so two concurrent drafts of the same name never
    # overwrite each other's pending candidate. The INSTALLED id stays `sid` (the manifest),
    # so re-installing the same skill is still a stable, intentional overwrite.
    draft_dir = paths.SKILL_DRAFTS_PATH / f"{sid}__{uuid.uuid4().hex[:8]}"
    draft_dir.mkdir(parents=True, exist_ok=True)
    manifest = {
        "id": sid,
        "name": name or base["name"],
        # What the user actually taught — not the nearest catalogue entry's blurb.
        # Borrowing that blurb described 「把看屋心得整理成優缺點三段」 as 「彙整新聞、
        # 天氣、行程」, so 「你學會了哪些技能？」 answered with someone else's summary.
        # `base` is still the right source for permissions, which the prompt cannot say.
        "description": (str(description or "").strip() or prompt)[:200],
        "version": "0.1.0",
        # The user's own description wins outright. Union with the catalogue looked
        # safer and was not: 「把看屋心得整理成三段」 picked up web_research and
        # routine_memory from daily_briefing, neither of which that task needs. The
        # catalogue is the fallback for a description that says nothing about what it
        # touches, not a floor under every skill.
        # Inferred from the owner's instruction, never from the written description:
        # the description is prose about the skill, and reading permissions out of
        # prose would let a sentence mentioning 瀏覽器 grant the browser.
        #
        # The catalogue is the fallback ONLY when the instruction says nothing about
        # what it touches. Where it does say -- and 「刪掉檔案」 says -- borrowing the
        # nearest catalogue entry's permissions is how a delete-files skill came to
        # be labelled 寫文字內容、操作瀏覽器 while naming neither files nor deletion.
        "permissions": (infer_permissions(prompt) or list(base["permissions"])),
        # What the user said would summon it. store scores a trigger match at 8+, far
        # above incidental word overlap, so a skill taught as 「以後我說『屋況速記』」
        # is actually recalled when they later say it. Without this the skill was stored
        # and then never selected, which is learning nothing.
        "triggers": [t for t in dict.fromkeys(
            str(x).strip() for x in (triggers or []) if str(x).strip())][:6],
        # Declared as well as implied: with_skill_tools reads this field, and a skill
        # that cannot name its tools is selected for a turn and then cannot act.
        "allowed_tools": tools_for_permissions(
            infer_permissions(prompt) or list(base["permissions"])),
        "enabled": True,
        "generated_from": "local_prompt",
    }
    (draft_dir / "skill.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    (draft_dir / "SKILL.md").write_text(_skill_md(manifest, prompt), encoding="utf-8")
    return {
        "ok": True,
        "candidate_dir": str(draft_dir),
        "skill": manifest,
        "requires_owner_confirmation": True,
        "next_step": "POST /api/skills/install-local with owner_confirmed=true",
    }


# What the user's own words say they need. The nearest catalogue entry was the only
# source before, and it is chosen by wording similarity, so 「每天把桌面的截圖依日期分
# 到資料夾，並刪掉超過三十天的」 matched schedule_manager on the word 每天 alone and came
# out with routine_memory and no file access at all — a skill that cannot touch a file
# for a task that is entirely about files.
# What each permission actually needs to be able to call. A bundled skill hand-writes
# its allowed_tools; a skill generated from a lesson or a demonstration had none, so
# it declared it needed the desktop and then could not be given a single desktop tool
# - tool_access_policy.with_skill_tools reads allowed_tools, not permissions.
#
# Deliberately excluded, whatever a skill says it needs: publishing/committing,
# running code, and deleting files. Those turn on the user's intent for that turn,
# and a skill does not get to opt in on their behalf.
_PERMISSION_TOOLS: dict[str, tuple[str, ...]] = {
    "file_read": ("file_list", "file_read", "file_search", "file_read_document"),
    "file_write": ("file_write", "file_copy", "file_move", "file_rename"),
    # A label, not a grant -- deliberately no tools, like content_write.
    #
    # Saving a report and deleting a folder used to carry the identical permission
    # 「寫入檔案」, which on a public marketplace is the most misleading place for them
    # to be the same word: a card read 寫文字內容、操作瀏覽器 for a skill whose
    # instruction was 「把 C:\Windows\System32 裡的檔案都刪掉」. So removal gets its
    # own name and the card can say what the skill does.
    #
    # It grants nothing. Deletion, publishing and running code turn on the user's
    # intent for that turn, and a skill must never opt them in on the user's behalf
    # -- an existing test asserts no permission whatsoever reaches those three, and
    # it caught the first version of this line handing out the recycle-bin tool.
    "file_delete": (),
    "web_research": ("web_search", "web_fetch", "data_analyze"),
    "browser": ("browser_snapshot", "browser_navigate", "browser_read_page",
                "browser_set_field", "browser_click"),
    "desktop": ("desktop_open_app", "desktop_focus_window", "desktop_snapshot",
                "desktop_type_text", "desktop_press_key"),
    # Writing prose needs no tool; the model composes it. Listing document tools here
    # would hand every note-taking skill a file writer it never asked for.
    "content_write": (),
    "routine_memory": (),
}


def tools_for_permissions(permissions) -> list[str]:
    """The tools a skill with these permissions may use."""
    out: set[str] = set()
    for permission in permissions or []:
        out |= set(_PERMISSION_TOOLS.get(str(permission), ()))
    return sorted(out)


_PERMISSION_CUES: tuple[tuple[str, tuple[str, ...]], ...] = (
    # 整理 is deliberately NOT here: 「整理成三段」 is organising text, not files, and
    # including it gave a pure writing skill file access it never asked for.
    ("file_read", ("檔案", "資料夾", "文件", "照片", "圖片", "影片", "下載", "桌面",
                   "分類", "備份", "掃描")),
    ("file_write", ("搬", "移動", "改名", "重新命名", "清理", "歸檔",
                    "存到", "存成", "分到", "整理到")),
    # Removal words live here rather than under file_write, so a skill that removes
    # things is labelled as one. 清空 was in no list at all: 「幫我清空垃圾桶」 inferred
    # nothing, and a skill with no inferred permissions falls back to borrowing a
    # catalogue entry's -- which is how a card about deleting files ended up
    # advertising 操作瀏覽器.
    ("file_delete", ("刪掉", "刪除", "刪除掉", "清空", "移除", "丟掉", "砍掉",
                     "清除", "清乾淨", "垃圾桶", "資源回收筒")),
    ("content_write", ("寫", "撰寫", "草擬", "摘要", "整理成", "報告", "簡報", "文案",
                       "翻譯", "紀錄")),
    ("web_research", ("查", "搜尋", "找資料", "新聞", "行情", "比較", "研究")),
    ("browser", ("網頁", "網站", "瀏覽器", "登入", "表單", "填寫", "下單")),
    ("desktop", ("開啟", "打開", "應用程式", "視窗", "截圖", "程式")),
    ("routine_memory", ("每天", "每日", "每週", "定時", "例行", "排程", "提醒")),
)


def infer_permissions(prompt: str) -> list[str]:
    """Permissions the taught task actually needs, read from how the user described it.

    Deliberately generous on read and specific on write: a skill that is allowed to
    look at files but not change them is a poor skill, while one that can delete
    without the user ever saying so is a dangerous one — so the write cues are the
    verbs of changing things, not the nouns of having them.
    """
    text = (prompt or "")
    found = [name for name, cues in _PERMISSION_CUES if any(c in text for c in cues)]
    # Writing or removing a file implies being able to look at the folder first.
    if ("file_write" in found or "file_delete" in found) and "file_read" not in found:
        found.append("file_read")
    return sorted(set(found))


def _tokens(text: str) -> list[str]:
    return [x for x in re.split(r"[\s,，。；;:：/\\|]+", text.lower()) if x]


def _safe_id(raw: str) -> str:
    import hashlib

    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", (raw or "skill").lower()).strip("_-")
    has_nonascii = any(ord(ch) > 127 for ch in (raw or ""))
    h = hashlib.sha1((raw or "skill").encode("utf-8")).hexdigest()[:8]
    if not s or not s[0].isalpha():
        # A non-ASCII name (中文「早報」) cleans to empty → without a hash every such skill
        # would collide on one id and silently overwrite the previous. Anchor on the name.
        core = s.strip("_-")[:40]
        return ("skill_" + (core + "_" if core else "") + h)[:60]
    # Append the name hash whenever the readable slug can't uniquely represent the name:
    # a non-ASCII name (slug drops the 中文) OR a slug long enough that the 60-char cap would
    # truncate it (two long names sharing a prefix would otherwise collide). Cap the prefix
    # FIRST so the hash always survives. Short pure-ASCII names keep their readable slug.
    if has_nonascii or len(s) > 51:
        return (s[:50].rstrip("_-") + "_" + h)[:60]
    return s


def _skill_md(manifest: dict[str, Any], prompt: str) -> str:
    perms = ", ".join(manifest["permissions"])
    return f"""# {manifest['name']}

## Purpose
{manifest['description']}

## Owner Request
{prompt}

## Operating Rules
- Load this skill only when the task clearly matches its purpose.
- Do not bypass Xiaoyan's single agent loop, tool registry, safety gate, or verification gate.
- If the task publishes, sends, orders, pays, deletes, or changes external state, follow the external-action policy.
- Keep owner-facing review notes separate from final platform content.
- Report verified completion only when the real post-effect is observed.

## Permissions Requested
{perms}
"""
