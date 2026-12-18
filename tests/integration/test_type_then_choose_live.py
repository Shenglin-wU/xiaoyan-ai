"""Type-then-choose fields in the owner's Chrome, on a local page that behaves like the
page form that stopped 「幫我建立粉專」 (2026-11-10).

「類別」 keeps only a chosen value: it looks its choices up from real typing (a value set
behind its back is thrown away when the field is left), the choices are a list box of
options, and a chosen one becomes a chip beside the field. 「城市」 is the harder kind: its
options have no box of their own and are taken on the mouse going DOWN, which a press made
through accessibility never sends. 「建立」 works only when both are chosen.

Live: drives the owner's Chrome, so it runs only with XIAOYAN_LIVE_WEB=1."""

from __future__ import annotations

import os
import time

import pytest

from tests.integration.own_chrome import own_window, serve

PAGE = """<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8"><title>建立專頁測試</title>
<style>
 body{font-family:sans-serif;font-size:20px;margin:24px}
 input{font-size:20px;margin:6px 0;width:380px;padding:6px}
 ul.box{list-style:none;margin:0;padding:0;border:1px solid #888;width:392px;background:#fff}
 ul.box li{padding:8px;cursor:pointer} ul.box li:hover{background:#def}
 li.thin{display:contents} li.thin span{display:block;padding:8px}
 #chips{list-style:none;padding:0;margin:4px 0} #chips li{display:inline-block;background:#dde;padding:4px 8px}
 button{font-size:20px;margin-top:14px}
</style></head><body>
<h1>建立專頁測試</h1>
<div><input aria-label="專頁名稱（必填）"></div>
<ul id="chips" aria-label="已選擇的值"></ul>
<div><input id="cat" role="combobox" aria-label="類別（必填）" aria-autocomplete="list"
            aria-haspopup="listbox" aria-expanded="false" aria-controls="catlist" placeholder="類別（必填）"></div>
<ul id="catlist" class="box" role="listbox" hidden></ul>
<div><input id="city" role="combobox" aria-label="城市 / 鄉鎮" aria-autocomplete="list"
            aria-haspopup="listbox" aria-expanded="false" aria-controls="citylist" placeholder="城市 / 鄉鎮"></div>
<ul id="citylist" class="box" role="listbox" hidden></ul>
<button type="button" id="make" disabled>建立</button>
<p id="done" role="status"></p>
<script>
const CATS = ["房地產經紀人", "房地產公司", "房地產開發商", "運動和休閒", "餐廳"];
const CITIES = ["桃園市楊梅區", "桃園市中壢區", "台北市大安區"];
const chosen = {cat: "", city: ""};
function wire(id, listId, all, thin, pick) {
  const box = document.getElementById(id), list = document.getElementById(listId);
  let byHand = false;
  for (const ev of ["keydown", "paste"]) box.addEventListener(ev, () => { byHand = true; });
  box.addEventListener("input", () => {
    if (!byHand) return;                      // a value set behind the page's back: ignored
    const q = box.value.trim();
    const hits = q ? all.filter(x => x.includes(q)) : [];
    list.innerHTML = "";
    for (const name of hits) {
      const li = document.createElement("li");
      li.setAttribute("role", "option");
      if (thin) { li.className = "thin"; li.innerHTML = "<span></span>"; li.firstChild.textContent = name; }
      else li.textContent = name;
      li.setAttribute("aria-label", name);
      li.addEventListener(thin ? "mousedown" : "click", () => { pick(name); list.hidden = true;
                                                                box.setAttribute("aria-expanded", "false"); });
      list.appendChild(li);
    }
    list.hidden = !hits.length;
    box.setAttribute("aria-expanded", hits.length ? "true" : "false");
  });
  box.addEventListener("blur", () => setTimeout(() => {
    list.hidden = true; box.setAttribute("aria-expanded", "false");
    if (id === "cat") box.value = "";          // only a chosen value is kept
    else if (box.value !== chosen.city) box.value = chosen.city;
    byHand = false;
  }, 250));
}
function ready() { document.getElementById("make").disabled = !(chosen.cat && chosen.city); }
wire("cat", "catlist", CATS, false, name => {
  chosen.cat = name;
  document.getElementById("chips").innerHTML =
    "<li><span>" + name + "</span> <button type='button' aria-label='移除" + name + "'>x</button></li>";
  document.getElementById("cat").value = ""; ready();
});
wire("city", "citylist", CITIES, true, name => {
  chosen.city = name; document.getElementById("city").value = name; ready();
});
document.getElementById("make").onclick = () => {
  document.getElementById("done").textContent = "已建立：" + chosen.cat + "／" + chosen.city;
};
</script></body></html>"""


