"""Entry URLs of the sites 小言 opens by name. The ONE copy.

direct_local_tasks (「打開臉書」) and target_resolver (which site a web task is about)
each kept their own URL for the same sites. The words people use for a site differ
by purpose and stay with each caller; the address a name leads to lives here, so a
changed URL is changed once. Data only — no selectors, no per-site flow.
"""

from __future__ import annotations

# What a platform is CALLED in a reply. Five modules each kept a table and they had
# drifted: Threads / Threads（脆）, X / X（推特） / X / Twitter, TikTok / TikTok（抖音）
# (survey, 2026-11-11). One spelling, with the word people here actually say.
PLATFORM_NAMES = {
    "facebook": "Facebook", "threads": "Threads（脆）", "instagram": "Instagram",
    "twitter": "X（推特）", "x": "X（推特）", "line": "LINE", "youtube": "YouTube",
    "tiktok": "TikTok（抖音）", "blog": "部落格",
}


def platform_name(platform: str, default: str = "") -> str:
    key = str(platform or "").strip().lower()
    return PLATFORM_NAMES.get(key, default if default else str(platform or ""))


URLS = {
    "google": "https://www.google.com/",
    "google_maps": "https://www.google.com/maps",
    "youtube": "https://www.youtube.com/",
    "gmail": "https://mail.google.com/",
    "drive": "https://drive.google.com/",
    "calendar": "https://calendar.google.com/",
    "docs": "https://docs.google.com/",
    "line": "https://line.me/",
    "facebook": "https://www.facebook.com/",
    "messenger": "https://www.messenger.com/",
    "instagram": "https://www.instagram.com/",
    "threads": "https://www.threads.com/",
    "x": "https://x.com/",
    "chatgpt": "https://chatgpt.com/",
    "claude": "https://claude.ai/",
    "canva": "https://www.canva.com/",
    "notion": "https://www.notion.so/",
    "591": "https://www.591.com.tw/",
    "real_price": "https://lvr.land.moi.gov.tw/",
    "twfzai": "https://twfzai.com/",
    "twfzai_member": "https://twfzai.com/member",
    "twfzai_download": "https://twfzai.com/download",
}

# A site's own 「newest first」 search, where its address can say so. 「我要看最新新聞」
# opened whatever YouTube ranks first by relevance - a live stream from the day
# before - and the owner wanted the newest (2026-10-15: 「看到甚麼最新 開什麼」).
# sp=CAI%3D is YouTube's own 「依上傳日期」 sort. Data only, like URLS.
NEWEST_SEARCH = {
    "youtube": "https://www.youtube.com/results?search_query={q}&sp=CAI%253D",
}


# Chat AIs the owner can hand a question to (「去問 ChatGPT…」). `prefill` is the
# site's own address that opens a new chat with the question already in the box,
# where it has one (measured 2026-10-18: ChatGPT fills it and waits for Enter);
# without it the question is typed into the box the page focuses. Data only.
AI_CHATS = {
    "chatgpt": {"name": "ChatGPT", "url": "https://chatgpt.com/",
                "prefill": "https://chatgpt.com/?q={q}",
                "words": ("chatgpt", "chat gpt", "gpt", "openai", "恰特")},
    "gemini": {"name": "Gemini", "url": "https://gemini.google.com/app", "prefill": "",
               "words": ("gemini", "雙子座", "傑米尼")},
    "claude": {"name": "Claude", "url": "https://claude.ai/new",
               "prefill": "https://claude.ai/new?q={q}", "words": ("claude", "克勞德")},
    "copilot": {"name": "Copilot", "url": "https://copilot.microsoft.com/", "prefill": "",
                "words": ("copilot", "co-pilot", "微軟 ai", "微軟ai")},
    "perplexity": {"name": "Perplexity", "url": "https://www.perplexity.ai/",
                   "prefill": "https://www.perplexity.ai/search?q={q}", "words": ("perplexity",)},
    "grok": {"name": "Grok", "url": "https://grok.com/", "prefill": "", "words": ("grok",)},
    "deepseek": {"name": "DeepSeek", "url": "https://chat.deepseek.com/", "prefill": "",
                 "words": ("deepseek", "深度求索")},
}


def ai_chat(name: str) -> tuple[str, dict]:
    """The catalog entry a name points at (「ChatGPT」「問 gpt」「Gemini」), or ("", {})."""
    low = (name or "").strip().lower()
    if low in AI_CHATS:
        return low, AI_CHATS[low]
    for key, entry in AI_CHATS.items():
        if any(w in low for w in entry["words"]) or entry["name"].lower() in low:
            return key, entry
    return "", {}


def newest_search_url(site: str, query: str) -> str:
    """The site's newest-first search for `query`, or "" when its address cannot say so."""
    from urllib.parse import quote_plus

    template = NEWEST_SEARCH.get(site or "")
    q = (query or "").strip()
    return template.format(q=quote_plus(q)) if template and q else ""
