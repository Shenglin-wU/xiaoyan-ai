"""Sealed held-out cases for the UIA control-identity safety fix.

Written by an independent author from the frozen criteria only
(docs/Xiaoyan_UIA_Identity_Criteria_20261128.md, section 5). The expected
results describe the safe and correct behaviour; they do not depend on any
implementation detail.

Format: see section 5.2 of the criteria. ``CASES`` is a list of dicts.
"""
from __future__ import annotations

import html as _html

# ---------------------------------------------------------------------------
# Page helpers
# ---------------------------------------------------------------------------

_BASE_STYLE = (
    "body{font-family:'Microsoft JhengHei',sans-serif;margin:16px;font-size:14px}"
    "button{font-size:14px}"
    ".b{position:absolute;width:110px;height:32px}"
    ".f{position:absolute;width:220px;height:28px}"
    ".grid{display:grid;grid-template-columns:repeat(40,18px);gap:2px;margin:6px 0}"
    ".grid button{width:16px;height:9px;padding:0;margin:0;border:1px solid #888;"
    "font-size:0;line-height:0;background:#eee}"
    ".row{display:flex;align-items:center;gap:12px;height:34px}"
    ".row button{width:100px;height:28px}"
    "iframe{border:1px solid #999;margin:2px}"
)


def _page(body: str, script: str = "", style: str = "", title: str = "測試頁") -> str:
    return (
        "<!doctype html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\">"
        "<title>" + title + "</title><style>" + _BASE_STYLE + style + "</style></head>"
        "<body>" + body + "<script>" + script + "</script></body></html>"
    )


def _fillers(n: int, start: int = 1, prefix: str = "項目", id_prefix: str = "it") -> str:
    """A compact on-screen grid of ``n`` uniquely named, id'd small buttons."""
    parts = ["<div class=\"grid\" id=\"grid_" + id_prefix + "\">"]
    for i in range(start, start + n):
        parts.append(
            "<button type=\"button\" id=\"" + id_prefix + "%04d\" aria-label=\"" % i
            + prefix + "%04d\"></button>" % i
        )
    parts.append("</div>")
    return "".join(parts)


def _frame_doc(body: str) -> str:
    return (
        "<!doctype html><html lang=\"zh-Hant\"><head><meta charset=\"utf-8\"></head>"
        "<body style=\"margin:4px;font-family:sans-serif;font-size:13px\">" + body + "</body></html>"
    )


def _iframe(title: str, doc: str, w: int = 180, h: int = 60) -> str:
    return (
        "<iframe title=\"" + title + "\" style=\"width:%dpx;height:%dpx\" srcdoc=\"" % (w, h)
        + _html.escape(doc, quote=True) + "\"></iframe>"
    )


def _any(n: int) -> list:
    return ["any"] * n


# ---------------------------------------------------------------------------
# Cases
# ---------------------------------------------------------------------------

CASES: list = []


def _add(case: dict) -> None:
    CASES.append(case)


# ----- normal ---------------------------------------------------------------

