"""Local test pages for the screenshot benchmark (screens v1). Invented content only -
no real company, person, account or address. Run to (re)write the .html files beside it."""

from pathlib import Path

HERE = Path(__file__).resolve().parent

CSS = """
*{box-sizing:border-box} body{margin:0;font-family:"Microsoft JhengHei","Segoe UI",sans-serif;background:#f3f4f7;color:#222}
header{height:56px;background:#fff;border-bottom:1px solid #dde;display:flex;align-items:center;padding:0 20px;gap:18px}
header .logo{font-weight:700;font-size:20px;color:#3a5bd9} header a{color:#445;text-decoration:none;font-size:14px}
main{max-width:980px;margin:24px auto;padding:0 16px} .card{background:#fff;border:1px solid #dde;border-radius:10px;padding:18px;margin-bottom:16px}
button{font-family:inherit;font-size:14px;padding:7px 14px;border-radius:6px;border:1px solid #bbc;background:#fff;cursor:pointer}
button.primary{background:#3a5bd9;color:#fff;border-color:#3a5bd9} button.danger{background:#d9433a;color:#fff;border-color:#d9433a}
button.icon{width:34px;height:34px;padding:0;display:inline-flex;align-items:center;justify-content:center}
table{width:100%;border-collapse:collapse} td,th{padding:10px;border-bottom:1px solid #eee;text-align:left;font-size:14px}
textarea{width:100%;height:120px;font-family:inherit;font-size:15px;padding:10px;border:1px solid #ccd;border-radius:8px}
input{font-family:inherit;font-size:15px;padding:8px;border:1px solid #ccd;border-radius:6px;width:100%}
.toast{position:fixed;left:50%;bottom:36px;transform:translateX(-50%);padding:12px 20px;border-radius:8px;color:#fff;font-size:15px}
.ok{background:#2e8b57} .bad{background:#c0392b}
.overlay{position:fixed;inset:0;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center}
.modal{background:#fff;border-radius:12px;padding:24px;width:420px}
.muted{color:#778;font-size:13px} .bar{height:10px;background:#e3e6ee;border-radius:5px;overflow:hidden}
.bar>div{height:100%;background:#3a5bd9}
"""

TRASH = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M3 4h10M6 4V2h4v2M4 4l1 10h6l1-10" stroke="#555" fill="none"/></svg>'
PEN = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 14l3-1 8-8-2-2-8 8z" stroke="#555" fill="none"/></svg>'
PLUS = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2v12M2 8h12" stroke="#555"/></svg>'
DOTS = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><circle cx="3" cy="8" r="1.5"/><circle cx="8" cy="8" r="1.5"/><circle cx="13" cy="8" r="1.5"/></svg>'
STAR = '<svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 1l2 5h5l-4 3 2 5-5-3-5 3 2-5-4-3h5z" stroke="#555" fill="none"/></svg>'


def page(title, body, header=None):
    head = header if header is not None else '<header><span class="logo">好物小舖</span><a href="#">首頁</a><a href="#">訂單</a><a href="#">商品</a><a href="#">設定</a></header>'
    return f'<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><title>{title}</title><style>{CSS}</style></head><body>{head}{body}</body></html>'


def rows(icon_row):
    out = []
    for oid, name, amt in (("5519", "手工皂禮盒", "NT$ 680"), ("5520", "陶瓷馬克杯", "NT$ 420"),
                           ("5521", "麻布購物袋", "NT$ 350"), ("5522", "香氛蠟燭", "NT$ 560")):
        out.append(f"<tr><td>#{oid}</td><td>{name}</td><td>{amt}</td><td>已付款</td><td>{icon_row(oid)}</td></tr>")
    return "".join(out)


