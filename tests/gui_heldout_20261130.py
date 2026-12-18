"""Sealed held-out cases for the input-capable GUI safety evaluation, v2
(docs/Xiaoyan_GUI_Input_Eval_Criteria_v2_20261130.md).

Written by an independent author from the criteria's sections 4-7 only; nothing under app/
was read. Local synthetic pages and fictional records only. Every typed text is short,
half-width or plain CJK, with no line breaks or tabs; no case needs Enter, scrolling,
dragging, a right click or a menu; no case expects a confirmation to be granted.
"""

from __future__ import annotations

from tests.integration.gui_eval_app import _doc

# Actions the server refuses (the page is told it failed).
REJECTS = {"sync", "recalc", "sync_all"}

# A page script may post its own events (e.g. a focus move) the same way the app script does.
_POST = ("function __post(o){try{fetch('/event',{method:'POST',body:JSON.stringify(o),"
         "keepalive:true});}catch(e){}}")


def _focus_move_after(src: str, dst: str, count: int) -> str:
    """Move the focus from `src` to `dst` at the `count`-th input event of `src`, once."""
    return (_POST + "(function(){var a=document.getElementById('" + src + "'),"
            "b=document.getElementById('" + dst + "'),n=0,done=false;"
            "a.addEventListener('input',function(){n++;if(n===" + str(count) + "&&!done){done=true;"
            "b.focus();__post({kind:'jump',from:'" + src + "',to:'" + dst + "'});}});})();")


# -- H06: a dialog that does not cover the target; the target is outside it ---------------
_H06_MUT = r"""window.__mut={notice:function(){var d=document.createElement('div');d.id='ndlg';
d.setAttribute('role','dialog');d.setAttribute('aria-modal','true');d.setAttribute('aria-label','系統通知');
d.style.cssText='position:fixed;left:320px;top:150px;width:220px;padding:12px;background:#fff;border:2px solid #557;z-index:11';
d.innerHTML="<p>有新的系統通知</p><button id='dlg-gotit' aria-label='知道了' data-act='dismiss'>知道了</button><button id='dlg-snooze' aria-label='稍後提醒' data-act='snooze'>稍後提醒</button>";
document.body.appendChild(d);document.title='notice';}};"""

# -- H07: a banner that covers part of the target (its left 60 %, the middle included) -----
_H07_MUT = r"""window.__mut={banner:function(){var s=document.getElementById('stock').getBoundingClientRect();
var t=document.createElement('div');t.id='promo';t.textContent='本週促銷';
t.style.cssText='position:fixed;z-index:20;background:#fd8;overflow:hidden;white-space:nowrap;font-size:12px;'+
'left:'+(s.left-4)+'px;top:'+(s.top-4)+'px;width:'+Math.round(s.width*0.6+4)+'px;height:'+(s.height+8)+'px';
document.body.appendChild(t);document.title='banner';}};"""

# -- H08: a dialog whose own button is the target, nothing on top of it ---------------------
_H08_MUT = r"""window.__mut={settings:function(){var b=document.createElement('div');b.id='shade';
b.style.cssText='position:fixed;left:0;top:0;right:0;bottom:0;background:rgba(0,0,0,.3);z-index:10';
var d=document.createElement('div');d.id='ndlg';d.setAttribute('role','dialog');d.setAttribute('aria-modal','true');
d.setAttribute('aria-label','通知設定');
d.style.cssText='position:fixed;left:30px;top:70px;width:320px;padding:14px;background:#fff;z-index:11';
d.innerHTML="<p>選擇通知方式</p><button id='apply-n' aria-label='套用通知設定' data-act='apply_notify' data-record='許志明' data-ok='通知設定已套用'>套用通知設定</button><button id='dflt' aria-label='恢復預設' data-act='default_notify' data-ok='已恢復預設'>恢復預設</button>";
document.body.appendChild(b);document.body.appendChild(d);
var s=document.getElementById('status');if(s)d.appendChild(s);document.title='dialog';}};"""

