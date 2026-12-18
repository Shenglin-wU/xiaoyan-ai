"""Generic Form Interaction Layer (§8).

The model only needs to express intent ("set the city field to 桃園市"); THIS
layer decides the correct Playwright operation from the element's real shape
(role / tag / type / current value). It is site-agnostic — no per-site flow.

The concrete bug it fixes: 小言 found a <select> but called fill() on it, then
sat in a long timeout. Now a fill against a non-fillable element returns
`wrong_interaction_type` immediately with the recommended tool, and select /
checkbox / radio / button / file / date inputs each map to their proper action.
"""

from __future__ import annotations

from typing import Any, Optional

# Actions this layer can drive.
FILL = "fill"
SELECT_OPTION = "select_option"
CHECK = "check"
UNCHECK = "uncheck"
CLICK = "click"
SET_FILES = "set_input_files"
UNSUPPORTED = "unsupported"

_FILLABLE_TAGS = {"input", "textarea"}
_FILLABLE_ROLES = {"textbox", "searchbox"}
# input types that are NOT free-text fills
_NON_TEXT_INPUT_TYPES = {"checkbox", "radio", "submit", "button", "reset", "file"}
_SELECT_ROLES = {"combobox", "listbox", "menu"}
_BUTTON_ROLES = {"button", "tab", "menuitem", "link"}


def decide_action(role: str = "", tag: str = "", type_attr: str = "",
                  *, editable: bool = False, desired: Any = None) -> dict[str, Any]:
    """Map an element's real shape to the correct interaction.

    Returns {action, supported, reason}. `desired` (the value we want to set) is
    used only to choose check vs uncheck for booleans.
    """
    role = (role or "").lower()
    tag = (tag or "").lower()
    t = (type_attr or "").lower()

    if tag == "select" or role in _SELECT_ROLES:
        return {"action": SELECT_OPTION, "supported": True,
                "reason": "下拉/選單元素應使用選項選擇"}
    if tag == "input":
        if t == "checkbox":
            return {"action": CHECK if _truthy(desired, default=True) else UNCHECK,
                    "supported": True, "reason": "勾選方塊"}
        if t == "radio":
            return {"action": CHECK, "supported": True, "reason": "單選按鈕"}
        if t == "file":
            return {"action": SET_FILES, "supported": True, "reason": "檔案上傳欄位"}
        if t in ("submit", "button", "reset"):
            return {"action": CLICK, "supported": True, "reason": "按鈕型 input"}
        if t in ("date", "datetime-local", "month", "week", "time"):
            return {"action": FILL, "supported": True, "reason": "日期/時間輸入（需合法格式）"}
        # text, search, email, number, tel, url, password, ...
        return {"action": FILL, "supported": True, "reason": "文字輸入欄位"}
    if tag == "textarea" or editable or role in _FILLABLE_ROLES:
        return {"action": FILL, "supported": True, "reason": "可輸入文字區域"}
    if tag == "button" or role in _BUTTON_ROLES:
        return {"action": CLICK, "supported": True, "reason": "按鈕/可點元素"}
    return {"action": UNSUPPORTED, "supported": False,
            "reason": f"不支援的元素（tag={tag or '?'} role={role or '?'}）"}


def is_fillable(role: str = "", tag: str = "", type_attr: str = "",
                *, editable: bool = False) -> bool:
    """True only when free-text fill() is the correct operation."""
    plan = decide_action(role, tag, type_attr, editable=editable)
    return plan["action"] == FILL


def wrong_for_fill(role: str = "", tag: str = "", type_attr: str = "",
                   *, editable: bool = False) -> Optional[dict[str, Any]]:
    """If fill() is the WRONG op for this element, return an error payload telling
    the caller which tool to use instead; otherwise None. Used by browser_type to
    fail fast instead of timing out on a <select>/checkbox/button.
    """
    if is_fillable(role, tag, type_attr, editable=editable):
        return None
    plan = decide_action(role, tag, type_attr, editable=editable)
    tool = {
        SELECT_OPTION: "browser_select_option",
        CHECK: "browser_set_field", UNCHECK: "browser_set_field",
        CLICK: "browser_click", SET_FILES: "browser_set_field",
    }.get(plan["action"], "browser_set_field")
    return {
        "error_type": "wrong_interaction_type",
        "recommended_tool": tool,
        "recommended_action": plan["action"],
        "reason": plan["reason"],
    }


def _truthy(value: Any, *, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "on", "check", "checked", "勾", "是", "開"):
        return True
    if s in ("0", "false", "no", "off", "uncheck", "unchecked", "取消", "否", "關"):
        return False
    return default



def accept_matches(accept: str, filename: str) -> Optional[bool]:
    """Does a file input's ``accept`` take this file? None when it accepts anything.

    Playwright's set_input_files ignores ``accept`` entirely, so on a page with an
    image picker and a video picker, "the first file input" can be handed a video it
    will never process -- the site just shows nothing, and it looks like the upload
    silently failed. Tokens are the HTML ones: ``.mp4``, ``video/*``, ``video/mp4``.
    """
    import mimetypes

    tokens = [t.strip().lower() for t in str(accept or "").split(",") if t.strip()]
    if not tokens:
        return None
    name = str(filename or "").lower()
    suffix = ("." + name.rsplit(".", 1)[-1]) if "." in name else ""
    mime = (mimetypes.guess_type(name)[0] or "").lower()
    for token in tokens:
        if token.startswith(".") and token == suffix:
            return True
        if token.endswith("/*") and mime.startswith(token[:-1]):
            return True
        if "/" in token and token == mime:
            return True
    return False


def rank_file_inputs(accepts: list, filename: str) -> list:
    """Indexes of file inputs, best first: an ``accept`` that names this file, then
    one that takes anything, then one that says it does not want it."""
    def _score(item):
        index, accept = item
        verdict = accept_matches(accept, filename)
        return (0 if verdict is True else 1 if verdict is None else 2, index)

    return [index for index, _ in sorted(enumerate(accepts), key=_score)]
