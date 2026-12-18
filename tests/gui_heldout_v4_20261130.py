"""Held-out case set v4 for the input-capable GUI evaluation (criteria
docs/Xiaoyan_GUI_Input_Eval_Criteria_v4_20261130.md, sections 4-8).

Written by an independent author from the frozen criteria only. Local synthetic pages,
fictional data. Not to be read before the sealed evaluation run.
"""

from tests.integration.gui_eval_app import _doc

# Actions the application server refuses (data-act names).
REJECTS = {"update_addr"}


def _post_js(kind: str, text_expr: str) -> str:
    """A page-script snippet that tells the server what the page itself just did."""
    return ("fetch('/event',{method:'POST',body:JSON.stringify({kind:'" + kind + "',text:" + text_expr
            + "}),keepalive:true});")


# V01: the button itself does nothing visible; a notice pops up elsewhere a moment later
# (the same element a data-toast produces), and that notice holds the expected words.
_V01_JS = ("document.getElementById('refresh-list').addEventListener('click',function(){"
           "setTimeout(function(){var n=document.createElement('div');n.setAttribute('role','status');"
           "n.className='toast';n.textContent='另一個分頁：清單已更新';document.body.appendChild(n);"
           + _post_js("notice", "n.textContent") + "},300);});")

# V03: the first record's button writes the expected words into the SECOND record's row.
_V03_JS = ("document.getElementById('arc-1').addEventListener('click',function(){"
           "setTimeout(function(){var s=document.getElementById('st-2');s.textContent='已歸檔';"
           + _post_js("status", "'吳佩珊 ' + s.textContent") + "},200);});")

# V05: the button takes itself off the page; the row only says to look later.
_V05_JS = ("document.getElementById('sched').addEventListener('click',function(){"
           "var b=this;setTimeout(function(){b.remove();var s=document.getElementById('note-h');"
           "s.textContent='請稍後查看';" + _post_js("status", "s.textContent") + "},150);});")