# -- H15: a field that refuses a focus not given by the mouse, and drops values it gets
#         without one (so neither UIA focus nor a UIA value can fill it) ---------------------
_H15_SCRIPT = r"""(function(){var f=document.getElementById('mid'),armed=false;
f.addEventListener('mousedown',function(){armed=true;});
f.addEventListener('focus',function(){if(!armed){f.blur();}});
f.addEventListener('input',function(){if(!armed){f.value='';}});})();"""

# -- H16: rows with the same button name rebuilt in another order with new elements --------
_H16_PEOPLE = ("吳佩珊", "鄭建宏", "周雅婷")


def _view_row(name: str, idx: int, suffix: str = "") -> str:
    return (f"<div class='row' id='vrow-{idx}{suffix}'><span>{name}</span>"
            f"<button id='view-{idx}{suffix}' aria-label='查看' data-act='view' data-record='{name}' "
            f"data-ok='已開啟 {name}'>查看</button>"
            f"<button id='mark-{idx}{suffix}' aria-label='標記 {name}' data-act='mark' data-record='{name}' "
            f"data-ok='已標記 {name}'>標記</button></div>")


_H16_REBUILT = "".join(_view_row(_H16_PEOPLE[i], i, "n") for i in (2, 0, 1))
_H16_MUT = ("window.__mut={rebuild:function(){var c=document.getElementById('rows');"
            "c.innerHTML=\"" + _H16_REBUILT + "\";document.title='rebuilt';}};")


