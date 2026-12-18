"""Post-publish outcome verification (開發指令 §6).

After a commit action (publish/submit), look for real evidence the result was
created in the outside world. Honest by construction: pressing a button is NOT
success. Requires at least ONE strong signal OR TWO weak signals.

Strong: a new content id / a new post URL / an explicit success status.
Weak:   a success toast / the editor cleared / the publish button changed /
        the same content appearing in the feed.

Pure: takes a `signals` dict (gathered by the worker via JS/DOM) and classifies
it. Site-agnostic — the worker collects signals generically.
"""

from __future__ import annotations

from typing import Any

STRONG = ("content_id", "post_url", "success_status")
WEAK = ("success_toast", "editor_cleared", "button_changed", "feed_has_content")


def classify_publish_evidence(signals: dict[str, Any]) -> dict[str, Any]:
    """Return {verified, outcome, strength, evidence, post_url, content_id}."""
    s = signals or {}
    evidence: list[str] = []
    post_url = s.get("post_url") or s.get("new_post_url") or ""
    content_id = s.get("content_id") or ""

    strong_hits = []
    if content_id:
        strong_hits.append("content_id")
    if post_url:
        strong_hits.append("post_url")
    if s.get("success_status") or s.get("api_success"):
        strong_hits.append("success_status")

    weak_hits = []
    if s.get("success_toast"):
        weak_hits.append("success_toast")
    if s.get("editor_cleared"):
        weak_hits.append("editor_cleared")
    if s.get("button_changed") or s.get("button_disappeared"):
        weak_hits.append("button_changed")
    if s.get("feed_has_content"):
        weak_hits.append("feed_has_content")

    evidence = strong_hits + weak_hits
    verified = len(strong_hits) >= 1 or len(weak_hits) >= 2
    strength = "strong" if strong_hits else ("weak" if len(weak_hits) >= 2 else "insufficient")
    outcome = "published" if verified else "unverified"
    return {"verified": verified, "outcome": outcome, "strength": strength,
            "evidence": evidence, "post_url": post_url, "content_id": content_id}


# JS the worker evaluates after a commit to gather generic publish signals.
SIGNALS_JS = r"""
() => {
  const txt = (document.body ? document.body.innerText : '') || '';
  // Success must be a REAL notification, not any 'success' word anywhere on the page.
  // Scope to toast / alert / status / dialog / aria-live regions, and use SPECIFIC phrases
  // (drop over-generic 'success' / 'posted' / 'your post' that appear on ordinary pages).
  const successWords = ['發布成功','貼文已發布','已發佈','已發布','發佈成功','張貼成功',
    'post successful','successfully posted','successfully published'];
  const notifSel = '[role="alert"],[role="status"],[aria-live],[class*="toast"],[class*="snackbar"],[class*="notif"],[role="dialog"]';
  let notifText = '';
  document.querySelectorAll(notifSel).forEach(n => { notifText += ' ' + (n.innerText || ''); });
  const nlc = notifText.toLowerCase();
  const success_toast = successWords.some(w => notifText.includes(w) || nlc.includes(w.toLowerCase()));
  // editor emptiness: only counts for a REAL composer (a reasonably large editor). An always-empty
  // tiny input (search box) must not read as "posted and cleared".
  let editor_cleared = false;
  const eds = document.querySelectorAll('textarea,[contenteditable="true"],[role="textbox"]');
  for (const e of eds) {
    const box = e.getBoundingClientRect ? e.getBoundingClientRect() : {width:0,height:0};
    const bigEnough = (box.width * box.height) >= 12000;   // a composer, not a search field
    const v = (e.value !== undefined ? e.value : e.innerText) || '';
    if (bigEnough && v.trim() === '') { editor_cleared = true; break; }
  }
  // generic strong signals some platforms expose
  const pu = document.querySelector('[data-post-url]');
  const ci = document.querySelector('[data-content-id]');
  const ok = document.querySelector('[data-publish-status="success"]');
  return {
    success_toast,
    editor_cleared,
    success_status: !!ok,
    post_url: pu ? (pu.getAttribute('data-post-url') || '') : '',
    content_id: ci ? (ci.getAttribute('data-content-id') || '') : '',
    url: location.href,
    body_len: txt.length
  };
}
"""