def _field(dispatch, name):
    snap = dispatch("browser_snapshot", {})
    assert snap.success, snap.summary
    groups = snap.data.get("groups") or {}
    item = next((e for e in groups.get("forms") or [] if e.get("name") == name), None)
    assert item, (name, groups.get("forms"))
    return item, snap.data.get("revision"), groups


@pytest.mark.skipif(os.environ.get("XIAOYAN_LIVE_WEB") != "1", reason="drives the owner's Chrome")
def test_a_category_and_a_city_are_typed_and_chosen(monkeypatch):
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    from app.browser import windows_uia_bridge as bridge
    from app.tools.registry import dispatch, ensure_loaded

    ensure_loaded()
    with own_window() as window, serve({"/page": PAGE}) as base:
        assert dispatch("browser_open_new_tab", {"url": base + "/page"}).success
        time.sleep(2.0)
        category, rev, _g = _field(dispatch, "類別（必填）")
        assert category.get("choose_with") == "browser_select_option", category

        # Typing brings the choices back with the result - no second look needed.
        typed = dispatch("browser_type", {"target_ref": category["ref"], "text": "房地產", "revision": rev})
        assert typed.success, (typed.summary, typed.error_message)
        assert set(typed.data.get("suggestions") or []) == {"房地產經紀人", "房地產公司", "房地產開發商"}, typed.data

        # Words that fit several choices choose none of them; the choices come back.
        vague = dispatch("browser_select_option", {"target_ref": category["ref"], "label": "房地產", "revision": rev})
        assert not vague.success and vague.error_type == "ambiguous_option", (vague.summary, vague.error_type)

        picked = dispatch("browser_select_option",
                          {"target_ref": category["ref"], "label": "房地產經紀人", "revision": rev})
        assert picked.success and picked.verified, (picked.summary, picked.error_message, picked.verification_evidence)

        # The harder field in ONE call: nothing typed yet, options with no box, taken on mouse-down.
        city, rev, _g = _field(dispatch, "城市 / 鄉鎮")
        chosen = dispatch("browser_select_option", {"target_ref": city["ref"], "label": "桃園市楊梅區", "revision": rev})
        assert chosen.success and chosen.verified, (chosen.summary, chosen.error_message, chosen.verification_evidence)

        # A choice the page does not have: nothing chosen, what it offers is said.
        city, rev, _g = _field(dispatch, "城市 / 鄉鎮")
        missing = dispatch("browser_select_option", {"target_ref": city["ref"], "label": "桃園", "revision": rev})
        assert not missing.success and "桃園市楊梅區" in (missing.error_message or ""), missing.error_message

        _item, rev, groups = _field(dispatch, "專頁名稱（必填）")
        make = next(e for e in groups.get("primary_actions") or [] if e.get("name") == "建立")
        pressed = dispatch("browser_click", {"target_ref": make["ref"], "revision": rev})
        assert pressed.success, (pressed.summary, pressed.error_message)
        time.sleep(0.8)
        text = bridge.read_page_text(window).get("text") or ""
        assert "已建立：房地產經紀人／桃園市楊梅區" in text, text[-200:]