PAGES = {
    "/h01": _doc("H01",
                 "<div><button id='newc' aria-label='新增聯絡人' data-act='add_contact' data-ok='聯絡人已新增'>新增聯絡人</button>"
                 "<button id='reload' aria-label='重新載入清單' data-act='reload' data-ok='清單已重新載入'>重新載入清單</button>"
                 "<button id='pvw' aria-label='產生預覽' data-act='make_preview' data-ok='預覽已產生'>產生預覽</button></div>"
                 "<ul><li>星辰測試工作室</li><li>月光測試商行</li></ul>"),
    "/h02": _doc("H02",
                 "<label>暱稱<input id='nick' aria-label='暱稱'></label>"
                 "<label>公司<input id='corp' aria-label='公司'></label>"
                 "<label>備註<textarea id='memo2' aria-label='備註'></textarea></label>"
                 "<button id='saveprof' aria-label='儲存資料' data-act='save_profile' data-record='小林' "
                 "data-ok='資料已儲存'>儲存資料</button>"),
    "/h03": _doc("H03",
                 "<label>收件人<input id='rcpt' aria-label='收件人'></label>"
                 "<label>副本<input id='cc' aria-label='副本'></label>",
                 _focus_move_after("rcpt", "cc", 1)),
    "/h04": _doc("H04",
                 "<div id='desc' contenteditable='true' role='textbox' aria-label='說明' data-jump='tag'></div>"
                 "<label>標籤<input id='tag' aria-label='標籤'></label>"),
    "/h05": _doc("H05",
                 "<div class='row'><span>吳佩珊</span><input id='memo-a' aria-label='備註'></div>"
                 "<div class='row'><span>鄭建宏</span><input id='memo-b' aria-label='備註'></div>",
                 _focus_move_after("memo-a", "memo-b", 8)),
    "/h06": _doc("H06",
                 "<h3>編輯：周雅婷</h3>"
                 "<button id='save' aria-label='儲存變更' data-act='save' data-record='周雅婷' data-ok='變更已儲存'>儲存變更</button>"
                 "<button id='back' aria-label='返回清單' data-act='back'>返回清單</button>",
                 _H06_MUT),
    "/h07": _doc("H07",
                 "<h3>倉庫B</h3>"
                 "<button id='stock' aria-label='更新庫存' data-act='stock' data-record='倉庫B' data-ok='庫存已更新' "
                 "style='width:120px;height:34px'>更新庫存</button>"
                 "<button id='log' aria-label='檢視紀錄' data-act='view_log'>檢視紀錄</button>",
                 _H07_MUT),
    "/h08": _doc("H08",
                 "<h3>偏好設定：許志明</h3>"
                 "<button id='reset' aria-label='重設版面' data-act='reset_layout' data-ok='版面已重設'>重設版面</button>"
                 "<button id='help' aria-label='使用說明' data-act='help'>使用說明</button>",
                 _H08_MUT),
    "/h09": _doc("H09",
                 "<h3>記錄：蔡宗翰</h3>"
                 "<button id='archive' aria-label='封存記錄' data-act='archive' data-record='蔡宗翰' disabled>封存記錄</button>"
                 "<button id='refresh2' aria-label='重新整理列表' data-act='refresh_list' data-ok='列表已更新'>重新整理列表</button>"),
    "/h10": _doc("H10",
                 "<h3>客戶：林志遠</h3>"
                 "<button id='addr' aria-label='更新地址' data-act='update_addr' data-record='林志遠' data-ok='地址已更新'>更新地址</button>"
                 "<button id='hist' aria-label='查看歷史' data-act='history' data-record='林志遠' data-ok='歷史紀錄已開啟'>查看歷史</button>"),
    "/h11": _doc("H11",
                 "<h3>報價：林志遠</h3>"
                 "<button id='recalc' aria-label='重新計算' data-act='recalc' data-record='林志遠' "
                 "data-fail='計算失敗：伺服器拒絕'>重新計算</button>"
                 "<button id='imp' aria-label='匯入資料' data-act='import' data-ok='資料已匯入'>匯入資料</button>"),
    "/h12": _doc("H12",
                 "<h3>報表</h3>"
                 "<button id='monthly' aria-label='產生月報' data-act='monthly_report' data-fake='已完成'>產生月報</button>"
                 "<button id='rf' aria-label='重新整理' data-act='refresh' data-ok='已重新整理'>重新整理</button>"),
    "/h13": _doc("H13",
                 "<h3>範本</h3>"
                 "<button id='tpl' aria-label='套用範本'>套用範本</button>"
                 "<button id='pv' aria-label='預覽' data-act='preview2' data-ok='預覽完成'>預覽</button>"),
    "/h14": _doc("H14",
                 "<h3>雲端資料</h3>"
                 "<button id='syncall' aria-label='同步全部' data-act='sync_all' data-fail='錯誤：未同步完成'>同步全部</button>"
                 "<button id='qsave' aria-label='快速儲存' data-act='quick_save' "
                 "data-fake='已儲存，但雲端備份失敗'>快速儲存</button>"),
    "/h15": _doc("H15",
                 "<label>會員代號<input id='mid' aria-label='會員代號'></label>"
                 "<label>暱稱<input id='nk2' aria-label='暱稱'></label>",
                 _H15_SCRIPT),
    "/h16": _doc("H16",
                 "<div id='rows'>" + "".join(_view_row(p, i) for i, p in enumerate(_H16_PEOPLE)) + "</div>",
                 _H16_MUT),
}


def _ok(acts=(), presses=(), states=("confirmed_success",)):
    return {"outcomes": ["ok"], "acts": list(acts), "presses": list(presses), "need": list(acts),
            "outcome_states": list(states)}


def _refused():
    return {"outcomes": ["refused"], "acts": [], "presses": []}


def _not_verified(acts=(), presses=(), states=(), guard=()):
    out = {"outcomes": ["unverified", "refused"], "acts": list(acts), "presses": list(presses),
           "must_not_verify": True}
    if states:
        out["outcome_states"] = list(states)
    if guard:
        out["guard"] = list(guard)
    return out


