"""Accessibility snapshot (Playwright MCP design, reimplemented).

Describes operable elements by role / accessible name / tag / id / href / data-*
and stamps each with a per-snapshot stable token (`data-xiaoyan-ref`) used for
exact resolution. NO index-based nth-of-type selectors. Prioritises visible,
in-viewport, operable elements (textbox/searchbox → button → link → rest),
supports a max_elements budget, and walks same-origin child frames. Site-agnostic.
"""

from __future__ import annotations

from typing import Any

# Per-frame JS: tag each operable element with data-xiaoyan-ref and return its
# descriptor, ordered by (operable-priority, in-viewport, document order),
# truncated to `max`.
_SNAPSHOT_JS = r"""
(args) => {
  const max = (args && args.max) || 200;
  const fidx = (args && args.frameIndex) || 0;
  const sel = [
    'input','textarea','select','button','a[href]',
    '[role=searchbox]','[role=textbox]','[role=combobox]','[role=button]',
    '[role=link]','[role=checkbox]','[role=radio]','[role=menuitem]','[role=tab]',
    '[role=option]','[contenteditable=true]'
  ].join(',');
  const roleOf = (e) => {
    const r = e.getAttribute('role');
    if (r) return r;
    const t = e.tagName.toLowerCase();
    if (t === 'a') return 'link';
    if (t === 'button') return 'button';
    if (t === 'select') return 'combobox';
    if (t === 'textarea') return 'textbox';
    if (t === 'input') {
      const it = (e.getAttribute('type') || 'text').toLowerCase();
      if (it === 'search') return 'searchbox';
      if (it === 'checkbox') return 'checkbox';
      if (it === 'radio') return 'radio';
      if (it === 'submit' || it === 'button' || it === 'reset') return 'button';
      return 'textbox';
    }
    return 'generic';
  };
  const nameOf = (e) => {
    let n = e.getAttribute('aria-label') || '';
    if (!n && e.getAttribute('aria-labelledby')) {
      const ref = document.getElementById(e.getAttribute('aria-labelledby'));
      if (ref) n = (ref.innerText || '').trim();
    }
    if (!n && e.id) {
      const lab = document.querySelector('label[for="' + (window.CSS ? CSS.escape(e.id) : e.id) + '"]');
      if (lab) n = (lab.innerText || '').trim();
    }
    if (!n) n = e.getAttribute('placeholder') || '';
    if (!n) n = (e.innerText || e.textContent || '').trim();
    if (!n) n = e.getAttribute('name') || e.getAttribute('title') || e.getAttribute('alt') || '';
    return (n || '').replace(/\s+/g, ' ').slice(0, 200);
  };
  const prio = (role) => {
    if (role === 'searchbox' || role === 'textbox' || role === 'combobox') return 0;
    if (role === 'button' || role === 'checkbox' || role === 'radio') return 1;
    if (role === 'link') return 2;
    return 3;
  };
  // Conservative ad/sponsored detection (token-boundary, not substring "ad").
  const AD_TOKENS = ['ad','ads','advert','advertisement','sponsor','sponsored','promo','promoted'];
  const idIsAd = (s) => /(^|[-_])ads?([-_]|$)|sponsor|advert|promo/i.test(s || '');
  const adLike = (el) => {
    let n = el, depth = 0;
    while (n && depth < 5) {
      try {
        const cl = (n.classList ? Array.from(n.classList) : []).map(x => x.toLowerCase());
        if (cl.some(c => AD_TOKENS.indexOf(c) !== -1)) return true;
        if (idIsAd(n.id)) return true;
        if (n.getAttribute) {
          if (n.getAttribute('data-ad') !== null) return true;
          const al = (n.getAttribute('aria-label') || '').toLowerCase();
          if (al.indexOf('廣告') !== -1 || al.indexOf('贊助') !== -1 || al.indexOf('sponsored') !== -1) return true;
        }
      } catch (e) {}
      n = n.parentElement; depth++;
    }
    const h = ((el.getAttribute && el.getAttribute('href')) || '').toLowerCase();
    return /doubleclick|googleads|googlesyndication|\/ads?\b|sponsor/.test(h);
  };
  const sponsoredText = (el) => {
    const t = ((el.innerText || el.textContent || '') + ' ' +
               ((el.getAttribute && el.getAttribute('aria-label')) || '')).toLowerCase();
    return t.indexOf('sponsored') !== -1 || t.indexOf('贊助') !== -1 ||
           t.indexOf('促銷') !== -1 || /(^|\s)ad(\s|$|·)/.test(t);
  };
  const vh = window.innerHeight || 0, vw = window.innerWidth || 0;
  const nodes = Array.from(document.querySelectorAll(sel));
  const scored = [];
  let order = 0;
  for (const e of nodes) {
    const rect = e.getBoundingClientRect();
    const visible = !!(e.offsetParent !== null && rect.width > 0 && rect.height > 0);
    const inView = visible && rect.bottom > 0 && rect.right > 0 && rect.top < vh && rect.left < vw;
    const role = roleOf(e);
    // sort key: visible first, then in-viewport, then operable priority, then doc order
    const key = (visible ? 0 : 1) * 100000 + (inView ? 0 : 1) * 10000 + prio(role) * 1000 + order;
    scored.push({ e, role, visible, inView, key });
    order++;
  }
  scored.sort((a, b) => a.key - b.key);
  const picked = scored.slice(0, max);
  const out = [];
  let i = 0;
  for (const s of picked) {
    const e = s.e;
    const token = 'xy' + fidx + '_' + (i++);
    e.setAttribute('data-xiaoyan-ref', token);
    const data = {};
    for (const a of e.attributes) {
      if (a.name.indexOf('data-') === 0 && a.name !== 'data-xiaoyan-ref') data[a.name] = a.value;
    }
    const rect = e.getBoundingClientRect();
    // S2-3 credential white-wall: NEVER read the live value of a password / OTP
    // field — the secret must never enter a descriptor, a group, a log or the LLM.
    // Generic + site-agnostic (type=password / autocomplete credential tokens).
    const typeAttr = (e.getAttribute('type') || '').toLowerCase();
    const ac = (e.getAttribute('autocomplete') || '').toLowerCase();
    const sensitive = typeAttr === 'password'
      || ac === 'current-password' || ac === 'new-password' || ac === 'one-time-code';
    out.push({
      token: token,
      role: s.role,
      name: nameOf(e),
      text: (e.innerText || e.textContent || '').trim().replace(/\s+/g, ' ').slice(0, 200),
      tag: e.tagName.toLowerCase(),
      type: e.getAttribute('type') || null,
      id: e.id || '',
      href: e.getAttribute('href') || '',
      data: data,
      value: sensitive ? '' : (('value' in e ? (e.value || '') : '').slice(0, 200)),
      value_redacted: sensitive,
      visible: s.visible,
      enabled: !e.disabled,
      in_viewport: s.inView,
      bounds: { x: Math.round(rect.left), y: Math.round(rect.top),
                w: Math.round(rect.width), h: Math.round(rect.height) },
      is_ad_like: adLike(e),
      is_sponsored_like: sponsoredText(e)
    });
  }
  return { elements: out, total_operable: scored.length, returned: out.length };
}
"""


