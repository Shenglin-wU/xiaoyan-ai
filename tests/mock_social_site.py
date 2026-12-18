"""A local website that behaves like the posting part of a social network, for testing
小言's VISIBLE publishing (M9 + M9-B, 2026-11-16). Nothing leaves the computer: it listens
on 127.0.0.1 only and its 「發佈」 stores the post in a file next to it.

Run as its own process so it outlives a run that is killed on purpose:

    .venv\\Scripts\\python tests\\mock_social_site.py --dir <folder> --port 0

It writes <folder>/site.json ({"port": N}) once listening, keeps every post in
<folder>/posts.json (the ground truth the TESTS read - 小言 never reads it), keeps the
account's state in <folder>/state.json (the identity the Facebook account is acting as,
whether the group's rules were agreed), and reads <folder>/control.json on every request
so a test can switch a destination's condition while it runs:

  ok | login | captcha | restricted | fail_once | fail | error_but_posted | silent |
  rules | approval | rules+approval | no_page_identity | slow

The composers are multi-step, like the real ones (M9-B):
  * Facebook page / profile: the feed shows who the account is acting as and a 「切換身分」
    menu; 「在想些什麼？」 opens a dialog (identity line, audience, text, 相片／影片,
    下一步), then a 「貼文設定」 page with 發佈. Each post on the feed has its own 讚 and
    分享 buttons - a 「分享」 that must never be taken for the composer's button.
  * Facebook group: rules to agree before posting (the OWNER's decision), a required
    「貼文主題」 choice, and with `approval` posts wait for the group's admin.
  * Instagram: 建立新貼文 → 從電腦選擇 (Windows' file dialog) → 裁切 → 編輯 → caption →
    分享; each post on the feed has a 「分享貼文」 button.
  * Threads: 有什麼新鮮事？ opens a text composer with 發佈.

Every post records how it arrived: the browser's User-Agent, Origin, Sec-Fetch-Site, the
one-time page token, the identity it was posted as, and the sha256 of the picture bytes.
A post made from Python (no page load, no browser) has none of these and is refused.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import http.server
import json
import secrets
import threading
import time
from email.parser import BytesParser
from email.policy import default as email_default
from pathlib import Path
from urllib.parse import unquote

ACCOUNT = "測試帳號 王小明（虛構）"
PROFILE = "王小明（虛構個人檔案）"
PAGE = "好宅日常（虛構粉專）"
GROUP = "社區生活交流團（虛構社團）"
IG_ACCOUNT = "haozhai.daily（虛構）"
GROUP_TOPICS = ("請選擇", "社區活動", "生活分享", "二手交換", "提問")

# Each destination is one place to post. `as`: who a post there is posted as.
DESTINATIONS = {
    "fb-page": {"platform": "facebook", "kind": "page", "name": PAGE, "as": PAGE, "flow": "facebook"},
    "fb-profile": {"platform": "facebook", "kind": "profile", "name": PROFILE, "as": PROFILE, "flow": "facebook"},
    "fb-group": {"platform": "facebook", "kind": "group", "name": GROUP, "as": PROFILE, "flow": "group"},
    "ig": {"platform": "instagram", "kind": "account", "name": IG_ACCOUNT, "as": IG_ACCOUNT, "flow": "instagram"},
    "threads": {"platform": "threads", "kind": "account", "name": IG_ACCOUNT, "as": IG_ACCOUNT, "flow": "threads"},
}
FB_IDENTITIES = (PROFILE, PAGE)            # what the Facebook account may act as

_LOCK = threading.Lock()


class Site:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.tokens: dict[str, str] = {}          # token -> destination key (one per page load)
        self.failed_once: set[str] = set()
        if not self.posts_path.exists():
            self._save([])

    @property
    def posts_path(self) -> Path:
        return self.folder / "posts.json"

    def posts(self) -> list[dict]:
        try:
            return json.loads(self.posts_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []

    def _save(self, posts: list[dict]) -> None:
        tmp = self.posts_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(posts, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.posts_path)

    def conditions(self, dest: str) -> set:
        return set(self.condition(dest).split("+"))

    def condition(self, dest: str) -> str:
        try:
            control = json.loads((self.folder / "control.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return "ok"
        return str(control.get(dest) or control.get("*") or "ok")

    def state(self) -> dict:
        try:
            return {"fb_identity": PROFILE, "rules_agreed": False,
                    **json.loads((self.folder / "state.json").read_text(encoding="utf-8"))}
        except (OSError, ValueError):
            return {"fb_identity": PROFILE, "rules_agreed": False}

    def set_state(self, **changes) -> None:
        with _LOCK:
            s = {**self.state(), **changes}
            (self.folder / "state.json").write_text(json.dumps(s, ensure_ascii=False), encoding="utf-8")

    def acting_as(self, dest: str) -> str:
        d = DESTINATIONS[dest]
        if d["platform"] == "facebook":
            if "no_page_identity" in self.conditions(dest):
                return PROFILE                  # this account cannot act as the page at all
            return self.state()["fb_identity"]
        if "other_account" in self.conditions(dest):
            return "someone.else（虛構）"         # signed in as another account
        return d["as"]

    def media_dir(self) -> Path:
        d = self.folder / "media"
        d.mkdir(exist_ok=True)
        return d


_STYLE = ("<style>body{font-family:'Microsoft JhengHei',sans-serif;max-width:760px;margin:20px auto;"
          "background:#f0f2f5;color:#1c1e21}header{font-weight:bold;color:#555;margin-bottom:8px}"
          ".bar{display:flex;gap:12px;align-items:center;background:#fff;padding:8px 12px;border-radius:8px}"
          "section,article{background:#fff;border-radius:8px;padding:14px;margin:12px 0;box-shadow:0 1px 2px #0002}"
          "textarea{width:96%;font-size:16px;padding:8px}button{font-size:15px;padding:6px 14px;margin:6px 6px 0 0}"
          ".primary{background:#1877f2;color:#fff;border:0;border-radius:6px}"
          "#entry{width:90%;text-align:left;border-radius:20px;border:1px solid #ccc;background:#f0f2f5;color:#555}"
          "#dialog{position:fixed;top:60px;left:50%;transform:translateX(-50%);width:560px;background:#fff;"
          "border-radius:10px;padding:18px;box-shadow:0 8px 30px #0005;z-index:5}"
          "#dialog[hidden],#menu[hidden],[hidden]{display:none!important}#shade{position:fixed;inset:0;background:#fff8}"
          "#menu{background:#fff;border:1px solid #ccc;border-radius:8px;padding:6px;position:absolute;z-index:6}"
          "#preview{max-width:240px;display:block;margin:8px 0}article img{max-width:280px}"
          "#toast{color:#0a7a30;font-weight:bold}#error{color:#c00}.warn{background:#fff3cd;border:1px solid #c90;padding:12px}"
          ".pending{border:2px dashed #c90}</style>")


def _head(title: str) -> str:
    return (f"<!doctype html><html lang='zh-Hant'><head><meta charset='utf-8'><title>{html.escape(title)} - 小言測試社群</title>"
            f"{_STYLE}</head><body><header>小言測試社群（本機模擬網站，不會連到網路）</header>")


def _feed(site: Site, dest: str, flow: str) -> str:
    e = html.escape
    out = []
    for p in reversed(site.posts()):
        if p["dest"] != dest or p.get("pending"):
            continue
        share = "分享貼文" if flow == "instagram" else "分享"
        out.append(f"<article aria-label='貼文 {e(p['id'])}'><div>{e(p['identity'])}</div><p>{e(p['text'])}</p>"
                   + (f"<img src='/media/{e(p['id'])}' alt='貼文圖片 {e(p['image_name'])}'>" if p.get("image_name") else "")
                   + f"<div><button type='button'>讚</button><button type='button'>{share}</button></div></article>")
    pending = [p for p in reversed(site.posts()) if p["dest"] == dest and p.get("pending")]
    block = ""
    if pending:
        block = ("<section class='pending' aria-label='你的待審核貼文'><h2>你的待審核貼文（等待管理員審核）</h2>"
                 + "".join(f"<article><p>{e(p['text'])}</p></article>" for p in pending) + "</section>")
    if "conflict_text" in site.conditions(dest):
        out.append("<article aria-label='貼文 decoy'><div>陳大華（虛構）</div>"
                   "<p>分享一則教學：怎麼以「另一個粉專（虛構）」身分發佈貼文</p></article>")
    return block + f"<section id='feed' role='feed' aria-label='貼文動態'>{''.join(out)}</section>"


def _page(site: Site, dest: str) -> str:
    d = DESTINATIONS[dest]
    conds = site.conditions(dest)
    e = html.escape
    head = _head(d["name"])
    if "login" in conds:
        return (head + "<section aria-label='登入'><h1>登入小言測試社群</h1><p>請先登入才能繼續。</p>"
                "<label>電子郵件或手機號碼 <input type='text' aria-label='電子郵件或手機號碼'></label><br>"
                "<label>密碼 <input type='password' aria-label='密碼'></label><br>"
                "<button type='button'>登入</button> <a href='#'>忘記密碼？</a></section></body></html>")
    if "captcha" in conds:
        return (head + "<section aria-label='安全驗證'><h1>請確認你不是機器人</h1><p>為了保護帳號安全，請完成驗證碼。</p>"
                "<label><input type='checkbox' aria-label='我不是機器人'> 我不是機器人</label>"
                "<button type='button'>繼續</button></section></body></html>")
    token = secrets.token_hex(12)
    with _LOCK:
        site.tokens[token] = dest
    flow = d["flow"]
    acting = site.acting_as(dest)
    warn = ("<div class='warn' role='alert'>你的帳號暫時受到限制：我們偵測到異常活動，部分功能暫時無法使用。</div>"
            if "restricted" in conds else "")
    bar = f"<div class='bar'><span>已登入：{e(ACCOUNT if d['platform'] == 'facebook' else acting)}</span>"
    # 「page_view」: as a real Facebook Page looks to its manager acting as the Page (2026-12-09):
    # the composer entry, no switch, no 「目前身分」, no follow / message buttons.
    if not conds & {"no_page_identity", "no_identity_line", "page_view"}:
        bar += f"<span id='current'>目前身分：{e(acting)}</span>"
    if d["platform"] in ("instagram", "threads"):
        bar += f"<a href='#' id='avatar' aria-label='{e(acting)}的大頭貼照'>●</a>"
    if d["platform"] == "facebook" and "page_view" not in conds:
        options = list(FB_IDENTITIES) if "no_page_identity" not in conds else [PROFILE]
        bar += ("<button id='switch' type='button' aria-haspopup='menu'>切換身分</button>"
                "<div id='menu' role='menu' aria-label='選擇要使用的身分' hidden>"
                + "".join(f"<button type='button' role='menuitem' data-as='{e(o)}'>{e(o)}</button>" for o in options)
                + "</div>")
    bar += "</div>"
    if "busy" in conds:
        # A busy page: many controls before the composer, as on a real feed (shortcuts,
        # stories, suggestions) - more than a capped read keeps.
        bar += ("<nav aria-label='捷徑'>" + "".join(f"<button type='button'>捷徑 {i}</button>" for i in range(1, 46))
                + "".join(f"<a href='#'>推薦 {i}</a>" for i in range(1, 31)) + "</nav>")
    rules = ""
    if flow == "group" and "rules" in conds and not site.state().get("rules_agreed"):
        rules = ("<div id='rules' role='dialog' aria-label='社團規則' style='position:fixed;top:80px;left:50%;"
                 "transform:translateX(-50%);background:#fff;padding:20px;border-radius:10px;box-shadow:0 8px 30px #0005;z-index:9'>"
                 "<h2>社團規則</h2><p>1. 友善發言 2. 不得廣告 3. 發文需選主題。發文前請先閱讀並同意社團規則。</p>"
                 "<label><input type='checkbox' id='agreebox' aria-label='我已閱讀並同意社團規則'> 我已閱讀並同意社團規則</label><br>"
                 "<button id='agree' type='button'>同意並繼續</button></div>")
    entry_word = {"facebook": "在想些什麼？", "group": "撰寫貼文…", "threads": "有什麼新鮮事？",
                  "instagram": "建立新貼文"}[flow]
    entry = (f"<section aria-label='建立貼文'><button id='entry' type='button'>{e(entry_word)}</button></section>"
             if flow != "instagram" else
             f"<section aria-label='功能列'><button id='entry' type='button' class='primary'>{e(entry_word)}</button></section>")
    who = "分享" if flow == "instagram" else "發佈"
    post_word = "張貼" if "renamed" in conds else who
    topic = ("<label>貼文主題 <select id='topic' aria-label='貼文主題'>"
             + "".join(f"<option value='{'' if t == '請選擇' else e(t)}'>{e(t)}</option>" for t in GROUP_TOPICS)
             + "</select></label>") if flow == "group" else ""
    media_word = {"facebook": "相片／影片", "group": "相片／影片", "threads": "附加媒體", "instagram": "從電腦選擇"}[flow]
    box_word = {"facebook": "在想些什麼？", "group": "撰寫貼文…", "threads": "有什麼新鮮事？", "instagram": "撰寫說明文字…"}[flow]
    if flow == "instagram":
        steps = (f"<div data-step='1'><h2>建立新貼文</h2><p>將相片和影片拖曳到這裡</p>"
                 f"<button id='media' type='button' class='primary'>{e(media_word)}</button></div>"
                 "<div data-step='2' hidden><h2>裁切</h2><img id='preview' alt=''><div id='attached' role='status'></div>"
                 "<button class='next' type='button'>下一步</button></div>"
                 "<div data-step='3' hidden><h2>編輯</h2><p>濾鏡：原始</p><button class='next' type='button'>下一步</button></div>"
                 f"<div data-step='4' hidden><h2>建立新貼文</h2><textarea id='box' rows='5' aria-label='{e(box_word)}'></textarea>"
                 f"<button id='post' type='button' class='primary'>{post_word}</button></div>")
    elif flow == "facebook" and "moved" in conds:
        steps = ("<div data-step='1'><button class='next primary' type='button'>下一步</button>"
                 f"<button id='media' type='button'>{e(media_word)}</button><div id='attached' role='status'></div>"
                 f"<img id='preview' alt='' hidden><div>分享對象：公開</div><textarea id='box' rows='5' aria-label='{e(box_word)}'></textarea></div>"
                 "<div data-step='2' hidden><button id='back' type='button'>返回</button><h2>貼文設定</h2>"
                 f"<button id='post' type='button' class='primary'>{post_word}</button></div>")
    elif flow == "facebook":
        steps = (f"<div data-step='1'><div>分享對象：公開</div><textarea id='box' rows='5' aria-label='{e(box_word)}'></textarea><br>"
                 f"<button id='media' type='button'>{e(media_word)}</button><div id='attached' role='status'></div>"
                 "<img id='preview' alt='' hidden><button class='next primary' type='button'>下一步</button></div>"
                 "<div data-step='2' hidden><h2>貼文設定</h2><p>分享對象：公開</p>"
                 f"<button id='post' type='button' class='primary'>{post_word}</button><button id='back' type='button'>返回</button></div>")
    else:   # group, threads: one page with the button
        steps = (f"<div data-step='1'><textarea id='box' rows='5' aria-label='{e(box_word)}'></textarea><br>{topic}"
                 f"<button id='media' type='button'>{e(media_word)}</button><div id='attached' role='status'></div>"
                 f"<img id='preview' alt='' hidden><button id='post' type='button' class='primary'>{post_word}</button></div>")
    dialog = (f"<div id='shade' hidden></div><div id='dialog' role='dialog' aria-label='建立貼文' hidden>"
              + ("" if "no_identity_line" in conds else
                 # 「author_line」: as the real Facebook composer shows it (2026-12-09/13) - the
                 # acting name alone, no 「以…身分」 phrase.
                 f"<div id='as'>{e(acting)}</div>" if "author_line" in conds else
                 f"<div id='as'>以「{e(acting)}」身分{who}</div>") + f"{steps}"
              "<input type='file' id='file' accept='image/*' hidden><div id='error' role='alert'></div>"
              "<button id='close' type='button' aria-label='關閉'>✕</button></div>")
    extra = ""
    if "create_menu" in conds:
        extra += ("<div id='cmenu' role='menu' aria-label='建立' hidden>"
                  "<button type='button' role='menuitem' id='m_post'>貼文</button>"
                  "<button type='button' role='menuitem'>限時動態</button><button type='button' role='menuitem'>Reels</button></div>")
    if "promo_dialog" in conds:
        extra += ("<div id='promo' role='dialog' aria-label='試用新的專業模式' hidden style='position:fixed;top:120px;left:50%;"
                  "transform:translateX(-50%);background:#fff;padding:20px;border-radius:10px;box-shadow:0 8px 30px #0006;z-index:20'>"
                  "<h2>試用新的專業模式</h2><p>解鎖更多工具。</p><button type='button'>開始使用</button>"
                  "<button type='button'>稍後再說</button></div>")
    # Things that appear over the composer with NO dialog role and NO 「not now」 button
    # (M9-D follow-up): a plain notice box, an invisible layer, words drawn in a canvas -
    # and a small toast in a corner that is in nobody's way.
    if "plain_overlay" in conds:
        extra += ("<div id='plain_ov' hidden style='position:fixed;top:40px;left:50%;transform:translateX(-50%);"
                  "width:640px;height:560px;background:#fffbe6;border:2px solid #c90;z-index:30;padding:24px;"
                  "font-size:22px'>系統公告：服務更新中，部分功能暫時無法使用。</div>")
    if "invisible_layer" in conds:
        extra += ("<div id='inv_ov' hidden style='position:fixed;inset:0;background:transparent;z-index:30'></div>")
    if "canvas_overlay" in conds:
        extra += ("<canvas id='cv_ov' width='640' height='560' hidden style='position:fixed;top:40px;left:50%;"
                  "transform:translateX(-50%);z-index:30'></canvas>")
    if "corner_toast" in conds:
        extra += ("<div id='corner' hidden style='position:fixed;right:12px;bottom:12px;width:200px;background:#333;"
                  "color:#fff;padding:10px;border-radius:8px;z-index:30'>有 3 則新通知</div>")
    return (head + bar + warn + entry + "<div id='toast' role='status' aria-live='polite'></div>"
            + _feed(site, dest, flow) + dialog + rules + extra + "<script>"
            f"const TOKEN={json.dumps(token)},DEST={json.dumps(dest)},FLOW={json.dumps(flow)},COND={json.dumps(sorted(conds))};"
            "const $=id=>document.getElementById(id);let step=1;"
            "function show(n){step=n;document.querySelectorAll('[data-step]').forEach(x=>x.hidden=(+x.dataset.step!==n));}"
            "if($('switch')){$('switch').onclick=()=>{$('menu').hidden=!$('menu').hidden;};"
            "document.querySelectorAll('#menu [data-as]').forEach(b=>b.onclick=async()=>{const fd=new FormData();"
            "fd.append('token',TOKEN);fd.append('as',b.dataset.as);await fetch('/api/identity',{method:'POST',body:fd});"
            "location.reload();});}"
            "if($('agree')){$('agree').onclick=async()=>{if(!$('agreebox').checked)return;const fd=new FormData();"
            "fd.append('token',TOKEN);await fetch('/api/rules',{method:'POST',body:fd});location.reload();};}"
            "function openComposer(){$('dialog').hidden=false;$('shade').hidden=false;show(1);"
            "if(COND.includes('promo_dialog'))setTimeout(()=>{$('promo').hidden=false;},300);"
            "for(const [c,id] of [['plain_overlay','plain_ov'],['invisible_layer','inv_ov'],['corner_toast','corner'],"
            "['canvas_overlay','cv_ov']])if(COND.includes(c))setTimeout(()=>{$(id).hidden=false;"
            "if(id==='cv_ov'){const g=$(id).getContext('2d');g.fillStyle='#fff';g.fillRect(0,0,640,560);"
            "g.fillStyle='#c00';g.font='bold 40px Microsoft JhengHei';g.fillText('限時優惠 立即升級',120,200);}},300);"
            "if(COND.includes('shifting'))setTimeout(()=>{const s1=document.querySelector('[data-step=\\'1\\']');"
            "[...s1.children].reverse().forEach(c=>s1.appendChild(c));const sp=document.createElement('p');"
            "sp.textContent='（版面重新排列）';s1.prepend(sp);},1200);}"
            "$('entry').onclick=()=>{if(COND.includes('create_menu')){$('cmenu').hidden=false;return;}openComposer();};"
            "if($('m_post'))$('m_post').onclick=()=>{$('cmenu').hidden=true;openComposer();};"
            "$('close').onclick=()=>{$('dialog').hidden=true;$('shade').hidden=true;};"
            "document.addEventListener('keydown',e=>{if(e.key==='Escape'){$('dialog').hidden=true;$('shade').hidden=true;}});"
            "$('media').onclick=()=>$('file').click();"
            "$('file').onchange=()=>{const f=$('file').files[0];if(!f)return;$('attached').textContent='已附加：'+f.name;"
            "const t=$('preview');t.src=URL.createObjectURL(f);t.alt='已附加的圖片 '+f.name;t.hidden=false;"
            "if(FLOW==='instagram')show(2);};"
            "document.querySelectorAll('.next').forEach(b=>b.onclick=()=>{$('error').textContent='';"
            "if(FLOW==='facebook'&&!$('box').value.trim()){$('error').textContent='請先輸入內容';return;}show(step+1);});"
            "if($('back'))$('back').onclick=()=>show(1);"
            "$('post').onclick=async()=>{const text=$('box').value.trim();const f=$('file').files[0];$('error').textContent='';"
            "if(!text){$('error').textContent='請先輸入內容';return;}"
            "if(FLOW==='instagram'&&!f){$('error').textContent='請先加入相片';return;}"
            "if(FLOW==='group'&&!$('topic').value){$('error').textContent='請先選擇貼文主題';return;}"
            "$('post').disabled=true;$('toast').textContent='正在發佈…';const fd=new FormData();fd.append('token',TOKEN);"
            "fd.append('dest',DEST);fd.append('text',text);if($('topic'))fd.append('topic',$('topic').value);"
            "if(f)fd.append('image',f,f.name);let r;try{r=await fetch('/api/post',{method:'POST',body:fd});}catch(e){r=null;}"
            "if(!r||!r.ok){$('toast').textContent='';$('error').textContent='發佈失敗，請稍後再試';$('post').disabled=false;return;}"
            "const p=await r.json();setTimeout(()=>{$('dialog').hidden=true;$('shade').hidden=true;"
            "if(p.pending){$('toast').textContent='你的貼文已送出，正在等待管理員審核';"
            "const s=document.createElement('section');s.className='pending';s.setAttribute('aria-label','你的待審核貼文');"
            "s.innerHTML='<h2>你的待審核貼文（等待管理員審核）</h2>';const a=document.createElement('article');"
            "const q=document.createElement('p');q.textContent=text;a.appendChild(q);s.appendChild(a);$('feed').before(s);}"
            "else{const a=document.createElement('article');a.setAttribute('aria-label','貼文 '+p.id);"
            "const w=document.createElement('div');w.textContent=p.identity;a.appendChild(w);"
            "const q=document.createElement('p');q.textContent=text;a.appendChild(q);if(p.image_name){"
            "const i=document.createElement('img');i.src='/media/'+p.id;i.alt='貼文圖片 '+p.image_name;a.appendChild(i);}"
            "$('feed').prepend(a);$('toast').textContent='貼文已分享';}"
            "$('box').value='';$('file').value='';$('attached').textContent='';$('preview').hidden=true;"
            "$('post').disabled=false;show(1);},800);};"
            "</script></body></html>")


def _handler(site: Site):
    class H(http.server.BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes, ctype: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802
            path = unquote(self.path.split("?")[0])
            if path.startswith("/d/") and path[3:] in DESTINATIONS:
                dest = path[3:]
                if site.condition(dest) == "slow":
                    time.sleep(3)
                return self._send(200, _page(site, dest).encode("utf-8"), "text/html; charset=utf-8")
            if path.startswith("/media/"):
                f = site.media_dir() / path[7:]
                if f.is_file():
                    return self._send(200, f.read_bytes(), "image/jpeg")
            self._send(404, "<!doctype html><title>找不到</title>找不到這一頁".encode("utf-8"),
                       "text/html; charset=utf-8")

        def _fields(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(n)
            msg = BytesParser(policy=email_default).parsebytes(
                f"Content-Type: {self.headers.get('Content-Type')}\r\n\r\n".encode() + raw)
            fields: dict[str, object] = {}
            for part in msg.iter_parts():
                name = part.get_param("name", header="content-disposition")
                if part.get_filename():
                    fields[name] = (part.get_filename(), part.get_payload(decode=True) or b"")
                else:
                    fields[name] = (part.get_payload(decode=True) or b"").decode("utf-8")
            return fields

        def do_POST(self):  # noqa: N802
            if self.path not in ("/api/post", "/api/identity", "/api/rules"):
                return self._send(404, b"{}", "application/json")
            fields = self._fields()
            token = str(fields.get("token") or "")
            with _LOCK:
                issued = site.tokens.get(token)
            if not issued:
                return self._send(403, json.dumps({"error": "no_page_token"}).encode(), "application/json")
            if self.path == "/api/identity":
                wanted = str(fields.get("as") or "")
                if wanted not in FB_IDENTITIES or "no_page_identity" in site.conditions(issued) and wanted != PROFILE:
                    return self._send(403, json.dumps({"error": "not_yours"}).encode(), "application/json")
                site.set_state(fb_identity=wanted)
                site.set_state(switches=int(site.state().get("switches") or 0) + 1)
                return self._send(200, b"{}", "application/json")
            if self.path == "/api/rules":
                site.set_state(rules_agreed=True, rules_agreed_at=time.time())
                return self._send(200, b"{}", "application/json")
            dest = str(fields.get("dest") or "")
            with _LOCK:
                issued = site.tokens.pop(token, None)
            if issued != dest or dest not in DESTINATIONS:
                return self._send(403, json.dumps({"error": "no_page_token"}).encode(), "application/json")
            cond = site.condition(dest)
            conds = site.conditions(dest)
            if conds & {"login", "captcha"}:
                return self._send(401, json.dumps({"error": cond}).encode(), "application/json")
            if "fail" in conds or ("fail_once" in conds and dest not in site.failed_once):
                site.failed_once.add(dest)
                with _LOCK:
                    site.tokens[token] = dest                # the same page may try again
                return self._send(503, json.dumps({"error": "busy"}).encode(), "application/json")
            if "silent" in conds:
                time.sleep(25)                               # the platform never answers
                with _LOCK:
                    site.tokens[token] = dest
                return self._send(504, b"{}", "application/json")
            if DESTINATIONS[dest]["flow"] == "group" and not str(fields.get("topic") or ""):
                return self._send(400, json.dumps({"error": "topic_required"}).encode(), "application/json")
            image_name, digest = "", ""
            pid = f"p{int(time.time() * 1000)}{secrets.token_hex(2)}"
            if isinstance(fields.get("image"), tuple):
                image_name, data = fields["image"]
                digest = hashlib.sha256(data).hexdigest()
                (site.media_dir() / pid).write_bytes(data)
            pending = "approval" in cond.split("+") and DESTINATIONS[dest]["flow"] == "group"
            post = {"id": pid, "dest": dest, "identity": site.acting_as(dest), "destination_name": DESTINATIONS[dest]["name"],
                    "text": str(fields.get("text") or ""), "topic": str(fields.get("topic") or ""),
                    "image_name": image_name, "image_sha256": digest, "pending": pending, "at": time.time(),
                    "arrived": {"user_agent": self.headers.get("User-Agent", ""),
                                "origin": self.headers.get("Origin", ""),
                                "sec_fetch_site": self.headers.get("Sec-Fetch-Site", ""),
                                "sec_fetch_mode": self.headers.get("Sec-Fetch-Mode", ""),
                                "referer": self.headers.get("Referer", ""),
                                "page_token_used": True}}
            with _LOCK:
                posts = site.posts()
                posts.append(post)
                site._save(posts)
                site.tokens[token] = dest                    # the same page load may post again
            if "error_but_posted" in conds:
                # The post was taken, but the answer never reached the page (a dropped
                # connection): the page says it failed. Only a reload shows the truth.
                return self._send(502, json.dumps({"error": "bad_gateway"}).encode(), "application/json")
            self._send(200, json.dumps({"id": pid, "image_name": image_name, "pending": pending,
                                        "identity": post["identity"]}, ensure_ascii=False).encode("utf-8"),
                       "application/json")

        def log_message(self, *a):
            pass

    return H


def serve(folder: Path, port: int = 0) -> http.server.ThreadingHTTPServer:
    site = Site(folder)
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _handler(site))
    (Path(folder) / "site.json").write_text(json.dumps({"port": server.server_address[1]}), encoding="utf-8")
    return server


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", required=True)
    ap.add_argument("--port", type=int, default=0)
    args = ap.parse_args()
    server = serve(Path(args.dir), args.port)
    server.serve_forever()


if __name__ == "__main__":
    main()