# Concatenated trimmed text of all editors (baseline for editor_cleared).
EDITOR_TEXT_JS = r"""
() => {
  let out = '';
  const eds = document.querySelectorAll('textarea,[contenteditable="true"],[role="textbox"],input[type="text"]');
  for (const e of eds) { const v = (e.value !== undefined ? e.value : e.innerText) || ''; out += v.trim(); }
  return out;
}
"""

# JS to classify visible dialog-like blockers on the page (開發指令 §7-8).
DIALOGS_JS = r"""
() => {
  const vis = (n) => { const s=getComputedStyle(n); const r=n.getBoundingClientRect();
    return s.visibility!=='hidden' && s.display!=='none' && parseFloat(s.opacity||'1')>0.05
      && r.width>0 && r.height>0; };
  const desc = (n) => { const s=getComputedStyle(n); const r=n.getBoundingClientRect(); return {
    tag:n.tagName?n.tagName.toLowerCase():'', id:n.id||'',
    role:(n.getAttribute&&n.getAttribute('role'))||'',
    text:((n.innerText||'').trim()).slice(0,120),
    z_index:s.zIndex, position:s.position,
    width:Math.round(r.width), height:Math.round(r.height) }; };
  const modals=[], overlays=[], confirmation_dialogs=[], cookie_banners=[];
  const W=window.innerWidth, H=window.innerHeight;
  const all=document.querySelectorAll('*');
  for (const n of all) {
    if (!vis(n)) continue;
    const s=getComputedStyle(n); const r=n.getBoundingClientRect();
    const role=(n.getAttribute&&n.getAttribute('role'))||'';
    const cls=((n.className&&n.className.toString())||'').toLowerCase();
    const txt=(n.innerText||'').trim();
    const fixed = s.position==='fixed'||s.position==='sticky';
    const big = r.width>=W*0.9 && r.height>=H*0.9;
    if (role==='dialog'||role==='alertdialog'||/modal|dialog|popup/.test(cls)) {
      const d=desc(n);
      if (/確定|確認|are you sure|發布嗎|刪除嗎|discard|公開發布/.test(txt)) {
        // What the second screen ASKS matters as much as that it appeared. A dialog
        // that merely says 確定要發布嗎 can be completed under the authorization already
        // given; one carrying a visibility selector is a new decision the user has
        // not made. Report the controls so the policy can tell them apart instead of
        // assuming there are none.
        const opts = n.querySelectorAll('input[type=radio],input[type=checkbox],select,[role="radio"],[role="switch"],[role="combobox"],[role="menuitemradio"]');
        d.option_controls = opts.length;
        d.new_significant_options = Array.from(opts).slice(0,5).map(function(o){
          return (((o.getAttribute && (o.getAttribute('aria-label') || o.getAttribute('name'))) || o.tagName || '') + '').slice(0,40); });
        // The word 公開 alone is the action describing itself - 確定要公開發布嗎 is a plain
        // confirm, and treating it as a visibility chooser would block every publish the
        // user already authorized as public. A CHOICE needs something to choose with:
        // a control, or two alternatives named side by side.
        const vis = txt.match(/公開|私密|朋友|僅限|限定|所有人|誰可以看|public|friends|only me|private/g) || [];
        const distinct = new Set(vis.map(function(v){ return (v + '').toLowerCase(); }));
        d.visibility_choice_required = (opts.length > 0 && distinct.size >= 1) || distinct.size >= 2;
        d.options_inspected = true;
        confirmation_dialogs.push(d);
      }
      else modals.push(d);
    } else if (fixed && big && parseInt(s.zIndex||'0',10) >= 1) {
      overlays.push(desc(n));
    } else if (/cookie|同意|接受|consent/.test(txt) && fixed) {
      cookie_banners.push(desc(n));
    }
    if (modals.length+overlays.length+confirmation_dialogs.length+cookie_banners.length>=20) break;
  }
  return {browser_permission_prompts:[], page_dialogs:[], modals, overlays,
          confirmation_dialogs, cookie_banners};
}
"""