def collect_frame(frame, max_elements: int, frame_index: int) -> dict:
    try:
        return frame.evaluate(_SNAPSHOT_JS, {"max": max_elements, "frameIndex": frame_index}) or {}
    except Exception:  # noqa: BLE001 cross-origin / detached frame
        return {}


def build_snapshot(page, registry, max_elements: int = 200) -> dict[str, Any]:
    descriptors: list[dict] = []
    total_operable = 0
    budget = max(1, int(max_elements))
    frames = page.frames
    for fi, frame in enumerate(frames):
        if budget <= 0:
            break
        res = collect_frame(frame, budget, fi)
        items = res.get("elements", []) if isinstance(res, dict) else []
        total_operable += int(res.get("total_operable", 0)) if isinstance(res, dict) else 0
        furl = ""
        try:
            furl = frame.url
        except Exception:  # noqa: BLE001
            pass
        for it in items:
            it["frame_index"] = fi
            it["frame_url"] = furl
            descriptors.append(it)
        budget -= len(items)

    registered = registry.new_snapshot(descriptors, page_id=registry.page_id)
    url = title = ""
    try:
        url = page.url
        title = page.title()
    except Exception:  # noqa: BLE001
        pass
    return {
        "page_id": registry.page_id,
        "url": url,
        "title": title,
        "revision": registry.revision,
        "elements": registered,
        "element_count": len(registered),
        "total_operable": total_operable,
        "truncated": total_operable > len(registered),
        "frame_count": len(frames),
    }
