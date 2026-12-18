"use strict";

const $ = (sel, root = document) => root.querySelector(sel);

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  return await res.json().catch(() => ({ ok: false }));
}

async function loadOverview() {
  const data = await api("/api/product/overview");
  const o = data.overview || {};
  const account = o.account || {};
  const sub = o.subscription || {};
  const remote = o.remote || {};
  const updates = o.updates || {};
  $("#accountState").textContent = account.signed_in ? "已登入" : "本機模式";
  $("#accountDetail").textContent = account.email || account.display_name || "尚未連接雲端會員";
  $("#planState").textContent = (sub.plan || "free").toUpperCase();
  $("#billingDetail").textContent = sub.message || `狀態：${sub.status || "inactive"}`;
  $("#remoteState").textContent = remote.enabled ? "可配對" : "未啟用";
  $("#remoteDetail").textContent = `已配對 ${remote.active_devices?.length || 0} 台裝置`;
  $("#versionState").textContent = o.version || updates.current_version || "-";
  $("#updateDetail").textContent = (updates.available || []).length
    ? `有 ${(updates.available || []).length} 個更新待主人確認`
    : "目前沒有更新提示";
}

async function loadMarketplace() {
  const box = $("#marketplace");
  box.textContent = "讀取中...";
  const data = await api("/api/product/marketplace");
  const listings = data.listings || [];
  box.innerHTML = "";
  listings.forEach((item) => {
    const card = document.createElement("article");
    card.className = "skill";
    card.innerHTML = `
      <b>${escapeHtml(item.name || item.skill_id)}</b>
      <p>${escapeHtml(item.description || "")}</p>
      <span class="tag">${escapeHtml(item.price_twd > 0 ? `NT$ ${item.price_twd}` : "免費")}</span>
      <span class="tag">${escapeHtml(item.status || "draft")}</span>
    `;
    box.appendChild(card);
  });
}

async function loadConnectionInfo() {
  try {
    const info = await api("/api/mobile/connection-info");
    $("#lanUrl").textContent = info.lan_url || `${location.origin}/mobile`;
    if (!info.passcode_set) {
      $("#passcodeMsg").textContent = "尚未設定主人密碼，請先設定。";
    }
  } catch (_) {
    $("#lanUrl").textContent = `${location.origin}/mobile`;
  }
}

function bind() {
  $("#passcodeBtn")?.addEventListener("click", async () => {
    const passcode = ($("#passcodeInput")?.value || "").trim();
    if (passcode.length < 4) { $("#passcodeMsg").textContent = "密碼至少 4 碼。"; return; }
    const res = await api("/api/mobile/passcode/setup", {
      method: "POST", body: JSON.stringify({ passcode }),
    });
    $("#passcodeMsg").textContent = res.ok ? "主人密碼已設定。" : `設定失敗：${res.reason || "unknown"}`;
    if (res.ok && $("#passcodeInput")) $("#passcodeInput").value = "";
  });

  $("#pairBtn")?.addEventListener("click", async () => {
    const data = await api("/api/product/remote/pairing", {
      method: "POST",
      body: JSON.stringify({ device_name: "手機瀏覽器" }),
    });
    $("#pairCode").textContent = data.pairing?.pairing_code || "產生失敗";
    $("#pairHint").textContent = data.pairing
      ? "在手機上方網址開啟頁面，10 分鐘內輸入此配對碼與主人密碼。"
      : "請稍後再試。";
    loadOverview();
  });

  $("#refreshMarket")?.addEventListener("click", loadMarketplace);

  document.querySelectorAll("[data-plan]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      await api("/api/product/subscription", {
        method: "POST",
        body: JSON.stringify({ plan: btn.dataset.plan, status: btn.dataset.plan === "free" ? "inactive" : "trialing" }),
      });
      loadOverview();
    });
  });

  $("#updateForm")?.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const fd = new FormData(ev.currentTarget);
    await api("/api/product/updates/notice", {
      method: "POST",
      body: JSON.stringify({
        version: fd.get("version"),
        title: fd.get("title"),
        notes: fd.get("notes"),
      }),
    });
    ev.currentTarget.reset();
    loadOverview();
  });
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#039;");
}

bind();
loadOverview();
loadMarketplace();
loadConnectionInfo();
