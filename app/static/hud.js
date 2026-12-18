/* 小言 浮動 HUD (v1) — 一張暗色玻璃浮卡，問小言→顯示答案。重用 RenderUtil 的渲染原語
   (escapeHtml/linkify/sourceItemsHtml)，走既有 /api/chat 唯一路徑，不開第二套 loop。
   v2 接自適應(短答只語音)、v3 接背景常駐/喚醒召喚。 */
(function () {
  "use strict";
  var R = window.RenderUtil;
  var body = document.getElementById("hudBody");
  var input = document.getElementById("hudInput");
  var dot = document.getElementById("hudDot");
  var sendBtn = document.getElementById("hudSend");
  var closeBtn = document.getElementById("hudClose");
  var conv = "hud-" + Math.random().toString(36).slice(2, 8);

  function localEsc(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }
  function esc(s) { return R ? R.escapeHtml(s) : localEsc(s); }
  // 降級路徑(RenderUtil 缺失)也一律本地跳脫,API 文字絕不未跳脫進 innerHTML。
  function para(t) { return '<p class="xy-p">' + (R ? R.linkify(R.escapeHtml(t)) : localEsc(t)) + "</p>"; }

  function render(env) {
    var text = (env && (env.display_text || env.friendly_message)) || "";
    var html = text
      ? text.split(/\n+/).map(function (s) { return s.trim(); }).filter(Boolean).map(para).join("")
      : "";
    var srcs = (env && env.sources) || [];
    if (srcs.length && R) html += '<ul class="hud-sources">' + R.sourceItemsHtml(srcs) + "</ul>";
    body.innerHTML = html || '<p class="xy-p hud-muted">（沒有內容）</p>';
    body.scrollTop = 0;
  }

  async function ask(text) {
    text = (text || "").trim();
    if (!text) return;
    body.innerHTML = '<p class="xy-p hud-muted">小言思考中…</p>';
    dot.style.opacity = "0.4";
    try {
      var res = await fetch("/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text, conversation_id: conv, client_mode: "web" }),
      });
      render(await res.json());
    } catch (_) {
      body.innerHTML = '<p class="xy-p hud-muted">連不上小言（背景服務可能沒開）。</p>';
    } finally {
      dot.style.opacity = "1";
    }
  }

  function submit() { var t = input.value; input.value = ""; ask(t); }
  sendBtn.addEventListener("click", submit);
  input.addEventListener("keydown", function (e) { if (e.key === "Enter") submit(); });
  closeBtn.addEventListener("click", function () { try { window.close(); } catch (_) {} });
  input.focus();
})();
