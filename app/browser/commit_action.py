"""Primary commit-action detection (開發指令 §5) — find the real publish/submit
button generically, scored. No per-site selector or fixed flow.

Pure scoring helpers (testable); the worker uses them over the snapshot registry.
"""

from __future__ import annotations

# Words that name a primary commit action, by action_type.
COMMIT_WORDS = {
    # 分享: Instagram's last step (a feed's other 分享 buttons rank below 發佈, and the
    # press always asks first, naming the button).
    "publish": ("發布", "發佈", "發文", "貼文", "公開", "publish", "post", "share", "tweet",
                "張貼", "儲存並發布", "發出", "po文", "分享"),
    "submit": ("送出", "提交", "submit", "送出去", "確認送出"),
    "schedule": ("排程", "預約發布", "schedule", "排定發布", "定時發布"),
    "save": ("儲存", "save", "保存"),
}
_ALL_COMMIT = tuple(w for ws in COMMIT_WORDS.values() for w in ws)

# Never treat these as the commit action (destructive / cancel).
DESTRUCTIVE_WORDS = ("刪除", "delete", "discard", "捨棄", "丟棄", "移除", "remove",
                     "取消", "cancel", "清除", "重設", "reset", "返回", "上一步")


def _matches(name: str, words) -> bool:
    n = (name or "").lower()
    return any(w.lower() in n for w in words)


def is_destructive(name: str) -> bool:
    return _matches(name, DESTRUCTIVE_WORDS)


# The way INTO a composer, not out of it: 「新貼文」 (Instagram), 「建立貼文」, 「新串文」
# (Threads) start a post. Instagram's 新貼文 link was ranked its publish button.
_ENTRY_WORDS = ("新貼文", "建立貼文", "新增貼文", "撰寫貼文", "新串文", "建立限時動態",
                "create post", "new post", "new thread")


def score_commit_candidate(name: str, role: str, *, enabled: bool = True,
                           visible: bool = True, action_type: str = "publish") -> float:
    """0..1 confidence that this element is the primary commit action."""
    if is_destructive(name) or _matches(name, _ENTRY_WORDS):
        return 0.0
    if role not in ("button", "link", "menuitem"):
        # still allow, but penalize non-button roles
        base_role = 0.4
    else:
        base_role = 1.0
    words = COMMIT_WORDS.get(action_type, COMMIT_WORDS["publish"])
    score = 0.0
    n = (name or "").strip().lower()
    if n and any(n == w.lower() for w in words):
        score = 0.95                      # exact match
    elif len(n) > 10:
        # A publish button names the act in a few words (發佈 / 發佈貼文 / 分享 / Post now).
        # A long label that merely contains one - 「對王大明的這則貼文採取的動作」, the menu
        # on someone else's post - was ranked Facebook's primary publish button (2026-10-19).
        return 0.0
    elif _matches(name, words):
        score = 0.8                       # contains a commit word for this type
    elif _matches(name, _ALL_COMMIT):
        score = 0.55                      # a commit word, but for another type
    else:
        return 0.0
    if n in ("分享", "share"):
        # Instagram's last step, but also every post's own share button on a feed: it
        # wins only where no real publish word is on the page.
        score = min(score, 0.7)
    score *= base_role
    if not enabled:
        score *= 0.4
    if not visible:
        score *= 0.5
    return round(min(score, 1.0), 3)


def rank_commit_candidates(records: list[dict], action_type: str = "publish") -> list[dict]:
    """records: snapshot rows with name/role/enabled/visible/ref. Returns scored,
    sorted, non-destructive commit candidates with a `primary` flag on the best."""
    scored = []
    for rec in records:
        name = rec.get("name") or rec.get("text") or ""
        conf = score_commit_candidate(name, rec.get("role", ""),
                                      enabled=rec.get("enabled", True),
                                      visible=rec.get("visible", True),
                                      action_type=action_type)
        if conf <= 0:
            continue
        scored.append({"ref": rec.get("ref"), "role": rec.get("role"), "name": name,
                       "visible": bool(rec.get("visible", True)),
                       "enabled": bool(rec.get("enabled", True)),
                       "destructive": False, "confidence": conf})
    scored.sort(key=lambda c: c["confidence"], reverse=True)
    for i, c in enumerate(scored):
        c["primary"] = (i == 0 and c["confidence"] >= 0.55 and c["visible"] and c["enabled"])
    return scored
