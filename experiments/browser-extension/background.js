/* 小言 AI Companion — background service worker.
 *
 * Connects to the local 小言 server over localhost WebSocket and answers requests
 * for the AUTHORIZED tab's operable elements + media state, or performs click/type.
 * It NEVER reads passwords or exports cookies, and only touches the requested tab.
 */

const SERVER = "http://127.0.0.1:8800";
let ws = null;
let token = "";
let retry = 0;

async function getToken() {
  const r = await fetch(SERVER + "/api/ext/token");
  const j = await r.json();
  return j.token;
}

async function connect() {
  try {
    token = await getToken();
    ws = new WebSocket(SERVER.replace("http", "ws") + "/api/ext/ws?token=" + encodeURIComponent(token));
    ws.onopen = () => { retry = 0; chrome.action.setBadgeText({ text: "ON" }); };
    ws.onclose = () => { chrome.action.setBadgeText({ text: "" }); scheduleReconnect(); };
    ws.onerror = () => { try { ws.close(); } catch (_) {} };
    ws.onmessage = (e) => handleMessage(JSON.parse(e.data));
  } catch (_) {
    scheduleReconnect();
  }
}

function scheduleReconnect() {
  retry = Math.min(retry + 1, 6);
  setTimeout(connect, 1000 * retry);
}

function reply(id, result, error) {
  if (ws && ws.readyState === 1) ws.send(JSON.stringify({ type: "response", id, result, error: error || null }));
}

async function handleMessage(msg) {
  if (!msg || msg.type !== "request") return;
  try {
    const result = await dispatch(msg.action, msg.params || {});
    reply(msg.id, result, null);
  } catch (err) {
    reply(msg.id, null, String(err && err.message || err));
  }
}

async function activeTab(tabId) {
  if (tabId) { try { return await chrome.tabs.get(Number(tabId)); } catch (_) {} }
  const [t] = await chrome.tabs.query({ active: true, lastFocusedWindow: true });
  return t;
}

async function runInTab(tabId, func, args) {
  const tab = await activeTab(tabId);
  if (!tab) throw new Error("no_tab");
  const [res] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func, args: args || [] });
  return { tab, value: res && res.result };
}

async function dispatch(action, params) {
  if (action === "list_tabs") {
    const tabs = await chrome.tabs.query({});
    return { tabs: tabs.map((t) => ({
      tab_id: String(t.id), url: t.url || "", title: t.title || "",
      active: !!t.active, audible: !!t.audible })) };
  }
  if (action === "snapshot") {
    const { tab, value } = await runInTab(params.tab_id, pageSnapshot, []);
    return Object.assign({ tab_id: String(tab.id), url: tab.url, title: tab.title }, value);
  }
  if (action === "media") {
    const { value } = await runInTab(params.tab_id, pageMedia, []);
    return { media: value };
  }
  if (action === "click") {
    const { value } = await runInTab(params.tab_id, pageClick, [params.ref]);
    return value;
  }
  if (action === "type") {
    const { value } = await runInTab(params.tab_id, pageType, [params.ref, params.text || ""]);
    return value;
  }
  if (action === "key") {
    const { value } = await runInTab(params.tab_id, pageKey, [params.ref, params.key]);
    return value;
  }
  if (action === "scroll") {
    const { value } = await runInTab(params.tab_id, pageScroll, [params.direction, params.amount || 1]);
    return value;
  }
  throw new Error("unsupported_action:" + action);
}

/* ---- injected page functions (run in the tab, NOT here) ---- */
/* They read only operable elements + media; they never read password VALUES,
 * cookies, or the password manager. */
function pageSnapshot() {
  const operable = "button,a[href],input,textarea,select,[role=button],[role=link],[role=textbox],[role=tab],video";
  const out = [];
  const seen = document.querySelectorAll(operable);
  let i = 0;
  for (const el of seen) {
    if (i >= 200) break;
    const r = el.getBoundingClientRect();
    const visible = r.width > 1 && r.height > 1 && r.bottom > 0 && r.top < innerHeight &&
      getComputedStyle(el).visibility !== "hidden" && getComputedStyle(el).display !== "none";
    if (!visible) continue;
    const tag = el.tagName.toLowerCase();
    const isPwd = tag === "input" && (el.type === "password");
    let role = el.getAttribute("role") || tag;
    if (tag === "a") role = "link";
    if (tag === "input" && el.type !== "password") role = "textbox";
    if (tag === "video") role = "video";
    out.push({
      ref: "ext:" + i, role,
      name: (el.getAttribute("aria-label") || el.title || el.alt || (el.innerText || "").trim().slice(0, 80) || el.value && !isPwd && el.value.slice(0, 40) || ""),
      text: isPwd ? "" : (el.innerText || "").trim().slice(0, 120),
      bounds: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)],
      visible: true, enabled: !el.disabled
    });
    i++;
  }
  const v = document.querySelector("video");
  const media = v ? { playing: !v.paused && !v.ended && v.currentTime > 0, paused: v.paused,
    current_time: v.currentTime || 0, duration: v.duration || 0 } : {};
  let page_type = "page";
  if (location.host.includes("youtube") && location.pathname.includes("results")) page_type = "youtube_search_results";
  else if (location.host.includes("youtube") && location.pathname.includes("watch")) page_type = "youtube_watch";
  return { page_type, visible_elements: out, media };
}

function pageMedia() {
  const v = document.querySelector("video");
  if (!v) return {};
  return { playing: !v.paused && !v.ended && v.currentTime > 0, paused: v.paused,
    current_time: v.currentTime || 0, duration: v.duration || 0 };
}

function _nth(refIndex) {
  const operable = "button,a[href],input,textarea,select,[role=button],[role=link],[role=textbox],[role=tab],video";
  const els = [];
  for (const el of document.querySelectorAll(operable)) {
    const r = el.getBoundingClientRect();
    if (r.width > 1 && r.height > 1 && r.bottom > 0 && r.top < innerHeight) els.push(el);
    if (els.length > 200) break;
  }
  return els[refIndex] || null;
}

function pageClick(ref) {
  const idx = parseInt(String(ref).split(":").pop(), 10);
  const el = _nth(idx);
  if (!el) return { ok: false, reason: "ref_not_found" };
  el.scrollIntoView({ block: "center" });
  el.click();
  return { ok: true };
}

function pageType(ref, text) {
  const idx = parseInt(String(ref).split(":").pop(), 10);
  const el = _nth(idx);
  if (!el) return { ok: false, reason: "ref_not_found" };
  el.focus();
  el.value = text;
  el.dispatchEvent(new Event("input", { bubbles: true }));
  el.dispatchEvent(new Event("change", { bubbles: true }));
  return { ok: true };
}

function pageKey(ref, key) {
  const idx = parseInt(String(ref).split(":").pop(), 10);
  const el = _nth(idx) || document.activeElement;
  if (!el) return { ok: false };
  el.dispatchEvent(new KeyboardEvent("keydown", { key, bubbles: true }));
  el.dispatchEvent(new KeyboardEvent("keyup", { key, bubbles: true }));
  return { ok: true };
}

function pageScroll(direction, amount) {
  window.scrollBy(0, (direction === "up" ? -1 : 1) * innerHeight * 0.8 * (amount || 1));
  return { ok: true };
}

connect();
