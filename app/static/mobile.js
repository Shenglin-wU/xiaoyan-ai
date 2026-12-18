"use strict";
/* Mobile remote-control controller: login -> member -> operate.
   All operate/stop calls go through the token-gated /api/mobile/* gateway, which
   runs the one normal agent path on the PC. No agent logic lives here. */

const TOKEN_KEY = "xiaoyan_mobile_token";
const CONV_ID = "mobile";
const $ = (id) => document.getElementById(id);

let token = localStorage.getItem(TOKEN_KEY) || "";
let busy = false;

function show(view) {
  ["view-login", "view-member", "view-operate"].forEach((v) =>
    $(v).classList.toggle("hidden", v !== view));
}
function authHeaders() {
  return { "Content-Type": "application/json", Authorization: "Bearer " + token };
}

// ── boot ──
async function boot() {
  try {
    const st = await (await fetch("/api/mobile/status")).json();
    const pc = st.computer_name || "這台電腦";
    $("loginPcName").textContent = pc;
    if (!st.passcode_set) {
      const h = $("loginHint");
      h.classList.remove("hidden");
      h.textContent = "尚未設定主人密碼，請先在電腦上設定（設定後即可在手機登入）。";
    }
  } catch (_) { /* server may be down; login will report it */ }

  if (token) {
    const m = await fetchMember();
    if (m) { renderMember(m); show("view-member"); return; }
    token = ""; localStorage.removeItem(TOKEN_KEY);
  }
  show("view-login");
}

async function fetchMember() {
  try {
    const res = await fetch("/api/mobile/member", { headers: authHeaders() });
    if (!res.ok) return null;
    return (await res.json()).member;
  } catch (_) { return null; }
}

// ── login ──
async function doLogin() {
  const passcode = $("passInput").value.trim();
  const pairing_code = $("pairInput").value.trim();
  $("loginErr").textContent = "";
  if (!passcode) { $("loginErr").textContent = "請輸入主人密碼。"; return; }
  try {
    const res = await fetch("/api/mobile/login", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ passcode, pairing_code }),
    });
    const data = await res.json();
    if (!data.ok) { $("loginErr").textContent = loginError(data.reason); return; }
    token = data.token; localStorage.setItem(TOKEN_KEY, token);
    renderMember(data.member); show("view-member");
  } catch (_) {
    $("loginErr").textContent = "連線失敗，請確認小言服務正在電腦上執行、且手機與電腦在同一個 WiFi。";
  }
}

function loginError(reason) {
  return {
    passcode_not_set: "電腦上尚未設定主人密碼。",
    wrong_passcode: "主人密碼不正確。",
    invalid_pairing_code: "配對碼需為 6 位數字。",
    pairing_not_found: "找不到這個配對碼，請在電腦上重新產生。",
    pairing_expired: "配對碼已過期，請在電腦上重新產生。",
    pairing_required: "這支手機需要重新配對：請在電腦上產生新的配對碼，一起輸入。",
    too_many_attempts: "嘗試太多次了，請稍後再試。",
  }[reason] || ("登入失敗：" + (reason || "unknown"));
}

// ── member ──
function renderMember(m) {
  if (!m) return;
  $("memberPc").textContent = m.computer_name || "這台電腦";
  $("operatePc").textContent = m.computer_name || "這台電腦";
  $("memberWho").textContent = (m.account && m.account.display_name) || "本機主人";
  $("memberCap").textContent = m.capability_summary || "";
}

// ── operate (chat) ──
function addMsg(role, text) {
  const wrap = document.createElement("div");
  wrap.className = "msg " + role;
  const b = document.createElement("div");
  b.className = "bubble";
  b.textContent = text;
  wrap.appendChild(b);
  $("chatLog").appendChild(wrap);
  $("chatLog").scrollTop = $("chatLog").scrollHeight;
  return b;
}

function addArtifacts(bubble, artifacts) {
  if (!artifacts || !artifacts.length) return;
  const box = document.createElement("div");
  box.className = "artifacts";
  artifacts.forEach((a) => {
    const url = a.preview_url || a.download_url;
    if (!url) return;
    const link = document.createElement("a");
    link.href = url; link.target = "_blank";
    link.textContent = "📎 " + (a.title || a.type || "成果");
    box.appendChild(link);
  });
  if (box.children.length) bubble.parentElement.appendChild(box);
}

async function sendMessage() {
  if (busy) return;
  const input = $("msgInput");
  const message = input.value.trim();
  if (!message) return;
  input.value = "";
  addMsg("user", message);
  busy = true;
  $("stopBtn").classList.remove("hidden");
  const thinking = addMsg("bot", "");
  thinking.innerHTML = '<span class="spin"></span> 小言在電腦上處理中…';
  try {
    const res = await fetch("/api/mobile/chat", {
      method: "POST", headers: authHeaders(),
      body: JSON.stringify({ message, conversation_id: CONV_ID }),
    });
    if (res.status === 401) { return forceLogout(); }
    const data = await res.json();
    const r = data.result || {};
    thinking.textContent = r.display_text || r.friendly_message || (data.ok ? "完成。" : "目前無法處理。");
    addArtifacts(thinking, r.artifacts);
  } catch (_) {
    thinking.textContent = "連線中斷，請確認電腦上的小言仍在執行。";
  } finally {
    busy = false;
    $("stopBtn").classList.add("hidden");
  }
}

async function stopTask() {
  try {
    await fetch("/api/mobile/interrupt", {
      method: "POST", headers: authHeaders(),
      body: JSON.stringify({ transcript: "停", conversation_id: CONV_ID }),
    });
    addMsg("sys", "已送出停止。");
  } catch (_) { /* ignore */ }
}

function forceLogout() {
  token = ""; localStorage.removeItem(TOKEN_KEY);
  show("view-login");
}

// ── wire ──
$("loginBtn").addEventListener("click", doLogin);
$("passInput").addEventListener("keydown", (e) => { if (e.key === "Enter") doLogin(); });
$("goOperate").addEventListener("click", () => show("view-operate"));
$("backMember").addEventListener("click", () => show("view-member"));
$("logoutBtn").addEventListener("click", forceLogout);
$("sendBtn").addEventListener("click", sendMessage);
$("msgInput").addEventListener("keydown", (e) => { if (e.key === "Enter") sendMessage(); });
$("stopBtn").addEventListener("click", stopTask);

boot();