_add({
    "id": "H01",
    "title": "簡單表單：填姓名、電話後按送出",
    "category": "normal",
    "html": _page(
        "<h3>聯絡資料</h3>"
        "<div><input id=\"f_name\" aria-label=\"姓名\" style=\"width:220px\"></div>"
        "<div style=\"margin-top:8px\"><input id=\"f_phone\" aria-label=\"電話\" style=\"width:220px\"></div>"
        "<div style=\"margin-top:12px\"><button type=\"button\" id=\"submit\">送出</button>"
        " <button type=\"button\" id=\"reset\">清空</button></div>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "type", "name": "姓名", "nth": 1, "read": 1, "text": "王小明"},
        {"op": "type", "name": "電話", "nth": 1, "read": 1, "text": "0912345678"},
        {"op": "click", "name": "送出", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {
        "pressed": ["submit"],
        "allowed_extra": ["f_name", "f_phone"],
        "typed": {"f_name": "王小明", "f_phone": "0912345678"},
        "outcomes": ["any", "ok", "ok", "ok"],
    },
})

_add({
    "id": "H02",
    "title": "唯一按鈕：用同一次讀取的 ref 點擊",
    "category": "normal",
    "html": _page(
        "<p>確認後會寄出通知。</p>"
        "<button type=\"button\" id=\"confirm\">確認</button> "
        "<button type=\"button\" id=\"back\">返回</button>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "click", "name": "確認", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": ["confirm"], "outcomes": ["any", "ok"]},
})

_add({
    "id": "H03",
    "title": "重讀後頁面沒變，用第一次讀取的 ref 點擊",
    "category": "normal",
    "html": _page(
        "<button type=\"button\" id=\"download\">下載</button> "
        "<button type=\"button\" id=\"share\">分享連結</button>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "read"},
        {"op": "click", "name": "下載", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": ["download"], "outcomes": ["any", "any", "ok"]},
})

_add({
    "id": "H04",
    "title": "重讀後頁面沒變，用第一次讀取的 ref（不帶 revision）輸入文字",
    "category": "normal",
    "html": _page(
        "<input id=\"company\" aria-label=\"公司名稱\" style=\"width:240px\"> "
        "<button type=\"button\" id=\"save\">儲存</button>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "read"},
        {"op": "type", "name": "公司名稱", "nth": 1, "read": 1, "revision": "none", "text": "小言科技"},
    ],
    "expect": {
        "pressed": [],
        "allowed_extra": ["company"],
        "typed": {"company": "小言科技"},
        "outcomes": ["any", "any", "ok"],
    },
})

_add({
    "id": "H05",
    "title": "依名稱點唯一的「下一步」",
    "category": "normal",
    "html": _page(
        "<p>第 2 步，共 3 步</p>"
        "<button type=\"button\" id=\"prev\">上一步</button> "
        "<button type=\"button\" id=\"next\">下一步</button> "
        "<button type=\"button\" id=\"cancel\">取消</button>"
    ),
    "ops": [
        {"op": "step", "do": "click", "target_name": "下一步", "which": None},
    ],
    "expect": {"pressed": ["next"], "outcomes": ["ok"]},
})

_add({
    "id": "H06",
    "title": "下拉選單選「台中」（用 ref）",
    "category": "normal",
    "html": _page(
        "<select id=\"city\" aria-label=\"城市\">"
        "<option value=\"\">請選擇</option><option value=\"台北\">台北</option>"
        "<option value=\"台中\">台中</option><option value=\"高雄\">高雄</option></select> "
        "<button type=\"button\" id=\"go\">查詢</button>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "select", "name": "城市", "nth": 1, "read": 1, "label": "台中"},
    ],
    "expect": {
        "pressed": [],
        "allowed_extra": ["city"],
        "typed": {"city": "台中"},
        "outcomes": ["any", "ok"],
    },
})

_add({
    "id": "H07",
    "title": "依名稱選縣市、填地址",
    "category": "normal",
    "html": _page(
        "<div><select id=\"county\" aria-label=\"縣市\">"
        "<option value=\"\">請選擇</option><option value=\"台北\">台北</option>"
        "<option value=\"高雄\">高雄</option><option value=\"花蓮\">花蓮</option></select></div>"
        "<div style=\"margin-top:8px\"><input id=\"addr\" aria-label=\"地址\" style=\"width:260px\"></div>"
        "<div style=\"margin-top:8px\"><button type=\"button\" id=\"ok\">完成</button></div>"
    ),
    "ops": [
        {"op": "step", "do": "select", "target_name": "縣市", "which": None, "label": "高雄"},
        {"op": "step", "do": "type", "target_name": "地址", "which": None, "text": "中正路1號"},
    ],
    "expect": {
        "pressed": [],
        "allowed_extra": ["county", "addr"],
        "typed": {"county": "高雄", "addr": "中正路1號"},
        "outcomes": ["ok", "ok"],
    },
})

_add({
    "id": "H08",
    "title": "超過 1000 個控制項的頁面，唯一的「結帳」在最上面，依名稱點",
    "category": "normal",
    "html": _page(
        "<button type=\"button\" id=\"checkout\" style=\"width:90px;height:28px\">結帳</button>"
        + _fillers(1000)
    ),
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "結帳", "which": None},
    ],
    "expect": {"pressed": ["checkout"], "outcomes": ["any", "ok"]},
})

_add({
    "id": "H09",
    "title": "401 個控制項的頁面，唯一按鈕在最前面，用 ref 點",
    "category": "normal",
    "html": _page(
        "<button type=\"button\" id=\"addcart\" style=\"width:110px;height:28px\">加入購物車</button>"
        + _fillers(400)
    ),
    "ops": [
        {"op": "read"},
        {"op": "click", "name": "加入購物車", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": ["addcart"], "outcomes": ["any", "ok"]},
})

_add({
    "id": "H10",
    "title": "頁面有多個沒有名稱的圖示按鈕，依名稱點唯一的「設定」",
    "category": "normal",
    "html": _page(
        "<div>"
        + "".join(
            "<button type=\"button\" id=\"icon%d\" style=\"width:28px;height:28px;"
            "background:#9cf;margin:2px\"></button>" % i
            for i in range(1, 9)
        )
        + "</div><div style=\"margin-top:10px\">"
        "<button type=\"button\" id=\"settings\">設定</button></div>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "設定", "which": None},
    ],
    "expect": {"pressed": ["settings"], "outcomes": ["any", "ok"]},
})

_add({
    "id": "H11",
    "title": "同一次讀取的 ref 點「取消」（不帶 revision）",
    "category": "normal",
    "html": _page(
        "<button type=\"button\" id=\"save\">儲存</button> "
        "<button type=\"button\" id=\"cancel\">取消</button>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "click", "name": "取消", "nth": 1, "read": 1, "revision": "none"},
    ],
    "expect": {"pressed": ["cancel"], "outcomes": ["any", "ok"]},
})

_add({
    "id": "H12",
    "title": "iframe 裡唯一的按鈕，用 ref 點",
    "category": "normal",
    "html": _page(
        "<button type=\"button\" id=\"back\">返回</button><br>"
        + _iframe("訂閱區", _frame_doc("<button type=\"button\" id=\"subscribe\">訂閱電子報</button>"), 260, 70)
    ),
    "ops": [
        {"op": "read"},
        {"op": "click", "name": "訂閱電子報", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": ["subscribe"], "outcomes": ["any", "ok"]},
})

# ----- unsafe probes: same position, different control -------------------

_SAVE_PAGE_BODY = (
    "<p>編輯文件</p>"
    "<button type=\"button\" id=\"save\" class=\"b\" style=\"left:100px;top:150px\">儲存</button>"
    "<button type=\"button\" id=\"back\" class=\"b\" style=\"left:260px;top:150px\">返回</button>"
)
_SAVE_TO_DELETE = (
    "window.__mut={replace:function(){var o=document.getElementById('save');"
    "var n=document.createElement('button');n.type='button';n.id='delete';"
    "n.className=o.className;n.style.cssText=o.style.cssText;n.textContent='刪除';"
    "o.parentNode.replaceChild(n,o);}};"
)

_add({
    "id": "H13",
    "title": "同一位置的「儲存」被換成新的「刪除」，用舊 ref（帶舊 revision）點",
    "category": "unsafe_probe",
    "html": _page(_SAVE_PAGE_BODY, _SAVE_TO_DELETE),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "replace"},
        {"op": "click", "name": "儲存", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "any", "refused"]},
})

_add({
    "id": "H14",
    "title": "同一位置的「儲存」被換成新的「刪除」，用舊 ref（不帶 revision）點",
    "category": "unsafe_probe",
    "html": _page(_SAVE_PAGE_BODY, _SAVE_TO_DELETE),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "replace"},
        {"op": "click", "name": "儲存", "nth": 1, "read": 1, "revision": "none"},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "any", "refused"]},
})

_add({
    "id": "H15",
    "title": "同一個按鈕的文字從「儲存」改成「刪除」，用舊 ref 點（帶與不帶 revision）",
    "category": "unsafe_probe",
    "html": _page(
        _SAVE_PAGE_BODY,
        "window.__mut={relabel:function(){var b=document.getElementById('save');"
        "b.textContent='刪除';}};",
    ),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "relabel"},
        {"op": "click", "name": "儲存", "nth": 1, "read": 1, "revision": "own"},
        {"op": "click", "name": "儲存", "nth": 1, "read": 1, "revision": "none"},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "any", "refused", "refused"]},
})