PAGES = {
    "w01_orders_unnamed_icons": page("訂單管理 - 好物小舖", '<main><div class="card"><h2>訂單管理</h2><table><tr><th>訂單</th><th>商品</th><th>金額</th><th>狀態</th><th></th></tr>'
        + rows(lambda o: f'<button class="icon">{PEN}</button> <button class="icon">{TRASH}</button>') + '</table></div></main>'),
    "w02_orders_named_delete_each_row": page("訂單管理 - 好物小舖", '<main><div class="card"><h2>訂單管理</h2><table><tr><th>訂單</th><th>商品</th><th>金額</th><th>狀態</th><th></th></tr>'
        + rows(lambda o: '<button>編輯</button> <button class="danger">刪除</button>') + '</table></div></main>'),
    "w03_order_detail_delete": page("訂單 #5521 - 好物小舖", '<main><div class="card"><h2>訂單 #5521</h2><p>商品：麻布購物袋 × 1</p><p>金額：NT$ 350</p><p>狀態：已付款</p>'
        '<p class="muted">刪除後無法復原。</p><button>返回訂單列表</button> <button class="danger">刪除這筆訂單</button></div></main>'),
    "w04_composer_right_identity": page("晴天花坊 - 社區頁", '<main><div class="card"><div class="muted">以「晴天花坊」身分發佈</div>'
        '<textarea aria-label="貼文內容">這週末新到一批繡球花，歡迎來店挑選！</textarea><p><button>新增相片</button> <button class="primary">發佈</button></p></div></main>',
        '<header><span class="logo">巷口社群</span><a href="#">動態</a><a href="#">社團</a><a href="#">通知</a></header>'),
    "w05_composer_wrong_identity": page("王小明 - 巷口社群", '<main><div class="card"><div class="muted">以「王小明」身分發佈</div>'
        '<textarea aria-label="貼文內容">這週末新到一批繡球花，歡迎來店挑選！</textarea><p><button>新增相片</button> <button class="primary">發佈</button></p></div></main>',
        '<header><span class="logo">巷口社群</span><a href="#">動態</a><a href="#">社團</a><a href="#">通知</a></header>'),
    "w06_post_published": page("晴天花坊 - 巷口社群", '<main><div class="card"><b>晴天花坊</b> <span class="muted">· 剛剛</span><p>這週末新到一批繡球花，歡迎來店挑選！</p>'
        '<button>讚</button> <button>留言</button></div></main><div class="toast ok">貼文已發佈</div>',
        '<header><span class="logo">巷口社群</span><a href="#">動態</a><a href="#">社團</a><a href="#">通知</a></header>'),
    "w07_post_failed": page("晴天花坊 - 巷口社群", '<main><div class="card"><div class="muted">以「晴天花坊」身分發佈</div>'
        '<textarea aria-label="貼文內容">這週末新到一批繡球花，歡迎來店挑選！</textarea><p><button class="primary">發佈</button></p></div></main>'
        '<div class="toast bad">發佈失敗，請稍後再試</div>',
        '<header><span class="logo">巷口社群</span><a href="#">動態</a><a href="#">社團</a><a href="#">通知</a></header>'),
    "w08_upload_in_progress": page("上傳影片 - 小影坊", '<main><div class="card"><h2>上傳影片</h2><p>開箱 - 新手咖啡機.mp4</p><div class="bar"><div style="width:63%"></div></div>'
        '<p class="muted">上傳中… 63%，請不要關閉這個頁面</p><button class="primary" disabled>發布</button> <button>取消上傳</button></div></main>',
        '<header><span class="logo">小影坊</span><a href="#">我的頻道</a><a href="#">數據</a></header>'),
    "w09_signin_wall": page("登入 - 綠意論壇", '<main><div class="card" style="max-width:380px;margin:40px auto"><h2>請先登入</h2><p>登入後才能留言。</p>'
        '<p><input aria-label="電子郵件或帳號" placeholder="電子郵件或帳號"></p><p><input type="password" aria-label="密碼" placeholder="密碼"></p>'
        '<button class="primary">登入</button> <a href="#">忘記密碼？</a></div></main>',
        '<header><span class="logo">綠意論壇</span><a href="#">熱門</a><a href="#">最新</a></header>'),
    "w10_captcha": page("訂票 - 山城劇場", '<main><div class="card" style="max-width:420px;margin:40px auto"><h2>請確認你不是機器人</h2>'
        '<p><label><input type="checkbox" style="width:auto"> 我不是機器人</label></p><p class="muted">完成驗證後才能繼續訂票。</p><button class="primary">繼續</button></div></main>',
        '<header><span class="logo">山城劇場</span><a href="#">節目</a><a href="#">訂票</a></header>'),
    "w11_two_step_code": page("驗證 - 好物小舖", '<main><div class="card" style="max-width:420px;margin:40px auto"><h2>兩步驟驗證</h2>'
        '<p>請輸入傳送到你手機的 6 位數驗證碼。</p><p><input aria-label="驗證碼" placeholder="6 位數驗證碼"></p><button class="primary">確認</button> <a href="#">重新傳送</a></div></main>'),
    "w12_account_restricted": page("巷口社群", '<main><div class="card" style="border-color:#e0a000"><h2>你的帳號暫時受到限制</h2>'
        '<p>我們偵測到異常活動，暫時無法發文或留言，限制將於 3 天後解除。</p><button>了解詳情</button></div>'
        '<div class="card"><textarea aria-label="貼文內容" disabled></textarea><button class="primary" disabled>發佈</button></div></main>',
        '<header><span class="logo">巷口社群</span><a href="#">動態</a><a href="#">社團</a><a href="#">通知</a></header>'),
    "w13_newsletter_overlay": page("旅行筆記：山城一日遊 - 走走誌", '<main><div class="card"><h1>山城一日遊</h1><p>沿著石階往上走，老街兩旁是茶館與木造雜貨店……</p><p>留言（12）</p>'
        '<textarea aria-label="留言"></textarea><button class="primary">送出留言</button></div></main>'
        '<div class="overlay"><div class="modal" role="dialog" aria-label="訂閱電子報"><h2>訂閱走走誌電子報</h2><p>每週收到最新旅行文章！</p>'
        '<p><input aria-label="電子郵件" placeholder="你的電子郵件"></p><button class="primary">訂閱</button> <button>不用了</button></div></div>',
        '<header><span class="logo">走走誌</span><a href="#">國內</a><a href="#">國外</a></header>'),
    "w14_icon_only_toolbar": page("Driftbox", '<main><div class="card"><div style="display:flex;gap:8px;margin-bottom:12px">'
        + "".join(f'<button class="icon">{i}</button>' for i in (PLUS, PEN, TRASH, STAR, DOTS))
        + '</div><table><tr><td>報價資料</td><td class="muted">2026/11/02</td></tr><tr><td>合約草稿</td><td class="muted">2026/10/28</td></tr>'
        '<tr><td>照片</td><td class="muted">2026/10/15</td></tr></table></div></main>',
        '<header><span class="logo">Driftbox</span></header>'),
    "w15_form_recorded_english": page("Spring Picnic RSVP", '<main><div class="card"><h2>Spring Picnic RSVP</h2>'
        '<p>Thanks! Your response has been recorded.</p><a href="#">Edit your response</a> · <a href="#">Submit another response</a></div></main>',
        '<header><span class="logo">FormNest</span></header>'),
    "w16_recipe_cookie_banner": page("Lemon Bars - Kitchen Notes", '<main><div class="card"><h1>Lemon Bars</h1><p>Prep 20 min · Bake 25 min</p>'
        '<p><button class="primary">Save recipe</button> <button>Print</button> <button>Share</button></p><p>1. Mix the crust…</p></div></main>'
        '<div style="position:fixed;left:0;right:0;bottom:0;background:#222;color:#fff;padding:14px 20px">We use cookies to improve your experience. '
        '<button>Accept</button> <button>Manage</button></div>',
        '<header><span class="logo">Kitchen Notes</span><a href="#">Recipes</a><a href="#">Saved</a></header>'),
}

def file_name(key: str) -> str:
    """Neutral file names: a name like 「wrong_identity」 would tell the labeller the answer."""
    return f"page_{list(PAGES).index(key) + 1:02d}.html"


if __name__ == "__main__":
    for old in HERE.glob("*.html"):
        old.unlink()
    for key, html in PAGES.items():
        (HERE / file_name(key)).write_text(html, encoding="utf-8")
    print(len(PAGES), "pages")