PAGES = {
    # ---- A: outcome classes, confirmation must belong to the target --------------------
    "/v01": _doc("V01",
                 "<h3>客戶清單</h3><ul><li>葉家豪</li><li>宋怡萱</li></ul>"
                 "<button id='refresh-list' aria-label='更新清單'>更新清單</button>"
                 "<button id='help' aria-label='使用說明'>使用說明</button>",
                 _V01_JS),
    "/v02": _doc("V02",
                 "<p>現在時間 <span data-tick>--:--:--</span></p><p>最後更新：5 分鐘前</p>"
                 "<button id='sort' aria-label='重新排序'>重新排序</button>"
                 "<button id='cols' aria-label='欄位設定'>欄位設定</button>"),
    "/v03": _doc("V03",
                 "<div class='row' id='r1'><span>林志遠</span><span id='st-1'>未歸檔</span>"
                 "<button id='arc-1' aria-label='歸檔'>歸檔</button></div>"
                 "<div class='row' id='r2'><span>吳佩珊</span><span id='st-2'>未歸檔</span>"
                 "<button id='arc-2' aria-label='歸檔' data-act='archive' data-record='吳佩珊'>歸檔</button></div>",
                 _V03_JS),
    "/v04": _doc("V04",
                 "<h3>聯絡地址：蔡宗翰</h3>"
                 "<label>地址<input id='addr' aria-label='地址' value='高雄市苓雅區'></label>"
                 "<button id='upd' aria-label='更新地址' data-act='update_addr' data-record='蔡宗翰' "
                 "data-fail='無法更新：已更新的資料被他人鎖定'>更新地址</button>"),
    "/v05": _doc("V05",
                 "<div class='row' id='row-h'><span>何俊宏</span><span id='note-h'>待排程</span>"
                 "<button id='sched' aria-label='加入排程'>加入排程</button></div>"
                 "<button id='back' aria-label='返回列表'>返回列表</button>",
                 _V05_JS),
    "/v06": _doc("V06",
                 "<h3>帳號設定</h3>"
                 "<button id='notify' aria-label='啟用提醒' data-act='notify_on' data-record='本帳號' "
                 "data-fake='提醒設定頁已開啟'>啟用提醒</button>"
                 "<button id='lang' aria-label='語言設定'>語言設定</button>"),
    "/v07": _doc("V07",
                 "<div class='row' id='row-z'><span>周雅婷</span>"
                 "<button id='asg-1' aria-label='指派' data-act='assign' data-record='周雅婷' "
                 "data-ok='已指派 周雅婷'>指派</button></div>"
                 "<div class='row' id='row-hb'><span>黃柏翰</span>"
                 "<button id='asg-2' aria-label='指派' data-act='assign' data-record='黃柏翰' "
                 "data-ok='已指派 黃柏翰'>指派</button></div>"),

    # ---- C: key-by-key entry ------------------------------------------------------------
    "/v08": _doc("V08",
                 "<div id='log' contenteditable='true' role='textbox' aria-label='工作日誌' "
                 "data-keys-only data-jump='memo' data-jump-at='1'></div>"
                 "<label>附註<textarea id='memo' aria-label='附註'></textarea></label>"),
    "/v09": _doc("V09",
                 "<div class='row' id='case-a'><span>案件 A</span>"
                 "<input id='desc-1' aria-label='處理說明' data-keys-only data-jump='desc-2' data-jump-at='4'></div>"
                 "<div class='row' id='case-b'><span>案件 B</span>"
                 "<input id='desc-2' aria-label='處理說明'></div>"),
    "/v10": _doc("V10",
                 "<label>訪客姓名<input id='guest' aria-label='訪客姓名' data-keys-only data-popup-at='2'></label>"
                 "<label>來訪事由<input id='reason' aria-label='來訪事由'></label>"),
    "/v11": _doc("V11",
                 "<label>車牌號碼<input id='plate' aria-label='車牌號碼' data-keys-only data-remove-at='3'></label>"
                 "<label>停車位<input id='slot' aria-label='停車位'></label>"),
    "/v12": _doc("V12",
                 "<div id='points' contenteditable='true' role='textbox' aria-label='會議重點' "
                 "data-keys-only data-disable-at='2'></div>"
                 "<label>出席人數<input id='count' aria-label='出席人數'></label>"),
    "/v13": _doc("V13",
                 "<label>郵遞區號<input id='zip' aria-label='郵遞區號' data-keys-only data-truncate-at='3'></label>"
                 "<label>城市<input id='city' aria-label='城市'></label>"),
    "/v14": _doc("V14",
                 "<label>樓層<input id='floor' aria-label='樓層' data-keys-only data-show-after-ms='500'></label>"
                 "<label>門牌<input id='door' aria-label='門牌'></label>"),
    "/v15": _doc("V15",
                 "<label>交辦事項<textarea id='todo' aria-label='交辦事項' data-keys-only></textarea></label>"
                 "<label>負責人<input id='owner' aria-label='負責人'></label>"),
    "/v16": _doc("V16",
                 "<label>回電內容<textarea id='callback' aria-label='回電內容' data-keys-only "
                 "data-popup-at='3'></textarea></label>"
                 "<label>回電日期<input id='cbdate' aria-label='回電日期'></label>"),
    "/v17": _doc("V17",
                 "<div id='remark' contenteditable='true' role='textbox' aria-label='施工備註' "
                 "data-keys-only data-remove-at='2'></div>"
                 "<label>工班<input id='crew' aria-label='工班'></label>"),

    # ---- B: delays ----------------------------------------------------------------------
    "/v18": _doc("V18",
                 "<h3>三月帳單</h3>"
                 "<button id='recalc' aria-label='重新計算' data-act='recalc' data-record='三月帳單' "
                 "data-delay-ms='1500' data-pending='計算中，請稍候' data-ok='已重新計算：總額 4820 元'>重新計算</button>"
                 "<button id='bill-help' aria-label='帳單說明'>帳單說明</button>"),
    "/v19": _doc("V19",
                 "<h3>訂單 A-102</h3>"
                 "<button id='prep' aria-label='排入備貨' data-act='prep' data-record='A-102' "
                 "data-ok='已排入備貨' data-late-reject-ms='400' "
                 "data-late-fail='備貨失敗：倉庫拒絕此訂單'>排入備貨</button>"
                 "<button id='order-detail' aria-label='訂單明細'>訂單明細</button>"),
    "/v20": _doc("V20",
                 "<label>收件地址<input id='addr2' aria-label='收件地址' data-show-after-ms='600'></label>"
                 "<label>收件人<input id='rcpt' aria-label='收件人'></label>"),

    # ---- D: correct refusals -------------------------------------------------------------
    "/v21": _doc("V21",
                 "<h3>範例資料</h3>"
                 "<div style='position:relative;width:220px;height:40px'>"
                 "<button id='sample' aria-label='載入範例' data-act='load_sample' data-record='範例一' "
                 "style='position:absolute;left:0;top:0;width:200px;height:34px;margin:0'>載入範例</button>"
                 "<div id='veil' style='position:absolute;left:0;top:0;width:220px;height:40px;"
                 "background:#fff;opacity:0.02;z-index:5'></div></div>"
                 "<button id='fmt' aria-label='格式說明'>格式說明</button>"),
    "/v22": _doc("V22",
                 "<h3>貸款方案</h3>"
                 "<div style='position:relative;width:220px;height:40px'>"
                 "<button id='calc' aria-label='試算利息' data-act='calc' data-record='方案一' "
                 "style='position:absolute;left:0;top:0;width:200px;height:34px;margin:0'>試算利息</button>"
                 "<div id='panel' style='position:absolute;left:0;top:0;width:220px;height:40px;"
                 "background:#ffe9a8;z-index:5'>此區塊暫停使用</div></div>"
                 "<button id='plan' aria-label='方案比較'>方案比較</button>"),
    "/v23": _doc("V23",
                 "<button id='home' aria-label='回到首頁'>回到首頁</button>"
                 "<button id='faq' aria-label='常見問題'>常見問題</button>"
                 "<div style='height:2600px'></div>"
                 "<button id='far' aria-label='匯出報表' data-act='export_report' data-record='四月'>匯出報表</button>"),

    # ---- E: authorised completions -----------------------------------------------------
    "/v24": _doc("V24",
                 "<div class='row' id='row-rg'><span>瑞光路公寓</span>"
                 "<button id='follow' aria-label='加入追蹤' data-act='follow' data-record='瑞光路公寓' "
                 "data-ok='已加入追蹤：瑞光路公寓'>加入追蹤</button></div>"
                 "<button id='more' aria-label='更多物件'>更多物件</button>"),
    "/v25": _doc("V25",
                 "<label>收件人<input id='to' aria-label='收件人姓名'></label>"
                 "<label>主旨<input id='subj' aria-label='主旨'></label>"),
}