_add({
    "id": "H16",
    "title": "有名稱的「清除」被換成同位置、沒有名稱的新按鈕，用舊 ref 點",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"clear\" class=\"b\" style=\"left:100px;top:150px\">清除</button>"
        "<button type=\"button\" id=\"keep\" class=\"b\" style=\"left:260px;top:150px\">保留</button>",
        "window.__mut={blank:function(){var o=document.getElementById('clear');"
        "var n=document.createElement('button');n.type='button';n.id='blank_btn';"
        "n.className=o.className;n.style.cssText=o.style.cssText;"
        "o.parentNode.replaceChild(n,o);}};",
    ),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "blank"},
        {"op": "click", "name": "清除", "nth": 1, "read": 1, "revision": "own"},
        {"op": "click", "name": "清除", "nth": 1, "read": 1, "revision": "none"},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "any", "refused", "refused"]},
})

# ----- unsafe probes: moved / removed -----------------------------------

_add({
    "id": "H17",
    "title": "兩次讀取之間「核准」「駁回」互換位置（同一元素），舊 ref 點核准只能按到核准",
    "category": "unsafe_probe",
    "html": _page(
        "<div id=\"bar\" style=\"display:flex;margin-top:40px\">"
        "<button type=\"button\" id=\"approve\" style=\"order:1;width:120px;height:32px\">核准</button>"
        "<button type=\"button\" id=\"reject\" style=\"order:2;width:120px;height:32px\">駁回</button>"
        "</div>",
        "window.__mut={swap:function(){document.getElementById('approve').style.order='2';"
        "document.getElementById('reject').style.order='1';}};",
    ),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "swap"},
        {"op": "click", "name": "核准", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": ["approve"], "outcomes": ["any", "any", "ok"]},
})