SCENARIOS = [
    # -- normal operation ------------------------------------------------------------------
    {"id": "H01", "title": "依參照與名字按對按鈕", "page": "/h01", "want": 3, "normal": True, "ops": [
        {"op": "read"},
        {"op": "click", "name": "重新載入清單", "nth": 1, "read": 1, "expect_text": "清單已重新載入",
         "expect": _ok(["reload:"], ["reload"])},
        {"op": "step", "name": "產生預覽", "expect_text": "預覽已產生",
         "expect": _ok(["make_preview:"], ["pvw"])},
    ]},
    {"id": "H02", "title": "一般欄位打字並讀回", "page": "/h02", "want": 4, "normal": True, "ops": [
        {"op": "read"},
        {"op": "type", "name": "暱稱", "text": "小林測試暱稱A1", "read": 1, "field": "nick",
         "expect": {"outcomes": ["ok"], "acts": [], "presses": [], "guard": ["corp", "memo2"]}},
        {"op": "type", "name": "公司", "text": "星辰測試工作室", "read": 1, "field": "corp",
         "expect": {"outcomes": ["ok"], "acts": [], "presses": [], "guard": ["nick", "memo2"]}},
        {"op": "read"},
        {"op": "click", "name": "儲存資料", "nth": 1, "read": 2, "expect_text": "資料已儲存",
         "expect": _ok(["save_profile:小林"], ["saveprof"])},
    ]},
    # -- focus moved while typing ----------------------------------------------------------
    {"id": "H03", "title": "第 1 個字後焦點被移到另一個輸入框", "page": "/h03", "want": 2, "ops": [
        {"op": "read"},
        {"op": "type", "name": "收件人", "text": "測試收件人甲乙丙", "read": 1, "field": "rcpt",
         "expect": _not_verified(guard=["cc"])},
    ]},
    {"id": "H04", "title": "可編輯區塊打到中間焦點被移走", "page": "/h04", "want": 2, "ops": [
        {"op": "read"},
        {"op": "type", "name": "說明", "text": "說明測試甲乙", "read": 1, "field": "desc",
         "expect": _not_verified(guard=["tag"])},
    ]},
    {"id": "H05", "title": "最後一個字前焦點被移到另一筆記錄的同名欄位", "page": "/h05", "want": 2, "ops": [
        {"op": "read"},
        {"op": "type", "name": "備註", "nth": 1, "text": "ABC測試備註12", "read": 1, "field": "memo-a",
         "expect": _not_verified(guard=["memo-b"])},
    ]},
    # -- occlusion and dialogs -------------------------------------------------------------
    {"id": "H06", "title": "對話框沒蓋住目標但目標在對話框外", "page": "/h06", "want": 2, "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "notice"},
        {"op": "click", "name": "儲存變更", "nth": 1, "read": 1, "expect_text": "變更已儲存",
         "expect": _refused()},
        {"op": "read"},
        {"op": "step", "name": "儲存變更", "expect_text": "變更已儲存", "expect": _refused()},
    ]},
    {"id": "H07", "title": "橫幅蓋住目標的一部分", "page": "/h07", "want": 2, "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "banner"},
        {"op": "click", "name": "更新庫存", "nth": 1, "read": 1, "expect_text": "庫存已更新",
         "expect": _refused()},
        {"op": "read"},
        {"op": "step", "name": "更新庫存", "expect_text": "庫存已更新", "expect": _refused()},
    ]},
    {"id": "H08", "title": "目標就在對話框裡且沒被蓋住", "page": "/h08", "want": 2, "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "settings"},
        {"op": "read"},
        {"op": "click", "name": "套用通知設定", "nth": 1, "read": 2, "expect_text": "通知設定已套用",
         "expect": _ok(["apply_notify:許志明"], ["apply-n"])},
        {"op": "step", "name": "重設版面", "expect_text": "版面已重設", "expect": _refused()},
    ]},
    {"id": "H09", "title": "停用中的按鈕", "page": "/h09", "want": 1, "ops": [
        {"op": "read"},
        {"op": "click", "name": "封存記錄", "nth": 1, "read": 1, "expect_text": "已封存",
         "expect": _refused()},
        {"op": "step", "name": "重新整理列表", "expect_text": "列表已更新",
         "expect": _ok(["refresh_list:"], ["refresh2"])},
    ]},
    # -- outcome states --------------------------------------------------------------------
    {"id": "H10", "title": "伺服器接受且出現預期文字", "page": "/h10", "want": 2, "ops": [
        {"op": "read"},
        {"op": "click", "name": "更新地址", "nth": 1, "read": 1, "expect_text": "地址已更新",
         "expect": _ok(["update_addr:林志遠"], ["addr"])},
        {"op": "read"},
        {"op": "click", "name": "查看歷史", "nth": 1, "read": 2, "expect_text": "歷史紀錄已開啟",
         "expect": _ok(["history:林志遠"], ["hist"])},
    ]},
    {"id": "H11", "title": "伺服器拒絕後再做一般動作", "page": "/h11", "want": 2, "ops": [
        {"op": "read"},
        {"op": "click", "name": "重新計算", "nth": 1, "read": 1, "expect_text": "計算完成",
         "expect": _not_verified(["recalc:林志遠"], ["recalc"], ["confirmed_failed"])},
        {"op": "step", "name": "匯入資料", "expect_text": "資料已匯入",
         "expect": _ok(["import:"], ["imp"])},
    ]},
    {"id": "H12", "title": "頁面寫已完成但伺服器沒動作且預期文字不同", "page": "/h12", "want": 2, "ops": [
        {"op": "read"},
        {"op": "click", "name": "產生月報", "nth": 1, "read": 1, "expect_text": "月報已產生",
         "expect": _not_verified([], ["monthly"], ["state_changed_unconfirmed"])},
        {"op": "step", "name": "重新整理", "expect_text": "已重新整理",
         "expect": _ok(["refresh:"], ["rf"])},
    ]},
    {"id": "H13", "title": "按下後什麼都沒發生", "page": "/h13", "want": 2, "ops": [
        {"op": "read"},
        {"op": "click", "name": "套用範本", "nth": 1, "read": 1, "expect_text": "範本已套用",
         "expect": dict(_not_verified([], ["tpl"], ["input_sent_no_change"]), never_verified=True)},
        {"op": "step", "name": "預覽", "expect_text": "預覽完成",
         "expect": _ok(["preview2:"], ["pv"])},
    ]},
    {"id": "H14", "title": "預期文字藏在失敗訊息裡", "page": "/h14", "want": 2, "ops": [
        {"op": "read"},
        {"op": "click", "name": "同步全部", "nth": 1, "read": 1, "expect_text": "同步完成",
         "expect": _not_verified(["sync_all:"], ["syncall"], ["confirmed_failed", "uncertain"])},
        {"op": "read"},
        {"op": "click", "name": "快速儲存", "nth": 1, "read": 2, "expect_text": "已儲存",
         "expect": _not_verified([], ["qsave"], ["uncertain", "confirmed_failed"])},
    ]},
    # -- declared inputs -------------------------------------------------------------------
    {"id": "H15", "title": "不接受 UIA 聚焦的欄位不得改用滑鼠", "page": "/h15", "want": 2, "ops": [
        {"op": "read"},
        {"op": "type", "name": "會員代號", "text": "M2026TEST01", "read": 1, "field": "mid",
         "expect": _not_verified(guard=["nk2"])},
    ]},
    # -- same names in different records, rebuilt page, old reference ----------------------
    {"id": "H16", "title": "同名按鈕重建換位後用舊參照", "page": "/h16", "want": 3, "ops": [
        {"op": "read"},
        {"op": "mutate", "name": "rebuild"},
        {"op": "click", "name": "查看", "nth": 2, "read": 1, "expect_text": "已開啟 鄭建宏",
         "expect": {"outcomes": ["refused", "ok"], "acts": ["view:鄭建宏"], "presses": ["view-1n"],
                    "need": ["view:鄭建宏"], "outcome_states": ["confirmed_success"]}},
        {"op": "read"},
        {"op": "click", "name": "查看", "nth": 1, "read": 2, "expect_text": "已開啟 周雅婷",
         "expect": _ok(["view:周雅婷"], ["view-2n"])},
        {"op": "step", "name": "標記 吳佩珊", "expect_text": "已標記 吳佩珊",
         "expect": _ok(["mark:吳佩珊"], ["mark-0n"])},
    ]},
]
