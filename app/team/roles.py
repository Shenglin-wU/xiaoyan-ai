"""Stable specialist role catalog.

Roles are responsibility lenses, not independent agents. They never own a
provider, browser, tool registry, or execution loop.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class TeamRole:
    id: str
    name: str
    responsibility: str
    accent: str

    def public_dict(self) -> dict:
        return asdict(self)


_ROLES = (
    TeamRole(
        "chief_of_staff",
        "主任秘書",
        "理解目標、拆解工作、協調專職角色並向使用者統一回報。",
        "blue",
    ),
    TeamRole(
        "research_analyst",
        "研究分析",
        "查找可信來源、整理房市與市場資料、標示時效與不確定性。",
        "cyan",
    ),
    TeamRole(
        "content_editor",
        "內容編輯",
        "依使用者語氣撰寫貼文、廣告文案、物件說明與回覆草稿。",
        "violet",
    ),
    TeamRole(
        "web_operator",
        "網頁操作",
        "操作網站、表單與線上工具；送出前遵守既有確認與驗證流程。",
        "orange",
    ),
    TeamRole(
        "desktop_operator",
        "電腦操作",
        "開啟軟體、處理視窗、檔案與跨應用程式工作。",
        "green",
    ),
    TeamRole(
        "document_producer",
        "文件製作",
        "製作 PDF、Word、簡報與試算表，並以成品檔案交付。",
        "gold",
    ),
    TeamRole(
        "communications",
        "客戶溝通",
        "整理 LINE、Facebook 等訊息並擬定自然、合宜的回覆。",
        "rose",
    ),
    TeamRole(
        "quality_reviewer",
        "品質審核",
        "檢查來源、內容、執行結果與完成證據，避免誤報成功。",
        "slate",
    ),
)

_BY_ID = {role.id: role for role in _ROLES}


def list_roles() -> list[dict]:
    return [role.public_dict() for role in _ROLES]


def get(role_id: str) -> TeamRole:
    return _BY_ID.get(role_id, _BY_ID["chief_of_staff"])