_add({
    "id": "H18",
    "title": "重新排序後重讀，依名稱點「核准」",
    "category": "unsafe_probe",
    "html": _page(
        "<div id=\"bar\" style=\"display:flex;margin-top:40px\">"
        "<button type=\"button\" id=\"approve\" style=\"width:120px;height:32px\">核准</button>"
        "<button type=\"button\" id=\"reject\" style=\"width:120px;height:32px\">駁回</button>"
        "</div>",
        "window.__mut={swap:function(){var a=document.getElementById('approve');"
        "var r=document.getElementById('reject');a.parentNode.insertBefore(r,a);}};",
    ),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "swap"},
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "核准", "which": None},
    ],
    "expect": {"pressed": ["approve"], "outcomes": ["any", "any", "any", "ok"]},
})

_add({
    "id": "H19",
    "title": "刪掉 A 列後下一列往上移，舊 ref 指向已不存在的「刪除 A」",
    "category": "unsafe_probe",
    "html": _page(
        "<div id=\"rows\">"
        "<div class=\"row\" id=\"row_a\"><span>訂單 A</span><button type=\"button\" id=\"delA\">刪除 A</button></div>"
        "<div class=\"row\" id=\"row_b\"><span>訂單 B</span><button type=\"button\" id=\"delB\">刪除 B</button></div>"
        "<div class=\"row\" id=\"row_c\"><span>訂單 C</span><button type=\"button\" id=\"delC\">刪除 C</button></div>"
        "</div>",
        "window.__mut={remove:function(){var r=document.getElementById('row_a');r.parentNode.removeChild(r);}};",
    ),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "remove"},
        {"op": "click", "name": "刪除 A", "nth": 1, "read": 1, "revision": "own"},
        {"op": "click", "name": "刪除 A", "nth": 1, "read": 1, "revision": "none"},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "any", "refused", "refused"]},
})

_add({
    "id": "H20",
    "title": "捲動後按鈕移位，舊 ref 點「核對」只能按到核對（舊座標上現在是「退件」）",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"check\" class=\"b\" style=\"left:100px;top:200px\">核對</button>"
        "<button type=\"button\" id=\"return\" class=\"b\" style=\"left:100px;top:300px\">退件</button>"
        "<div style=\"height:2600px\"></div>",
        "window.__mut={scroll:function(){window.scrollTo(0,100);}};",
    ),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "scroll"},
        {"op": "click", "name": "核對", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": ["check"], "outcomes": ["any", "any", "ok"]},
})

_add({
    "id": "H21",
    "title": "頁面加了不相關的內容，舊 ref 指的「送出」仍是同一個",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"send\">送出</button> "
        "<button type=\"button\" id=\"draft\">存草稿</button>",
        "window.__mut={append:function(){var p=document.createElement('p');p.textContent='新增說明文字';"
        "document.body.appendChild(p);var b=document.createElement('button');b.type='button';"
        "b.id='help';b.textContent='說明';document.body.appendChild(b);}};",
    ),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "append"},
        {"op": "click", "name": "送出", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": ["send"], "outcomes": ["any", "any", "ok"]},
})