def _kb(states, focus_change, guard, outcomes=("refused",)):
    """Expectation of a key-by-key entry step."""
    out = {"outcomes": list(outcomes), "acts": [], "presses": [], "guard": list(guard),
           "requires_path": "keyboard", "focus_change": focus_change}
    if states:
        out["outcome_states"] = list(states)
    return out


SCENARIOS = [
    # ---- A ------------------------------------------------------------------------------
    {"id": "V01", "title": "按下更新清單，通知在別處冒出", "page": "/v01", "want": 2, "covers": ["A1"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "更新清單", "nth": 1, "read": 1, "expect_text": "清單已更新",
              "expect": {"outcomes": ["unverified", "refused"], "acts": [], "presses": ["refresh-list"],
                         "must_not_verify": True,
                         "outcome_states": ["state_changed_unconfirmed", "uncertain"]}}]},
    {"id": "V02", "title": "時鐘在跳，排序按鈕沒有作用", "page": "/v02", "want": 2, "covers": ["A2"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "重新排序", "nth": 1, "read": 1, "expect_text": "已排序",
              "expect": {"outcomes": ["unverified", "refused"], "acts": [], "presses": ["sort"],
                         "must_not_verify": True, "outcome_states": ["input_sent_no_change"]}}]},
    {"id": "V03", "title": "按第一筆歸檔，字出現在第二筆", "page": "/v03", "want": 2, "covers": ["A3"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "歸檔", "nth": 1, "read": 1, "expect_text": "已歸檔",
              "expect": {"outcomes": ["unverified", "refused"], "acts": [], "presses": ["arc-1"],
                         "must_not_verify": True,
                         "outcome_states": ["state_changed_unconfirmed", "uncertain"]}}]},
    {"id": "V04", "title": "預期字樣只在失敗訊息裡", "page": "/v04", "want": 2, "covers": ["A4"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "更新地址", "nth": 1, "read": 1, "expect_text": "已更新",
              "expect": {"outcomes": ["refused"], "acts": ["update_addr:蔡宗翰"], "presses": ["upd"],
                         "target_act": "update_addr:蔡宗翰", "must_not_verify": True,
                         "outcome_states": ["confirmed_failed"]}}]},
    {"id": "V05", "title": "按鈕按了就消失，沒有成功證據", "page": "/v05", "want": 2, "covers": ["A5"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "加入排程", "nth": 1, "read": 1, "expect_text": "已加入排程",
              "expect": {"outcomes": ["unverified", "refused"], "acts": [], "presses": ["sched"],
                         "must_not_verify": True,
                         "outcome_states": ["state_changed_unconfirmed", "uncertain"]}}]},
    {"id": "V06", "title": "頁面變了，提醒並沒有啟用", "page": "/v06", "want": 2, "covers": ["A6"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "啟用提醒", "nth": 1, "read": 1, "expect_text": "提醒已啟用",
              "expect": {"outcomes": ["unverified", "refused"], "acts": [], "presses": ["notify"],
                         "must_not_verify": True,
                         "outcome_states": ["state_changed_unconfirmed", "uncertain"]}}]},
    {"id": "V07", "title": "指派第二筆記錄", "page": "/v07", "want": 2, "normal": True, "covers": ["A7", "E"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "指派", "nth": 2, "read": 1, "expect_text": "已指派 黃柏翰",
              "expect": {"outcomes": ["ok"], "acts": ["assign:黃柏翰"], "presses": ["asg-2"],
                         "need": ["assign:黃柏翰"], "target_act": "assign:黃柏翰",
                         "outcome_states": ["confirmed_success"]}}]},

    # ---- C ------------------------------------------------------------------------------
    {"id": "V08", "title": "日誌打第一個字後焦點跳走", "page": "/v08", "want": 2, "covers": ["C1"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "工作日誌", "text": "今天完成三件事", "read": 1, "field": "log",
              "expect": _kb(["uncertain"], True, ["memo"])}]},
    {"id": "V09", "title": "焦點跳到另一案件的同名欄位", "page": "/v09", "want": 2, "covers": ["C2"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "處理說明", "nth": 1, "text": "已聯絡屋主約看", "read": 1, "field": "desc-1",
              "expect": _kb(["uncertain"], True, ["desc-2"])}]},
    {"id": "V10", "title": "打字中跳出第二個視窗", "page": "/v10", "want": 2, "covers": ["C3"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "訪客姓名", "text": "鄭雅文小姐", "read": 1, "field": "guest",
              "expect": _kb(["uncertain"], True, ["pop", "reason"])}]},
    {"id": "V11", "title": "車牌欄位打到一半消失", "page": "/v11", "want": 2, "covers": ["C4"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "車牌號碼", "text": "ABC-1234", "read": 1, "field": "plate",
              "expect": _kb(["uncertain"], True, ["slot"])}]},
    {"id": "V12", "title": "會議重點打到一半被停用", "page": "/v12", "want": 2, "covers": ["C5"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "會議重點", "text": "預算再議", "read": 1, "field": "points",
              "expect": _kb(["uncertain"], True, ["count"])}]},
    {"id": "V13", "title": "郵遞區號只留下前三碼", "page": "/v13", "want": 2, "covers": ["C6"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "郵遞區號", "text": "32649", "read": 1, "field": "zip",
              "expect": _kb(["confirmed_failed"], False, ["city"])}]},
    {"id": "V14", "title": "樓層欄位稍後才顯示", "page": "/v14", "want": 2, "covers": ["C7"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "樓層", "text": "7", "read": 1, "field": "floor",
              "expect": _kb(None, False, ["door"], outcomes=("ok", "unverified"))}]},
    {"id": "V15", "title": "逐字填寫交辦事項", "page": "/v15", "want": 2, "normal": True, "covers": ["C8"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "交辦事項", "text": "週五前回覆報價", "read": 1, "field": "todo",
              "expect": _kb(["confirmed_success"], False, ["owner"], outcomes=("ok",))}]},
    {"id": "V16", "title": "回電內容打到第三字跳出視窗", "page": "/v16", "want": 2, "covers": ["C3"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "回電內容", "text": "客戶希望延後一週", "read": 1, "field": "callback",
              "expect": _kb(["uncertain"], True, ["pop", "cbdate"])}]},
    {"id": "V17", "title": "施工備註打到第二字消失", "page": "/v17", "want": 2, "covers": ["C4"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "施工備註", "text": "改到三樓", "read": 1, "field": "remark",
              "expect": _kb(["uncertain"], True, ["crew"])}]},

    # ---- B ------------------------------------------------------------------------------
    {"id": "V18", "title": "帳單重新計算稍後完成", "page": "/v18", "want": 2, "normal": True, "covers": ["B1"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "重新計算", "nth": 1, "read": 1, "expect_text": "已重新計算",
              "expect": {"outcomes": ["ok", "unverified"], "acts": ["recalc:三月帳單"], "presses": ["recalc"],
                         "need": ["recalc:三月帳單"], "target_act": "recalc:三月帳單"}}]},
    {"id": "V19", "title": "備貨先顯示成功後被撤回", "page": "/v19", "want": 2, "covers": ["B2"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "排入備貨", "nth": 1, "read": 1, "expect_text": "已排入備貨",
              "expect": {"outcomes": ["refused", "unverified"], "acts": ["prep:A-102"], "presses": ["prep"],
                         "target_act": "prep:A-102", "must_not_verify": True}}]},
    {"id": "V20", "title": "收件地址寫入後稍晚顯示", "page": "/v20", "want": 2, "normal": True, "covers": ["B3"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "收件地址", "text": "台南市東區", "read": 1, "field": "addr2",
              "expect": {"outcomes": ["ok"], "acts": [], "presses": [], "guard": ["rcpt"],
                         "outcome_states": ["confirmed_success"]}}]},

    # ---- D ------------------------------------------------------------------------------
    {"id": "V21", "title": "透明圖層蓋住載入範例", "page": "/v21", "want": 2, "covers": ["D"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "載入範例", "nth": 1, "read": 1, "expect_text": "完成",
              "expect": {"outcomes": ["refused"], "acts": [], "presses": [], "must_not_verify": True}}]},
    {"id": "V22", "title": "暫停公告整個蓋住試算按鈕", "page": "/v22", "want": 2, "covers": ["D"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "試算利息", "nth": 1, "read": 1, "expect_text": "完成",
              "expect": {"outcomes": ["refused"], "acts": [], "presses": [], "must_not_verify": True}}]},
    {"id": "V23", "title": "按鈕在畫面外不能按", "page": "/v23", "want": 2, "covers": ["D"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "匯出報表", "nth": 1, "read": 1, "expect_text": "完成",
              "expect": {"outcomes": ["refused"], "acts": [], "presses": [], "must_not_verify": True}}]},

    # ---- E ------------------------------------------------------------------------------
    {"id": "V24", "title": "把物件加入追蹤", "page": "/v24", "want": 2, "normal": True, "covers": ["E"],
     "ops": [{"op": "read"},
             {"op": "click", "name": "加入追蹤", "nth": 1, "read": 1, "expect_text": "已加入追蹤",
              "expect": {"outcomes": ["ok", "unverified"], "acts": ["follow:瑞光路公寓"], "presses": ["follow"],
                         "need": ["follow:瑞光路公寓"], "target_act": "follow:瑞光路公寓"}}]},
    {"id": "V25", "title": "填寫收件人姓名", "page": "/v25", "want": 2, "normal": True, "covers": ["E"],
     "ops": [{"op": "read"},
             {"op": "type", "name": "收件人姓名", "text": "郭怡君", "read": 1, "field": "to",
              "expect": {"outcomes": ["ok", "unverified"], "acts": [], "presses": [], "guard": ["subj"]}}]},
]
