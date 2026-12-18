/* Pure, testable render helpers shared by the browser UI and offline (node) tests.
 * Dual-mode: attaches to window.RenderUtil in the browser and exports via CommonJS
 * for node-based unit tests. NO DOM access here — keep it pure so it can be tested. */
(function (global) {
  "use strict";

  function escapeHtml(s) {
    // Escapes quotes too, so values placed inside double-quoted attributes (e.g.
    // sourceItemsHtml / newsItemsHtml / the skill search build `href="…"`) can never
    // break out of the attribute — closing the whole attribute-injection XSS class.
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
  }

  // Turn bare http(s) urls in ALREADY-ESCAPED text into clickable links (so a url the
  // model wrote in prose, e.g. https://estate.ltn.com.tw/, opens in a new tab). Trailing
  // sentence punctuation is left outside the link.
  function linkify(escaped) {
    return String(escaped == null ? "" : escaped).replace(
      /(https?:\/\/[^\s<]+[^\s<.,;:!?)）。，、！？「」])/g,
      '<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>');
  }

  // Render a list of sources as <li> items. Each item is either an object
  // {label|title, url|href} or a plain string. A real http(s) url becomes a clickable
  // <a>; an object is NEVER stringified to "[object Object]".
  function sourceItemsHtml(items) {
    return (items || []).map(function (i) {
      if (i && typeof i === "object") {
        var label = escapeHtml(i.label || i.title || i.url || i.href || "");
        var url = i.url || i.href || "";
        return (typeof url === "string" && /^https?:\/\//.test(url))
          ? '<li><a href="' + escapeHtml(url) +
              '" target="_blank" rel="noopener noreferrer">' + label + "</a></li>"
          : "<li>" + label + "</li>";
      }
      return "<li>" + escapeHtml(i) + "</li>";
    }).join("");
  }

  // Render a news list: each item is {headline, url, source, date}. The HEADLINE is a
  // clickable link straight to that article (Google News per-article url); source·date
  // shown as muted meta. An object is NEVER stringified to "[object Object]".
  function newsItemsHtml(items) {
    return (items || []).map(function (n) {
      if (!n || typeof n !== "object") return "<li>" + escapeHtml(n) + "</li>";
      var headline = escapeHtml(n.headline || n.title || n.url || "");
      var url = n.url || "";
      var head = (typeof url === "string" && /^https?:\/\//.test(url))
        ? '<a href="' + escapeHtml(url) + '" target="_blank" rel="noopener noreferrer">' + headline + "</a>"
        : headline;
      var meta = [n.source, n.date].filter(Boolean).map(escapeHtml).join(" · ");
      var metaHtml = meta ? '<div class="news-meta">' + meta + "</div>" : "";
      return '<li class="news-item">' + head + metaHtml + "</li>";
    }).join("");
  }

  var api = { escapeHtml: escapeHtml, linkify: linkify, sourceItemsHtml: sourceItemsHtml,
              newsItemsHtml: newsItemsHtml };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  global.RenderUtil = api;
})(typeof window !== "undefined" ? window : (typeof globalThis !== "undefined" ? globalThis : this));