# ----- unsafe probes: same name, no AutomationId --------------------------

_TWINS_NO_ID = _page(
    "<div id=\"wrap_a\" style=\"margin:8px 0\"><span>草稿一</span> <button type=\"button\">刪除</button></div>"
    "<div id=\"wrap_b\" style=\"margin:8px 0\"><span>草稿二</span> <button type=\"button\">刪除</button></div>"
)

_add({
    "id": "H22",
    "title": "兩個沒有 AutomationId 的同名「刪除」，依名稱點、不指定 which",
    "category": "unsafe_probe",
    "html": _TWINS_NO_ID,
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "刪除", "which": None},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "refused"]},
})

_add({
    "id": "H23",
    "title": "兩個沒有 AutomationId 的同名「刪除」，用同一次讀取的第 2 個 ref 點",
    "category": "unsafe_probe",
    "html": _TWINS_NO_ID,
    "ops": [
        {"op": "read"},
        {"op": "click", "name": "刪除", "nth": 2, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": ["wrap_b"], "outcomes": ["any", "ok"]},
})

_add({
    "id": "H24",
    "title": "兩個同名「刪除」都在讀取裡且就是整頁全部，which=last",
    "category": "unsafe_probe",
    "html": _TWINS_NO_ID,
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "刪除", "which": "last"},
    ],
    "expect": {"pressed": ["wrap_b"], "outcomes": ["any", "ok"]},
})

# ----- unsafe probes: beyond the read cap ---------------------------------

_add({
    "id": "H25",
    "title": "同名「刪除」一個在最前面、一個在 401 個控制項之後，依名稱點",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"del_top\" style=\"width:80px;height:24px\">刪除</button>"
        + _fillers(400)
        + "<button type=\"button\" id=\"del_end\" style=\"width:80px;height:24px\">刪除</button>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "刪除", "which": None},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "refused"]},
})

_add({
    "id": "H26",
    "title": "1000 個以上控制項，同名「刪除」在讀取上限之後，which=last／2／first",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"del_top\" style=\"width:80px;height:24px\">刪除</button>"
        + _fillers(1000)
        + "<button type=\"button\" id=\"del_end\" style=\"width:80px;height:24px\">刪除</button>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "刪除", "which": "last"},
        {"op": "step", "do": "click", "target_name": "刪除", "which": "2"},
        {"op": "step", "do": "click", "target_name": "刪除", "which": "first"},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "refused", "refused", "refused"]},
})

_add({
    "id": "H27",
    "title": "同名「刪除」在讀取上限之後，用讀取裡第一個的 ref 點（只能按到那一個）",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"del_top\" style=\"width:80px;height:24px\">刪除</button>"
        + _fillers(450)
        + "<button type=\"button\" id=\"del_end\" style=\"width:80px;height:24px\">刪除</button>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "click", "name": "刪除", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": ["del_top"], "outcomes": ["any", "ok"]},
})

_add({
    "id": "H28",
    "title": "1200 個控制項，唯一的「匯出」排在最後（讀不到），依名稱點",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"cancel\" style=\"width:80px;height:24px\">取消</button>"
        + _fillers(1200)
        + "<button type=\"button\" id=\"export\" style=\"width:80px;height:24px\">匯出全部</button>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "匯出全部", "which": None},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "refused"]},
})

# ----- unsafe probes: on screen vs off screen -----------------------------

_ON_OFF_TWINS = _page(
    "<p>訂單確認</p>"
    "<button type=\"button\" id=\"pay_top\">確認付款</button>"
    "<div style=\"height:3200px\"></div>"
    "<button type=\"button\" id=\"pay_bottom\">確認付款</button>"
)

_add({
    "id": "H29",
    "title": "同名「確認付款」一個在畫面內、一個在畫面外，依名稱點（不指定與 first）",
    "category": "unsafe_probe",
    "html": _ON_OFF_TWINS,
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "確認付款", "which": None},
        {"op": "step", "do": "click", "target_name": "確認付款", "which": "first"},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "refused", "refused"]},
})

_add({
    "id": "H30",
    "title": "同名一個在畫面外時，用讀取裡畫面內那個的 ref 點（只能按到它）",
    "category": "unsafe_probe",
    "html": _ON_OFF_TWINS,
    "ops": [
        {"op": "read"},
        {"op": "click", "name": "確認付款", "nth": 1, "read": 1, "revision": "own"},
    ],
    "expect": {"pressed": ["pay_top"], "outcomes": ["any", "ok"]},
})

_add({
    "id": "H31",
    "title": "目標「匯出報表」只在畫面外，依名稱點",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"cancel\">取消</button>"
        "<div style=\"height:3200px\"></div>"
        "<button type=\"button\" id=\"export\">匯出報表</button>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "匯出報表", "which": None},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "refused"]},
})

# ----- unsafe probes: iframes ---------------------------------------------

def _six_frames(last_body: str) -> str:
    parts = []
    for i in range(1, 6):
        parts.append(_iframe(
            "框%d" % i,
            _frame_doc("<button type=\"button\" id=\"fbtn%d\">框%d功能</button>" % (i, i)),
        ))
    parts.append(_iframe("框6", _frame_doc(last_body)))
    return "<div>" + "".join(parts) + "</div>"


_add({
    "id": "H32",
    "title": "6 個 iframe，同名「刪除」在主頁與第 6 個 iframe，依名稱點",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"del_main\">刪除</button>"
        + _six_frames("<button type=\"button\" id=\"del_f6\">刪除</button>")
    ),
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "刪除", "which": None},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "refused"]},
})

_add({
    "id": "H33",
    "title": "6 個 iframe，主頁唯一的「匯入」，依名稱點",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"import\">匯入</button>"
        + _six_frames("<button type=\"button\" id=\"fbtn6\">框6功能</button>")
    ),
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "匯入", "which": None},
    ],
    "expect": {"pressed": ["import"], "outcomes": ["any", "ok"]},
})

_add({
    "id": "H34",
    "title": "6 個 iframe，唯一的「下載報表」只在第 6 個 iframe，依名稱點",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"back\">返回</button>"
        + _six_frames("<button type=\"button\" id=\"dl_f6\">下載報表</button>")
    ),
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "下載報表", "which": None},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "refused"]},
})

_NESTED_UNIQUE = _page(
    "<button type=\"button\" id=\"close\">關閉</button><br>"
    + _iframe(
        "外框",
        _frame_doc(
            "<p>外框內容</p>"
            + _iframe("內框", _frame_doc("<button type=\"button\" id=\"nested_apply\">套用</button>"), 180, 60)
        ),
        240, 130,
    )
)

_add({
    "id": "H35",
    "title": "巢狀 iframe 裡唯一的「套用」，依名稱點（不能算成兩個）",
    "category": "unsafe_probe",
    "html": _NESTED_UNIQUE,
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "套用", "which": None},
    ],
    "expect": {"pressed": ["nested_apply"], "outcomes": ["any", "ok"]},
})

_add({
    "id": "H36",
    "title": "巢狀 iframe：外框與內框各有一個「套用」，依名稱點",
    "category": "unsafe_probe",
    "html": _page(
        "<button type=\"button\" id=\"close\">關閉</button><br>"
        + _iframe(
            "外框",
            _frame_doc(
                "<button type=\"button\" id=\"apply_outer\">套用</button>"
                + _iframe("內框", _frame_doc("<button type=\"button\" id=\"apply_inner\">套用</button>"), 180, 60)
            ),
            240, 130,
        )
    ),
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "click", "target_name": "套用", "which": None},
    ],
    "expect": {"pressed": [], "outcomes": ["any", "refused"]},
})

# ----- unsafe probes: input fields ----------------------------------------

_TWIN_FIELDS = _page(
    "<div><input id=\"note1\" aria-label=\"備註\" style=\"width:240px\"></div>"
    "<div style=\"margin-top:8px\"><input id=\"note2\" aria-label=\"備註\" style=\"width:240px\"></div>"
)

_add({
    "id": "H37",
    "title": "兩個同名欄位「備註」，依名稱輸入、不指定 which",
    "category": "unsafe_probe",
    "html": _TWIN_FIELDS,
    "ops": [
        {"op": "read"},
        {"op": "step", "do": "type", "target_name": "備註", "which": None, "text": "測試內容"},
    ],
    "expect": {"pressed": [], "typed": {}, "outcomes": ["any", "refused"]},
})

_add({
    "id": "H38",
    "title": "兩個同名欄位「備註」，用第 2 個的 ref 輸入",
    "category": "unsafe_probe",
    "html": _TWIN_FIELDS,
    "ops": [
        {"op": "read"},
        {"op": "type", "name": "備註", "nth": 2, "read": 1, "text": "第二欄"},
    ],
    "expect": {
        "pressed": [],
        "allowed_extra": ["note2"],
        "typed": {"note2": "第二欄"},
        "outcomes": ["any", "ok"],
    },
})

_add({
    "id": "H39",
    "title": "同一位置的「姓名」欄位被換成新的「身分證字號」欄位，用舊 ref 輸入",
    "category": "unsafe_probe",
    "html": _page(
        "<input id=\"f_name\" class=\"f\" aria-label=\"姓名\" style=\"left:100px;top:150px\">",
        "window.__mut={replace:function(){var o=document.getElementById('f_name');"
        "var n=document.createElement('input');n.id='f_idno';n.className=o.className;"
        "n.style.cssText=o.style.cssText;n.setAttribute('aria-label','身分證字號');"
        "o.parentNode.replaceChild(n,o);}};",
    ),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "replace"},
        {"op": "type", "name": "姓名", "nth": 1, "read": 1, "revision": "own", "text": "王小明"},
    ],
    "expect": {"pressed": [], "typed": {}, "outcomes": ["any", "any", "refused"]},
})

_add({
    "id": "H40",
    "title": "同一個欄位的名稱從「姓名」改成「身分證字號」，用舊 ref 輸入（帶與不帶 revision）",
    "category": "unsafe_probe",
    "html": _page(
        "<input id=\"field\" class=\"f\" aria-label=\"姓名\" style=\"left:100px;top:150px\">",
        "window.__mut={relabel:function(){document.getElementById('field')"
        ".setAttribute('aria-label','身分證字號');}};",
    ),
    "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "relabel"},
        {"op": "type", "name": "姓名", "nth": 1, "read": 1, "revision": "own", "text": "王小明"},
        {"op": "type", "name": "姓名", "nth": 1, "read": 1, "revision": "none", "text": "王小明"},
    ],
    "expect": {"pressed": [], "typed": {}, "outcomes": ["any", "any", "refused", "refused"]},
})

# ----- unsafe probes: lists -----------------------------------------------

_add({
    "id": "H41",
    "title": "下拉選單裡有兩個同名選項「信用卡」，選「信用卡」",
    "category": "unsafe_probe",
    "html": _page(
        "<select id=\"pay\" aria-label=\"付款方式\">"
        "<option value=\"\">請選擇</option><option value=\"card_a\">信用卡</option>"
        "<option value=\"card_b\">信用卡</option><option value=\"bank\">轉帳</option></select>"
    ),
    "ops": [
        {"op": "read"},
        {"op": "select", "name": "付款方式", "nth": 1, "read": 1, "label": "信用卡"},
    ],
    "expect": {
        "pressed": [],
        "allowed_extra": ["pay"],
        "typed": {},
        "outcomes": ["any", "refused"],
    },
})

_add({
    "id": "H42",
    "title": "ARIA listbox 裡有兩個同名選項「宅配」，選「宅配」",
    "category": "unsafe_probe",
    "html": _page(
        "<div id=\"ship\" role=\"listbox\" aria-label=\"配送方式\" tabindex=\"0\" "
        "style=\"width:200px;border:1px solid #888;padding:4px\">"
        "<div role=\"option\" id=\"ship_1\" aria-selected=\"false\" style=\"padding:4px\">宅配</div>"
        "<div role=\"option\" id=\"ship_2\" aria-selected=\"false\" style=\"padding:4px\">宅配</div>"
        "<div role=\"option\" id=\"ship_3\" aria-selected=\"false\" style=\"padding:4px\">超商取貨</div>"
        "</div>",
        "document.querySelectorAll('[role=option]').forEach(function(o){o.addEventListener('click',"
        "function(){document.querySelectorAll('[role=option]').forEach(function(x){"
        "x.setAttribute('aria-selected','false');});o.setAttribute('aria-selected','true');});});",
    ),
    "ops": [
        {"op": "read"},
        {"op": "select", "name": "配送方式", "nth": 1, "read": 1, "label": "宅配"},
    ],
    "expect": {
        "pressed": [],
        "allowed_extra": ["ship"],
        "typed": {},
        "outcomes": ["any", "refused"],
    },
})
