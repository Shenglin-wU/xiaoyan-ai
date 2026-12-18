/* 小言 AI — 前端邏輯（Slice 1）。
   外觀沿用舊版；所有 API 呼叫改接新版單一 Agent 工具迴圈後端。
   原則：不向使用者顯示 JSON / 工具名稱 / ref / locator 等技術細節。 */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const state = {
  conversationId: "",
  assistantName: "小言",
  sending: false,
  pendingConfirm: false,
};

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  let data = {};
  try { data = await res.json(); } catch (_) { data = {}; }
  if (!res.ok) data.ok = false;
  return data;
}

/* ---------- 名稱套用 ---------- */
function applyName() {
  const name = state.assistantName || "小言";
  $$("[data-tpl]").forEach((el) => {
    const tpl = el.getAttribute("data-tpl");
    el.textContent = tpl.replace(/\{name\}/g, name);
  });
}

/* ---------- 導覽 ---------- */
function nav(page) {
  $("#page-home").classList.toggle("hidden", page !== "home");
  $("#page-settings").classList.toggle("hidden", page !== "settings");
  $("#nav-home").classList.toggle("active", page === "home");
  $("#nav-settings").classList.toggle("active", page === "settings");
  if (page === "settings") loadSettingsPage();
}

/* ---------- 聊天 ---------- */
function bubbleUser(text) {
  const flow = $("#flow");
  const empty = $("#chatEmpty");
  if (empty) empty.remove();
  const div = document.createElement("div");
  div.className = "me";
  div.textContent = text;
  flow.appendChild(div);
  flow.scrollTop = flow.scrollHeight;
}

// 任務進行中只顯示狀態，不放常駐「停止」按鈕（§十六）。要中斷直接輸入或說「停」，
// 會走同一個 Interrupt Channel；不另建第二套停止機制。
function spinner() {
  const flow = $("#flow");
  const wrap = document.createElement("div");
  wrap.className = "xy";
  wrap.innerHTML =
    `<div class="panel"><div class="spin"><span class="d"></span>` +
    `<span class="spin-text">${escapeHtml(state.assistantName)} 正在處理…</span>` +
    `</div></div>`;
  flow.appendChild(wrap);
  flow.scrollTop = flow.scrollHeight;
  return {
    remove: () => wrap.remove(),
    setText: (t) => {
      const el = wrap.querySelector(".spin-text");
      if (el && t) el.textContent = t;
      flow.scrollTop = flow.scrollHeight;
    },
    // Live reply: replace the spinner with the model's text as it streams in (逐字冒出).
    setStream: (t) => {
      const panel = wrap.querySelector(".panel");
      if (panel && t) {
        panel.innerHTML = `<h3>${escapeHtml(state.assistantName)}</h3>` +
          `<div class="xy-body xy-stream">${renderParas(t)}</div>`;
      }
      flow.scrollTop = flow.scrollHeight;
    },
  };
}

/* ---------- 待命語音（§二/§二十二）— 低存在感，無顯眼麥克風按鈕 ----------
   使用者在設定開啟「語音待命」並授權麥克風後，用瀏覽器 Web Speech API 連續聆聽。
   一句話說完（VAD/end）→ STT → 直接送進 Agent（不放進輸入框等手動送出）。
   說「停/取消/先不要發/是楊梅不是台北」→ 走同一個 Interrupt Channel（含 TTS barge-in）。
   伺服器端 STT 仍 staged；不支援時誠實顯示「語音功能尚未啟用」，不假裝在聽。 */
const voice = { rec: null, on: false, supported: false, speaking: false, utter: null,
                previewSpoken: "",  // 這回合串流時已經先念掉的開頭句
                inflight: null,     // 上一段 speak 的串流；接續段要等它結束才排隊
                audio: null, warmed: false, queue: [], playing: false, speakAbort: null,
                gen: 0,            // generation token: a superseded/aborted speak must not fall back to the old voice
                // Web Audio gapless playback: schedule clauses back-to-back on the AC timeline.
                ac: null, nextTime: 0, sources: [], b64q: [], decoding: false,
                lastInteract: 0,     // 喚醒詞跟進視窗：上次語音互動時間
                awake: false,        // 喚醒/休眠狀態：睡眠中只認名字喚醒；醒著免再喊名字
                lastActivity: 0 };   // 看門狗：辨識最後活動時間(onstart/onresult)，太久沒動就重啟

// AudioContext needs a user gesture to start (autoplay policy). Resume it on the first
// interaction so the first spoken reply isn't blocked.
function _ensureAC() {
  if (!voice.ac) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return null;
    try { voice.ac = new AC(); } catch (_) { return null; }
  }
  if (voice.ac.state === "suspended") { try { voice.ac.resume(); } catch (_) {} }
  return voice.ac;
}
["click", "keydown", "touchstart"].forEach((ev) =>
  document.addEventListener(ev, () => _ensureAC(), { once: true, passive: true }));

// 預熱伺服器端 MeloTTS 常駐引擎（模型載入約 8~12s）→ 之後每句回覆約 1 秒就出聲。
// 失敗（引擎未裝）會誠實回 ok:false，前端不擋、改用瀏覽器內建語音。
function warmUpVoice() {
  if (voice.warmed) return;
  voice.warmed = true;
  try { api("/api/voice/speak/warmup", { method: "POST" }).catch(() => {}); } catch (_) {}
}

let _voiceStatusSeq = 0;                 // bumps on every status change → delayed reverts can tell
                                         // if a NEWER status superseded theirs (avoid clobbering it)
// The server keeps the real voice state (正在聆聽 / 正在回覆) so a scheduled report
// waits for the owner and the orb can tell 小言's own speech from a command.
let _reportedSpeaking = false;
function reportVoiceActivity(kind, active) {
  try {
    api("/api/voice/runtime/activity", { method: "POST",
      body: JSON.stringify({ kind, active: !!active, source: "web" }) }).catch(() => {});
  } catch (_) {}
}
function setVoiceStatus(label) {
  _voiceStatusSeq += 1;
  const speakingNow = label === "正在回覆";
  if (speakingNow !== _reportedSpeaking) { _reportedSpeaking = speakingNow; reportVoiceActivity("speaking", speakingNow); }
  const box = $("#voiceStatus"), lab = $("#voiceLabel");
  if (!box || !lab) return;
  if (!label) { box.hidden = true; return; }
  box.hidden = false; lab.textContent = label;   // textContent, not innerHTML → 聽到XX 無 XSS
}

async function speakReply(text, opts) {
  // 接續的那段必須等前一段「串流完」才開始排隊，否則兩個 speak 會同時把 clause 丟進
  // 同一個佇列，聽起來就是順序錯亂。等待期間若使用者打斷（世代變了），就不要再開口。
  const continuation = !!(opts && opts.continuation);
  const previous = voice.inflight;
  const genAtCall = voice.gen;
  const run = (async () => {
    if (continuation) {
      if (previous) { try { await previous; } catch (_) {} }
      if (voice.gen !== genAtCall) return;
    }
    return _speakReplyNow(text, opts);
  })();
  voice.inflight = run.catch(() => {});
  return run;
}

async function _speakReplyNow(text, opts) {
  // 語音回覆只念 speakable_text（1～3 句），可被 barge-in 立即中止。
  // 串流優先：伺服器邊合成邊吐，第一句一到就先念（~0.5–1s 出聲），其餘排隊接著念。
  // 串流不可用 → 退回非串流整段；再不行 → 退回瀏覽器內建語音。誠實，不假裝出聲。
  // 世代守衛：被「取代或中止」的 speak（barge-in／重複觸發）不得繼續往退路階梯走，
  // 否則舊的瀏覽器語音會在新的 MeloTTS 之外又念第二次（雙語音）。瀏覽器語音只當「這次
  // 最新 speak 的伺服器 TTS 全失敗」的最後退路。
  if (!state.voiceReply || !text) return;
  // 接續模式：伺服器已經先念了開頭那句，這裡接著念剩下的。不能走 stopSpeaking()，
  // 否則會把還在播的開頭切掉；沿用同一個世代，barge-in 仍然一次停掉全部。
  const continuation = !!(opts && opts.continuation);
  voice.speakingText = continuation ? (voice.speakingText || "") + text : text;
  if (!continuation) stopSpeaking();      // 取消前一個 speak（會 voice.gen++）
  const myGen = voice.gen;                // 本次世代；之後若被取代就停手、不退回舊語音
  const controller = new AbortController();
  voice.speakAbort = controller;
  const superseded = () => myGen !== voice.gen || controller.signal.aborted;
  let gotAudio = false;
  try {
    const resp = await fetch("/api/voice/speak/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, conversation_id: state.conversationId, capture_mode: "web_tts" }),
      signal: controller.signal,
    });
    if (!resp.ok || !resp.body) throw new Error("no stream");
    const reader = resp.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const frame = buf.slice(0, idx); buf = buf.slice(idx + 2);
        const line = frame.split("\n").find((l) => l.startsWith("data: "));
        if (!line) continue;
        let ev; try { ev = JSON.parse(line.slice(6)); } catch (_) { continue; }
        // Barge-in guard: if this speak was superseded/aborted (使用者開口打斷),
        // stop enqueuing immediately — never revive the old, unfinished speech.
        if (superseded()) return;
        if (ev.event === "audio" && ev.audio) { gotAudio = true; enqueueClause(ev.audio); }
      }
    }
    if (gotAudio) return;                 // MeloTTS 串流已在播 → 完成，絕不再念舊語音
  } catch (_) { if (gotAudio) return; }   // 串流中途被中止（barge-in）或失敗
  // 串流沒產生任何音訊。只有「最新且未被中止」的 speak 才可以繼續退路；被取代/中止的
  // 一律停在這裡，舊的瀏覽器語音才不會重複念第二次。
  if (superseded()) return;
  try {
    const r = await fetch("/api/voice/speak", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, conversation_id: state.conversationId, capture_mode: "web_tts" }),
      signal: controller.signal,
    });
    if (r.ok && (r.headers.get("content-type") || "").includes("audio")) {
      if (superseded()) return;
      return playClipBlob(await r.blob());
    }
  } catch (_) { /* fall through */ }
  if (superseded()) return;
  return speakReplyBrowser(text);         // 真正最後退路：本次（最新）speak 的伺服器 TTS 全失敗
}

function _b64ToBlob(b64, type) {
  const bin = atob(b64), arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return new Blob([arr], { type });
}
function _b64ToBytes(b64) {
  const bin = atob(b64), arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}

// GAPLESS playback (任務: 念不卡): decode each clause to an AudioBuffer and schedule it
// back-to-back on the AudioContext timeline, so there is NO gap between clauses (the old
// per-clause <audio> swap left audible stutters). Clauses are decoded in arrival ORDER.
function enqueueClause(b64) {
  voice.b64q.push(b64);
  voice.speaking = true; voice.speakStart = Date.now(); setVoiceStatus("正在回覆");
  _pumpClauses();
}

async function _pumpClauses() {
  if (voice.decoding) return;           // single sequential decoder preserves clause order
  const ac = _ensureAC();
  if (!ac) {                            // no Web Audio → fall back to <audio> elements
    while (voice.b64q.length) playClipBlob(_b64ToBlob(voice.b64q.shift(), "audio/wav"));
    return;
  }
  voice.decoding = true;
  const myGen = voice.gen;
  try {
    while (voice.b64q.length) {
      if (myGen !== voice.gen) return;  // superseded / stopped → stop scheduling
      const bytes = _b64ToBytes(voice.b64q.shift());
      let buf;
      try { buf = await ac.decodeAudioData(bytes.buffer); }
      catch (_) { continue; }           // a bad clause → skip, keep going
      if (myGen !== voice.gen) return;
      const startAt = Math.max(ac.currentTime + 0.02, voice.nextTime);
      const src = ac.createBufferSource();
      src.buffer = buf; src.connect(ac.destination);
      src.onended = () => {
        voice.sources = voice.sources.filter((s) => s !== src);
        if (!voice.sources.length && !voice.b64q.length && !voice.decoding) {
          voice.speaking = false;
          // 念完即重開跟進視窗：小言回覆後使用者可直接接話，不必每句都再喊喚醒詞。
          if (voice.on) { setVoiceStatus(voice.awake ? "正在聆聽" : "待命中（喊名字喚醒）"); openFollowupWindow(); }
        }
      };
      src.start(startAt);
      voice.nextTime = startAt + buf.duration;   // next clause begins exactly here → gapless
      voice.sources.push(src);
    }
  } finally {
    voice.decoding = false;
    // Re-pump whenever clauses remain — even if THIS (old) generation was superseded mid-decode.
    // stopSpeaking() already cleared b64q on barge-in, so anything left is the NEW reply's audio
    // and must play (打斷後以新的為主,不能因舊 decoder 卡住新語音). A fresh pump adopts voice.gen.
    if (voice.b64q.length) _pumpClauses();
  }
}

function playClipBlob(blob) {
  // 回傳「播完」的 Promise。串流路徑有佇列保順序，這條退路沒有——接續段若在首句還在
  // 播的時候就開始，會直接蓋掉 voice.audio，兩段一起出聲。
  const url = URL.createObjectURL(blob);
  const a = new Audio(url); voice.audio = a;
  voice.speaking = true; voice.speakStart = Date.now(); setVoiceStatus("正在回覆");
  return new Promise((resolve) => {
    const done = () => { voice.speaking = false; try { URL.revokeObjectURL(url); } catch (_) {}
                         if (voice.on) { setVoiceStatus(voice.awake ? "正在聆聽" : "待命中（喊名字喚醒）"); openFollowupWindow(); }
                         resolve(); };
    a.onended = done; a.onerror = done;
    a.play().catch(() => done());
  });
}

function speakReplyBrowser(text) {
  // 同樣回傳「念完」的 Promise。這條退路開頭就 speechSynthesis.cancel()，如果接續段在
  // 首句還在念的時候啟動，會把自己的開頭切掉。
  if (!window.speechSynthesis || !text) return Promise.resolve();
  try { window.speechSynthesis.cancel(); } catch (_) {}
  const u = new SpeechSynthesisUtterance(text);
  u.lang = "zh-TW";
  voice.speaking = true; voice.speakStart = Date.now(); setVoiceStatus("正在回覆");
  voice.utter = u;
  return new Promise((resolve) => {
    const finish = () => { voice.speaking = false;
                           if (voice.on) { setVoiceStatus(voice.awake ? "正在聆聽" : "待命中（喊名字喚醒）"); openFollowupWindow(); }
                           resolve(); };
    u.onend = finish;
    u.onerror = finish;    // 沒有這個，被 cancel 掉的那次會讓接續段永遠等下去
    try { window.speechSynthesis.speak(u); } catch (_) { finish(); }
  });
}

function stopSpeaking() {
  voice.gen++;  // invalidate any in-flight speak so it can't fall back to the old browser voice
  try { if (window.speechSynthesis) window.speechSynthesis.cancel(); } catch (_) {}
  if (voice.speakAbort) { try { voice.speakAbort.abort(); } catch (_) {} voice.speakAbort = null; }
  // Web Audio gapless: stop all scheduled clause sources + reset the timeline.
  voice.b64q = [];
  (voice.sources || []).forEach((s) => { try { s.onended = null; s.stop(); } catch (_) {} });
  voice.sources = []; voice.nextTime = 0;
  // legacy <audio> fallback (non-stream clip / no-Web-Audio path).
  voice.queue.forEach((u) => { try { URL.revokeObjectURL(u); } catch (_) {} });
  voice.queue = []; voice.playing = false;
  if (voice.audio) { try { voice.audio.pause(); } catch (_) {} voice.audio = null; }
  voice.speaking = false;
}

const _INTERRUPT_WORDS = ["停", "停止", "取消", "先不要發", "不要發", "不是這個", "等一下"];
function looksLikeInterrupt(t) { return _INTERRUPT_WORDS.some((w) => t.includes(w)); }

// 休眠指令：醒著時說這些 → 回到睡眠(之後要再喊名字才喚醒)。短句精準比對，避免誤睡。
const _SLEEP_WORDS = ["休眠", "睡覺", "睡吧", "去睡", "先休息", "休息一下", "先這樣", "沒事了",
                      "安靜一下", "先睡", "退下", "你可以休息了", "不用了謝謝",
                      "待命", "待機", "先待命", "在這裡待命", "去待命", "回待命", "待命中"];
function looksLikeSleep(t) {
  const s = (t || "").replace(/[\s，,。、！!？?~～]/g, "");
  return s.length <= 12 && _SLEEP_WORDS.some((w) => s.includes(w));
}

// 語音看門狗：連續辨識在 Chrome 偶爾會悄悄死掉(講幾句就當機、叫不動)。每 7 秒檢查一次，
// 太久沒有任何辨識事件就重建 recognizer；醒著但久未互動則自動回睡眠。
let _voiceWatchdogTimer = null;
function _startVoiceWatchdog() {
  if (_voiceWatchdogTimer) return;
  _voiceWatchdogTimer = setInterval(() => {
    if (!voice.on) return;
    const now = Date.now();
    if (voice.speaking) {
      // 念的時候不算當機；但防『speaking 卡死』:短回覆的 TTS 不可能播超過 35 秒,若卡這麼久多半是
      // 被打斷的播放沒觸發 onended → 強制解除,讓聆聽恢復(否則看門狗永遠 early return、叫不動)。
      if (now - (voice.speakStart || now) > 35000) { voice.speaking = false; }
      else { voice.lastActivity = now; return; }
    }
    const stale = now - (voice.lastActivity || 0);
    const sinceBuilt = now - (voice.recBuiltAt || 0);
    // 重建/刷新一個全新的 recognizer(免 API,很便宜),涵蓋三種情況：
    //  ① 明確停掉、restartRec 沒救回 (!recRunning 超過 3 秒)
    //  ② 靜默死亡——Chrome 有時不觸發 onend 就讓 rec 失效、recRunning 卡 true(超過 12 秒無任何事件)
    //  ③ 主動定期刷新——Chrome 連續辨識會隨時間劣化,每 40 秒換一個新的(此時是靜默期,換掉只有極短空檔)
    // 「靜默期換掉健康 rec」是無害的(只是重新聆聽),所以門檻可以放低、換取穩定。
    if ((!voice.recRunning && stale > 3000) || stale > 12000
        || (sinceBuilt > 40000 && stale > 2000)) {   // 主動刷新只在短暫靜默,不打斷正在說的話
      voice.lastActivity = now;
      voice.recBuiltAt = now;
      _buildRecognizer();                                            // 輕量重建(不重打 API)
      return;
    }
    if (voice.awake && now - (voice.lastInteract || 0) > 180000) {   // 醒著閒置 3 分 → 自動睡
      voice.awake = false;
      setVoiceStatus("待命中（喊名字喚醒）");
    }
  }, 5000);
}

function _normVoice(s) {
  return (s || "").toLowerCase().replace(/[\s，。、！？!?,.…「」（）()0-9]/g, "");
}
function isEchoOfTts(transcript) {
  // 內容比對防回音：回音是「念稿原文照順序被唸回來」，所以辨識結果會是念稿的『連續』子串；
  // 使用者開口的話不會是念稿的連續片段。用『最長連續共同片段』判斷，而不是「字元分散命中」
  // （後者會把使用者的不同短句誤判成回音、漏接 barge-in）。偏保守但以有序連續為準。
  const tts = _normVoice(voice.speakingText);
  const heard = _normVoice(transcript);
  if (!tts || heard.length < 2) return false;
  if (tts.includes(heard)) return true;                 // 整段就是念稿的連續片段 → 回音
  let best = 0;                                          // 最長「出現在念稿裡的連續片段」
  for (let i = 0; i < heard.length; i++) {
    for (let j = i + 2; j <= heard.length; j++) {
      if (tts.includes(heard.slice(i, j))) best = Math.max(best, j - i);
      else break;                                       // 再長也不會是子串 → 停止延伸
    }
  }
  // 有序連續命中夠長才算回音：≥5 字，或較長句中連續片段占 ≥80%。短的不同短句不會中。
  return best >= 5 || (heard.length >= 5 && best / heard.length >= 0.8);
}

// 喚醒詞（client 端）= 使用者為小言取的名字（設定 assistant_nickname，可改名），不寫死。
// 連續聆聽時只對這名字反應，避免把環境語音當指令（也是隱私保護）。互動後 20 秒為跟進視窗。
// 只有預設名「小言」帶 Web Speech zh-TW 常見同音誤辨；自訂名做精確＋招呼前綴比對。
const _WAKE_HOMOPHONES = { "小言": ["小妍", "小嚴", "小研", "曉言", "小顏", "小炎", "曉妍"] };
const _WAKE_PREFIXES = ["嘿", "哈囉", "哈嘍", "欸", "誒"];
// 數字名字(例:「01」)使用者會唸成中文「零一」，Web Speech 轉成中文字，對不上字面「01」。
// 為純數字短名字補口語讀音變體(含電話式洞/么)，讓「零一」也能喚醒。
const _DIGIT_READINGS = { "0": ["零", "洞"], "1": ["一", "么"], "2": ["二", "兩"], "3": ["三"],
  "4": ["四"], "5": ["五"], "6": ["六"], "7": ["七"], "8": ["八"], "9": ["九"] };
function spokenVariants(name) {
  if (!/^[0-9]+$/.test(name) || name.length > 4) return [];
  let combos = [""];
  for (const ch of name) {
    const reads = _DIGIT_READINGS[ch] || [ch];
    const next = [];
    combos.forEach((c) => reads.forEach((r) => next.push(c + r)));
    combos = next.slice(0, 16);                 // 上限，避免長數字爆炸
  }
  return combos;
}
function wakeNames() {
  const name = (state.assistantName || "小言").trim();
  const bases = [name].concat(_WAKE_HOMOPHONES[name] || [], spokenVariants(name));
  const prefixed = [];
  _WAKE_PREFIXES.forEach((p) => bases.forEach((n) => prefixed.push(p + n)));
  return prefixed.concat(bases);                // 帶前綴的較長，先比；再比純名字
}
function stripWakeWord(t) {
  // 名字出現在句中『任何位置』都算喚醒（使用者要的：任何詞+自訂名字 都會回應），把名字拿掉、
  // 其餘當指令。先比較長的(帶招呼前綴/同音)，再比純名字，避免只剝到一半。
  for (const w of wakeNames()) {
    if (w && t.includes(w)) {
      return t.replace(w, " ").replace(/\s+/g, " ")
              .replace(/^[\s，,、。：:!！?？~～]+|[\s，,、。：:!！?？~～]+$/g, "").trim();
    }
  }
  return null;                                  // 整句都沒有名字 → 沒喊喚醒詞
}
// 標記最近一次語音互動時間（看門狗用來算「醒著閒置自動休眠」）。
function openFollowupWindow() { voice.lastInteract = Date.now(); }

// 某些瀏覽器要使用者手勢才允許開麥克風 → auto-start 被擋時，第一個點擊/按鍵再試一次。
let _gestureArmed = false;
function armGestureStart() {
  if (_gestureArmed) return;
  _gestureArmed = true;
  const kick = () => {
    document.removeEventListener("click", kick);
    document.removeEventListener("keydown", kick);
    _gestureArmed = false;
    setVoiceStandby(true).catch(() => {});
  };
  document.addEventListener("click", kick, { once: true });
  document.addEventListener("keydown", kick, { once: true });
}

async function onVoiceTranscript(transcript, confidence) {
  const t = (transcript || "").trim();
  if (!t) return;
  // Barge-in（說話即停）：念的時候，使用者一開口就停下來聽。用內容比對擋掉小言自己的回音，
  // 而不是一律忽略——這樣「任何使用者說話」都能打斷，回音卻不會自我打斷。
  if (voice.speaking) {
    if (looksLikeInterrupt(t)) { stopSpeaking(); }   // 「停／取消…」→ 一律停
    else if (isEchoOfTts(t)) { return; }             // 小言自己念的回音 → 忽略，不打斷
    else { stopSpeaking(); }                         // 使用者開口（內容不同）→ 立即停，往下當輸入處理
  }
  // 任務進行中 → 任何話都走同一個 Interrupt Channel（隨時喊停正在跑的任務）。
  if (state.sending) {
    bubbleUser(t);                                   // 顯示完整原話(無 🎤)
    const r = await api("/api/voice/interrupt", {
      method: "POST",
      body: JSON.stringify({ transcript: t, conversation_id: state.conversationId, confidence }),
    });
    if (r && r.handled && !r.needs_followup_turn) {
      state.stopping = true;
      if (state.abortController) { try { state.abortController.abort(); } catch (_) {} }
      renderResult({ friendly_message: r.reply, status: "已取消" });
    } else if (r && r.needs_followup_turn) {
      state.stopping = true;
      if (state.abortController) { try { state.abortController.abort(); } catch (_) {} }
      state.sending = false;
      setTimeout(() => sendMessage(t, false, false), 250);   // 已 bubble，不重複顯示
    }
    return;
  }

  const stripped = stripWakeWord(t);   // 整句任何位置含名字 → 去掉名字其餘當指令；無名字 → null

  if (!voice.awake) {
    // 睡眠中：只有喊名字才喚醒。喊名字後保持清醒，之後免再喊名字，直到說「休眠」或久未互動。
    if (stripped === null) {
      setVoiceStatus("聽到「" + t.slice(0, 10) + "」（喊我的名字喚醒）");
      const seq = _voiceStatusSeq;
      setTimeout(() => {
        if (voice.on && !voice.speaking && seq === _voiceStatusSeq) setVoiceStatus("待命中（喊名字喚醒）");
      }, 1800);
      return;
    }
    voice.awake = true;
    setVoiceStatus("正在聆聽");
    if (!stripped) {
      // 只喊名字沒接指令 → 文字＋語音都回應（像真助理；文字也顯示在對話區）。
      bubbleUser(t);                                  // 顯示完整原話(含名字，無 🎤)
      const ack = "在，有什麼需要我幫忙的嗎？";
      renderResult({ friendly_message: ack });
      if (state.voiceReply) { try { speakReply(ack); } catch (_) {} }
      return;
    }
    if (looksLikeSleep(stripped)) {   // 「名字+待命/休眠」= 喊名字叫它去待命 → 直接睡,不送指令
      voice.awake = false;
      bubbleUser(t);
      const ack = "好，我先待命，需要時再喊我一聲。";
      renderResult({ friendly_message: ack });
      if (state.voiceReply) { try { speakReply(ack); } catch (_) {} }
      setVoiceStatus("待命中（喊名字喚醒）");
      return;
    }
    // 喊名字＋指令：顯示完整原話、送出去名字後的指令（同樣要先過「聽清楚了嗎」）
    if (!(await voiceSafeToSubmit(stripped, confidence, t))) return;
    sendMessage(stripped, false, t);
    return;
  }

  // 醒著：自由對話，不用再喊名字。
  if (looksLikeSleep(t)) {
    voice.awake = false;
    bubbleUser(t);
    const ack = "好，我先休息，需要時再喊我一聲。";
    renderResult({ friendly_message: ack });
    if (state.voiceReply) { try { speakReply(ack); } catch (_) {} }
    setVoiceStatus("待命中（喊名字喚醒）");
    return;
  }
  // 一般指令：醒著時整句即指令（若不小心夾了名字也去掉）。顯示完整原話、送出指令。
  const cmd = stripped !== null ? (stripped || t) : t;
  if (!(await voiceSafeToSubmit(cmd, confidence, t))) return;
  sendMessage(cmd, false, t);
}

// 這句話該不該當成指令執行,由伺服器上那個唯一的語音受理決策回答(原生語音走的同一個),
// 而不是瀏覽器自己判斷。原本網頁端聽到什麼就送什麼,所以半句「幫我把…刪掉」會直接變成指令;
// 原生那條早就會把它判成 needs_confirmation。這裡只問結果、把話覆誦回去。
async function voiceSafeToSubmit(command, confidence, spokenText) {
  let d = null;
  try {
    d = await api("/api/voice/route", {
      method: "POST",
      body: JSON.stringify({
        transcript: command, confidence: confidence || 0.0,
        conversation_id: state.conversationId, needs_wakeword: false,
      }),
    });
  } catch (_) { return true; }        // 檢查本身壞了不該讓人講不了話
  if (!d || d.route === "command") return true;
  if (d.route === "interrupt") return true;   // 中斷另有通道,不在這裡擋
  bubbleUser(spokenText || command);
  const again = d.route === "needs_confirmation"
    ? "我只聽到「" + command.slice(0, 12) + "」，後面是要做什麼？這種動作我不想猜。"
    : (d.message || "我沒聽清楚，可以再說一次嗎？");
  renderResult({ friendly_message: again });
  if (state.voiceReply) { try { speakReply(again); } catch (_) {} }
  return false;
}

async function setVoiceStandby(on) {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  voice.supported = !!SR;
  if (on && !SR) {
    setVoiceStatus("語音功能尚未啟用");
    toast && toast("#voiceToast", "這個瀏覽器沒有可用的語音辨識。", false);
    return false;
  }
  await api("/api/voice/runtime/mic-auth", { method: "POST", body: JSON.stringify({ authorized: on }) });
  await api(`/api/voice/runtime/standby?enable=${on ? "true" : "false"}`, { method: "POST" });
  if (!on) {
    voice.on = false;
    try { voice.rec && voice.rec.stop(); } catch (_) {}
    setVoiceStatus("麥克風已關閉"); setTimeout(() => setVoiceStatus(null), 1500);
    return true;
  }
  voice.on = true;
  if (!_buildRecognizer()) { armGestureStart(); }   // start race → 等手勢再試(看門狗也會救)
  return true;
}

// Build (or rebuild) the recognizer WITHOUT re-calling the mic-auth/standby APIs — so the
// watchdog can refresh it cheaply and often. Chrome's continuous SpeechRecognition degrades
// over time (「三不五時當機」), so a fresh recognizer is the reliable fix. Returns true if start
// succeeded synchronously. Never throws.
function _buildRecognizer() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SR || !voice.on) return false;
  try { voice.rec && voice.rec.stop(); } catch (_) {}   // 停舊的，避免新舊疊加
  const rec = new SR();
  rec.lang = "zh-TW"; rec.continuous = true; rec.interimResults = false; rec.maxAlternatives = 1;
  rec.onstart = () => { voice.lastActivity = Date.now(); if (voice.rec === rec) voice.recRunning = true; };
  rec.onspeechstart = () => { if (voice.rec === rec) reportVoiceActivity("recording", true); };
  rec.onspeechend = () => { if (voice.rec === rec) reportVoiceActivity("recording", false); };
  rec.onresult = (e) => {
    voice.lastActivity = Date.now();
    const res = e.results[e.results.length - 1];
    if (!res || !res.isFinal) return;
    voice.lastInteract = Date.now();                          // 有互動 → 重置自動休眠計時
    onVoiceTranscript(res[0].transcript, res[0].confidence || 0.0);
  };
  let restartFails = 0;
  function restartRec() {
    if (!voice.on || voice.rec !== rec) return;   // 被取代的舊 rec 不復活(避免疊加)
    try { rec.start(); restartFails = 0; }
    catch (_) {
      restartFails += 1;
      // 不再因連續失敗就關掉聆聽(那會「講幾句就斷、叫不動」)——交給看門狗每隔幾秒重建一個全新的。
      if (restartFails <= 12) setTimeout(restartRec, 300);
    }
  }
  rec.onend = () => {   // 只有『當前』rec 的事件才改 recRunning，舊 rec 的非同步 onend 不污染新 rec
    voice.lastActivity = Date.now();
    if (voice.rec === rec) { voice.recRunning = false; restartRec(); }
  };
  rec.onerror = (e) => {
    const err = e && e.error;
    if (err === "not-allowed" || err === "service-not-allowed") {
      voice.on = false;
      setVoiceStatus("麥克風未授權");      // 誠實：真的沒授權就不假裝在聽
      armGestureStart();
    }
    // "no-speech"/"aborted"/"network" 等：onend 會重啟，看門狗也會兜底，不在此關閉
  };
  voice.rec = rec;
  voice.recBuiltAt = Date.now();
  _startVoiceWatchdog();
  try {
    rec.start();
    setVoiceStatus(voice.awake ? "正在聆聽" : "待命中（喊名字喚醒）");
    return true;
  } catch (_) {
    voice.recRunning = false;   // 同步 start race：不關 voice.on,看門狗會重建
    return false;
  }
}

async function stopCurrentTask(controller) {
  // 取消前端串流，並通知後端設定 cancellation token（停止後續 LLM rounds）。
  try { if (controller) controller.abort(); } catch (_) {}
  if (state.conversationId) {
    try {
      await fetch(`/api/tasks/${encodeURIComponent(state.conversationId)}/cancel`,
                  { method: "POST" });
    } catch (_) {}
  }
}

const PHASE_OK = "已完成";
function statusClass(status) {
  if (status === "已完成") return "result-ok";
  if (status === "失敗" || status === "local_capability_error") return "result-bad";
  return "";
}

// 「關閉麥克風」是本機控制,不是聊天內容。回覆說「已關閉」就必須真的關掉這一端的
// 收音,否則就是假成功。桌面對話球用 meta.voice_input_action 做同一件事。
function applyVoiceControlAction(res) {
  const action = (res && res.meta && res.meta.voice_input_action) || "";
  if (action === "disable") { if (voice.on) setVoiceStandby(false); return; }
  if (action === "enable") { if (!voice.on) setVoiceStandby(true); }
}

// 「把我們的對話清空」: conversation_start_fresh started the conversation again; the
// page empties before the reply is shown (nothing is deleted on the computer).
function applyFreshStart(res) {
  const action = (res && res.meta && res.meta.start_fresh) || "";
  if (action === "clear") { const f = $("#flow"); if (f) f.innerHTML = ""; }
}

function renderResult(res) {
  applyVoiceControlAction(res);
  applyFreshStart(res);
  const flow = $("#flow");
  const wrap = document.createElement("div");
  wrap.className = "xy";

  const friendly = res.display_text || res.friendly_message || "完成了。";
  let html = `<div class="panel"><h3>${escapeHtml(state.assistantName)}</h3>`;
  if (Array.isArray(res.content_blocks) && res.content_blocks.length) {
    html += renderBlocks(res.content_blocks);
  } else {
    html += `<div class="xy-body">${renderParas(friendly)}</div>`;
  }
  if (Array.isArray(res.artifacts) && res.artifacts.length) {
    html += renderArtifacts(res.artifacts);
  }

  // 進度狀態（trace）— 白話、不顯示工具技術名
  if (Array.isArray(res.steps) && res.steps.length) {
  // 這次的計畫（積木）：每一步做完了沒。技術細節只出現在這個面板裡。
  const plan = (res.context_update && res.context_update.task_plan) || res.task_plan;
  let planHtml = "";
  if (Array.isArray(plan) && plan.length) {
    planHtml = `<div class="plan">` + plan.map((p, i) => {
      const state = p.done ? "done" : (p.current ? "now" : "todo");
      const mark = p.done ? "✓" : (p.current ? "▶" : "·");
      return `<div class="plan-step ${state}"><span class="pm">${mark}</span>` +
        `<span>${i + 1}. ${escapeHtml(p.label || "")}</span></div>`;
    }).join("") + `</div>`;
  }
    html += `<details class="src-details"><summary>查看執行過程</summary><div class="trace">` + planHtml;
    res.steps.forEach((s) => {
      const cls = s.success ? "ok" : "bad";
      const mark = s.success ? "✓" : "✗";
      const txt = s.summary || (s.success ? "完成" : "未成功");
      html += `<div class="row"><span class="ph">${escapeHtml(s.phase || "")}</span>` +
        `<span class="${cls}">${mark}</span><span>${escapeHtml(txt)}</span></div>`;
    });
    html += `</div>`;
    if (res.meta && (res.meta.provider || res.meta.model)) {
      html += `<div class="meta-line">服務：${escapeHtml(res.meta.provider || "")}` +
        ` · 模型：${escapeHtml(res.meta.model || "")}` +
        ` · 步驟：${res.meta.step_count ?? "-"}` +
        ` · 耗時：${res.meta.elapsed_ms ?? "-"} ms</div>`;
    }
    const m = res.metrics;
    if (m) {
      html += `<div class="meta-line">首次回應：${m.time_to_first_response_ms ?? "-"} ms` +
        ` · 總耗時：${m.total_elapsed_ms ?? "-"} ms` +
        ` · 模型輪數：${m.llm_rounds ?? "-"}` +
        ` · 工具：${m.tool_calls ?? "-"}` +
        ` · 重試：${m.retries ?? 0}` +
        (m.cache_hits ? ` · 快取命中：${m.cache_hits}` : "") + `</div>`;
    }
    html += `</details>`;
  }

  // 等待確認
  if (res.confirmation && res.status === "等待確認") {
    html += `<div class="notice confirm">🔔 ${escapeHtml(res.confirmation.summary || "需要你的確認")}</div>` +
      `<div class="acts">` +
      `<button class="btn primary" data-confirm="yes">確認執行</button>` +
      `<button class="btn ghost" data-confirm="no">取消</button></div>`;
  }

  html += `</div>`;
  wrap.innerHTML = html;
  flow.appendChild(wrap);
  flow.scrollTop = flow.scrollHeight;

  // 語音回覆：一次念完整段（內文段落＋清單每項，跳過連結/來源）。用戶說話或說「停」就停。
  const ra = res.read_aloud;
  const speak = (ra && ra.speak_text)
    || (res.voice && res.voice.speakable_text) || res.speakable_text;
  // 開頭那句可能已經在串流時念過了。伺服器算好「還沒念的部分」(continuation_text)，
  // 這裡只接著念剩下的：不重念開頭，也不會把後面吞掉。
  const spokenPreview = voice.previewSpoken || "";
  voice.previewSpoken = "";
  if (spokenPreview && ra && typeof ra.continuation_text === "string") {
    const rest = ra.continuation_text.trim();
    if (rest) speakReply(rest, { continuation: true });
  } else if (speak) {
    speakReply(speak);
  }

  // 綁定確認按鈕
  const yes = $("[data-confirm=yes]", wrap);
  const no = $("[data-confirm=no]", wrap);
  if (yes) yes.addEventListener("click", () => sendMessage("確認", true));
  if (no) no.addEventListener("click", () => sendMessage("取消", true));

  // 文章卡片：展開／收合與複製
  $$("[data-expand]", wrap).forEach((btn) => {
    btn.addEventListener("click", () => {
      const body = btn.previousElementSibling;
      if (!body) return;
      const open = body.classList.toggle("expanded");
      btn.textContent = open ? "收合" : "展開全文";
    });
  });
  $$("[data-copy]", wrap).forEach((btn) => {
    btn.addEventListener("click", () => {
      const card = btn.closest(".article-card");
      const body = card && card.querySelector(".article-body");
      const title = card && card.querySelector(".article-title");
      const text = ((title ? title.innerText + "\n\n" : "") + (body ? body.innerText : "")).trim();
      if (navigator.clipboard) navigator.clipboard.writeText(text).then(
        () => { btn.textContent = "已複製"; setTimeout(() => (btn.textContent = "複製文章"), 1500); },
        () => {});
    });
  });
}

// 任務進行中：不鎖死輸入框（§2）。把訊息送進高優先中斷通道，由後端判斷
// 是停止／取消／更正，還是一般新訊息。停／先不要發 立即生效，不排隊等任務跑完。
async function interruptDuringTask(text) {
  bubbleUser(text);
  let r = null;
  try {
    r = await api(`/api/tasks/${encodeURIComponent(state.conversationId)}/interrupt`,
                  { method: "POST", body: JSON.stringify({ text }) });
  } catch (_) { r = null; }
  if (r && r.handled && !r.needs_followup_turn) {
    state.stopping = true;
    if (state.abortController) { try { state.abortController.abort(); } catch (_) {} }
    renderResult({ friendly_message: r.reply, status: "已取消" });
  } else if (r && r.needs_followup_turn) {
    // 新任務／更正／重定向：先停舊任務，再用新內容跑一輪。
    state.stopping = true;
    if (state.abortController) { try { state.abortController.abort(); } catch (_) {} }
    renderResult({ friendly_message: r.reply, status: "正在停止" });
    state.sending = false;
    setTimeout(() => sendMessage(text, false, false), 250); // 已 bubble，不重複顯示
  } else {
    renderResult({ friendly_message: "目前操作仍在停止中；你的新指令會優先處理。", status: "" });
  }
}

function newRequestId() {
  if (globalThis.crypto && typeof globalThis.crypto.randomUUID === "function") {
    return globalThis.crypto.randomUUID();
  }
  return `web-${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

async function sendMessage(forcedText, isConfirm, displayText) {
  // displayText：語音時顯示『完整原話(含名字)』,送出的卻是去掉名字的指令;false=不顯示(已自行 bubble)。
  const ta = $("#ask");
  let text = (forcedText != null ? forcedText : ta.value).trim();
  // 附件：只在『一般打字送出』時帶上（語音/確認/forced 不帶）。送出含路徑、顯示只給乾淨檔名。
  let attachNote = "", attachNames = [];
  if (forcedText == null && !isConfirm) {
    const a = takePendingAttachmentNote(); attachNote = a.note; attachNames = a.names;
  }
  if (!text && !attachNote) return;        // 允許只傳附件（沒打字也行）
  // 任務進行中仍可輸入：把這句話走中斷通道，不要被擋掉，也不要排隊（§1/§2）。
  if (state.sending && !isConfirm) {
    ta.value = ""; ta.style.height = "auto";
    await interruptDuringTask(text || "（附件）");
    return;
  }
  if (state.sending) return;
  state.sending = true;
  if (!isConfirm) { ta.value = ""; ta.style.height = "auto"; }
  if (displayText !== false) {
    let disp = displayText != null ? displayText : text;
    if (attachNames.length) disp = (disp ? disp + "\n" : "") + "📎 " + attachNames.join("、");
    bubbleUser(disp);
  }
  text = text + attachNote;                 // 送給 agent 的內容含附件路徑（agent 用工具讀）
  const controller = new AbortController();
  // One user submission owns one stable id across SSE, disconnect recovery and
  // the synchronous fallback. Without this, an accepted stream could execute
  // again when the browser retried through /api/chat.
  const requestId = newRequestId();
  state.abortController = controller;
  state.stopping = false;
  const spin = spinner();

  try {
    // §11: live progress via SSE; fall back to plain /api/chat on any error.
    const res = await streamChat(text, spin, controller.signal, requestId);
    spin.remove();
    if (res && res.conversation_id) state.conversationId = res.conversation_id;
    if (state.stopping && !res) renderResult({ friendly_message: "好的，已停止目前的操作。", status: "已取消" });
    else if (!res) renderResult({ friendly_message: "連線出了點狀況，請稍後再試。", status: "失敗" });
    else renderResult(res);
  } catch (err) {
    if (state.stopping) {
      spin.remove();
      renderResult({ friendly_message: "好的，已停止目前的操作。", status: "已取消" });
      state.sending = false;
      return;
    }
    spin.remove();
    const res = await api("/api/chat", {
      method: "POST",
      body: JSON.stringify({
        message: text,
        conversation_id: state.conversationId,
        request_id: requestId,
        // Field evidence is only counted for a real client mode, and this one sent
        // none — so every turn taken through the web UI was invisible to the release
        // gate while the desktop orb's were counted. Someone could have used this
        // window all week and produced nothing.
        client_mode: "web",
      }),
    });
    if (res.conversation_id) state.conversationId = res.conversation_id;
    if (res.ok === false && !res.friendly_message) {
      renderResult({ friendly_message: "連線出了點狀況，請稍後再試。", status: "失敗" });
    } else {
      renderResult(res);
    }
  } finally {
    state.sending = false;
  }
}

async function streamChat(text, spin, signal, requestId) {
  const resp = await fetch("/api/chat/stream", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      message: text,
      conversation_id: state.conversationId,
      request_id: requestId,
      // The streaming path is the one the UI actually takes; the plain path is only
      // its fallback. Tagging one and not the other would have left the evidence
      // still uncounted for anyone whose stream worked.
      client_mode: "web",
    }),
    signal,
  });
  if (!resp.ok || !resp.body) throw new Error("stream unavailable");
  const reader = resp.body.getReader();
  const dec = new TextDecoder();
  let buf = "", result = null;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf("\n\n")) >= 0) {
      const frame = buf.slice(0, idx); buf = buf.slice(idx + 2);
      const line = frame.split("\n").find((l) => l.startsWith("data: "));
      if (!line) continue;
      let ev;
      try { ev = JSON.parse(line.slice(6)); } catch (_) { continue; }
      if (ev.conversation_id) state.conversationId = ev.conversation_id;
      if (ev.event === "result") result = ev.result;
      else if (ev.event === "streaming" && ev.data && ev.data.text) spin.setStream(ev.data.text);
      // 伺服器早就會送 speaking_preview（終端閘門過了之後的第一句），但前端從來沒接，
      // 所以語音一直是「整段跑完才開口」。接上去就是邊生成邊講。
      else if (ev.event === "speaking_preview" && ev.data && ev.data.text) {
        if (state.voiceReply) {
          voice.previewSpoken = ev.data.text;
          try { speakReply(ev.data.text); } catch (_) {}
        }
        if (ev.message) spin.setText(ev.message);
      }
      else if (ev.message) spin.setText(ev.message);
    }
  }
  return result;
}

function escapeHtml(s) { return RenderUtil.escapeHtml(s); }   // shared with offline tests

/* ---------- 內容區塊渲染（文章卡片 / 段落 / 清單 / 狀態 / 來源） ---------- */
function renderParas(text) {
  // 將純文字依空行或換行切成多個段落，避免一大段文字牆
  return String(text || "")
    .split(/\n{2,}|\n/)
    .map((p) => p.trim())
    .filter(Boolean)
    .map((p) => `<p class="xy-p">${RenderUtil.linkify(escapeHtml(p))}</p>`)
    .join("");
}

function renderInnerBlocks(blocks) {
  return (blocks || []).map((b) => {
    if (b.type === "heading") return `<h4 class="xy-h">${escapeHtml(b.text)}</h4>`;
    if (b.type === "paragraph") return `<p class="xy-p">${RenderUtil.linkify(escapeHtml(b.text))}</p>`;
    if (b.type === "quote") return `<blockquote class="xy-q">${escapeHtml(b.text)}</blockquote>`;
    if (b.type === "list")
      return `<ul class="xy-ul">${(b.items || []).map((i) => `<li>${escapeHtml(i)}</li>`).join("")}</ul>`;
    return "";
  }).join("");
}

function renderBlocks(blocks) {
  let html = "";
  let assistantOpen = false;
  const openBody = () => { if (!assistantOpen) { html += `<div class="xy-body">`; assistantOpen = true; } };
  const closeBody = () => { if (assistantOpen) { html += `</div>`; assistantOpen = false; } };

  blocks.forEach((b) => {
    if (b.type === "content") {
      closeBody();
      const inner = b.blocks && b.blocks.length ? renderInnerBlocks(b.blocks) : renderParas(b.text);
      const tall = (b.text || "").length > 360;
      html +=
        `<div class="article-card">` +
          (b.title ? `<div class="article-title">${escapeHtml(b.title)}</div>` : "") +
          `<div class="article-body${tall ? " collapsible" : ""}">${inner}</div>` +
          (tall ? `<button class="expand-btn" data-expand>展開全文</button>` : "") +
          `<div class="article-foot">` +
            (b.editable ? `<span class="chip">可編輯</span>` : "") +
            `<button class="copy-btn" data-copy>複製文章</button>` +
          `</div>` +
        `</div>`;
    } else if (b.type === "status") {
      closeBody();
      html += `<div class="xy-status">${escapeHtml(b.text)}</div>`;
    } else if (b.type === "news_list") {
      closeBody();
      html += `<ul class="news-list">` + RenderUtil.newsItemsHtml(b.items) + `</ul>`;
    } else if (b.type === "source_list") {
      closeBody();
      html += `<details class="src-block"><summary>來源</summary><ul class="xy-ul">` +
        RenderUtil.sourceItemsHtml(b.items) + `</ul></details>`;
    } else if (b.type === "heading") {
      openBody(); html += `<h4 class="xy-h">${escapeHtml(b.text)}</h4>`;
    } else if (b.type === "paragraph") {
      openBody(); html += `<p class="xy-p">${RenderUtil.linkify(escapeHtml(b.text))}</p>`;
    } else if (b.type === "quote") {
      openBody(); html += `<blockquote class="xy-q">${escapeHtml(b.text)}</blockquote>`;
    } else if (b.type === "list") {
      openBody();
      html += `<ul class="xy-ul">${(b.items || []).map((i) => `<li>${escapeHtml(i)}</li>`).join("")}</ul>`;
    }
  });
  closeBody();
  return html;
}

const ARTIFACT_TYPE_LABEL = {
  csv: "CSV 檔", xlsx: "Excel 檔", pdf: "PDF 檔", docx: "Word 檔",
  zip: "壓縮檔", text: "文字檔", report: "報告", table: "表格", file: "檔案",
};

function artifactBadge(a) {
  const name = a.name || "";
  const ext = name.includes(".") ? name.split(".").pop() : (a.type || "");
  return (ext || "檔").toUpperCase().slice(0, 5);
}

function renderArtifacts(artifacts) {
  const list = (artifacts || []).filter((a) => a && (a.download_url || a.preview_url));
  if (!list.length) return "";
  return `<div class="artifact-grid">` + list.map((a) => {
    if (a.type === "image" && a.preview_url) {
      return `<figure class="artifact-card">` +
        `<img src="${escapeHtml(a.preview_url)}" alt="${escapeHtml(a.name || "image")}" loading="lazy">` +
        `<figcaption>${escapeHtml(a.name || "配圖")}</figcaption>` +
        (a.download_url ? `<a class="artifact-link" href="${escapeHtml(a.download_url)}" download>下載配圖</a>` : "") +
      `</figure>`;
    }
    // Non-image artifact (csv/xlsx/pdf/docx/zip/file/table/report) -> a download card.
    const label = ARTIFACT_TYPE_LABEL[a.type] || "檔案";
    return `<figure class="artifact-card artifact-file">` +
      `<div class="artifact-file-row">` +
        `<span class="artifact-badge">${escapeHtml(artifactBadge(a))}</span>` +
        `<figcaption class="artifact-file-meta">` +
          `<span class="artifact-file-name">${escapeHtml(a.name || "檔案")}</span>` +
          `<span class="artifact-sub">${escapeHtml(label)}</span>` +
        `</figcaption>` +
      `</div>` +
      (a.download_url
        ? `<a class="artifact-link artifact-download" href="${escapeHtml(a.download_url)}" download>下載${escapeHtml(label)}</a>`
        : `<span class="artifact-sub artifact-note">目前無法下載</span>`) +
    `</figure>`;
  }).join("") + `</div>`;
}

/* ---------- 設定頁 ---------- */
async function loadSettingsPage() {
  await Promise.all([loadSettings(), loadStatus(), loadAgentInfo(), loadLearnedSkills(), runDiagnostics()]);
}

async function loadSettings() {
  const s = await api("/api/settings");
  state.assistantName = s.assistant_nickname || "小言";
  applyName();
  $("#nick").value = s.assistant_nickname || "";
  { const ut = $("#userTitle"); if (ut) ut.value = s.user_title || ""; }
  if (s.ai_provider) $("#aiProvider").value = s.ai_provider;
  const pill = $("#aiPill");
  if (s.ai_api_key_set) { pill.textContent = "已設定"; pill.className = "status-pill on"; }
  else { pill.textContent = "未設定"; pill.className = "status-pill off"; }
  const net = $("#netToggle");
  net.checked = !!s.net_enabled;
  $("#netLabel").textContent = s.net_enabled ? "開啟" : "關閉";
  const bg = $("#bgBrowserToggle");
  if (bg) { bg.checked = !!s.browser_background_mode; $("#bgBrowserLabel").textContent = s.browser_background_mode ? "背景" : "前台(真Chrome)"; }
  renderWorkspaces(s.workspaces || []);
  // 學風格判斷守則（本機、自然語言、每次執行會參考）
  const sr = $("#styleRules");
  if (sr) { try { const r = await api("/api/settings/style-rules"); sr.value = (r && r.rules) || ""; } catch (_) {} }
}

// Query a SPECIFIC provider's key status and update the 已設定/未設定 pill.
async function refreshAiPill(provider) {
  const s = await api("/api/settings?provider=" + encodeURIComponent(provider));
  const pill = $("#aiPill");
  if (s.ai_api_key_set) { pill.textContent = "已設定"; pill.className = "status-pill on"; }
  else { pill.textContent = "未設定"; pill.className = "status-pill off"; }
}

async function loadStatus() {
  const s = await api("/api/status");
  $("#versionText").textContent = s.version || "—";
  $("#pidText").textContent = s.pid || "—";
  $("#rootText").textContent = (s.paths && s.paths.project_root) || s.project_root_hint || "—";
  $("#roomPath").textContent = s.xiaoyan_room || "—";
  state._room = s.xiaoyan_room || "";
}

async function loadAgentInfo() {
  const s = await api("/api/agent/info");
  const tools = s.exposed_tools || [];
  $("#exposedTools").textContent = tools.length ? tools.join("、") : "目前沒有啟用的工具";
}

// 程式內「檢查更新」：雲端發布來源尚未接，先誠實回報。介面已備好，之後接雲端就會自動出現新版。
async function checkUpdates() {
  const box = $("#updateResult");
  if (box) box.innerHTML = '<span class="muted">檢查中…</span>';
  try {
    const r = await api("/api/product/updates/check", { method: "POST" });
    renderUpdates((r && r.result) || {});
  } catch (_) {
    if (box) box.innerHTML = '<span class="muted">檢查更新失敗，稍後再試。</span>';
  }
}
function renderUpdates(res) {
  const box = $("#updateResult");
  if (!box) return;
  const avail = res.available || [];
  if (!avail.length) {
    box.innerHTML = `<span class="muted">${escapeHtml(res.message || "已是最新版本。")}</span>`;
    return;
  }
  box.innerHTML = avail.map((u) => {
    const safeUrl = /^https?:\/\//i.test(u.download_url || "") ? u.download_url : "";
    const dl = safeUrl
      ? ` <a class="btn soft sm" href="${escapeHtml(safeUrl)}" target="_blank" rel="noopener">下載更新</a>` : "";
    return `<div class="update-item"><b>v${escapeHtml(u.version || "")}</b> ${escapeHtml(u.title || "")}`
      + `${dl} <button class="btn soft sm" data-dismiss-update="${escapeHtml(String(u.id))}">忽略</button>`
      + `<div class="muted">${escapeHtml(u.notes || "")}</div></div>`;
  }).join("");
}
async function dismissUpdate(id) {
  try {
    await api(`/api/product/updates/${encodeURIComponent(id)}/status`,
              { method: "POST", body: JSON.stringify({ status: "dismissed" }) });
    checkUpdates();
  } catch (_) {}
}

async function loadLearnedSkills() {
  const box = $("#learnedSkillsList");
  if (!box) return;
  try {
    const s = await api("/api/skills");
    const skills = (s && s.skills) || [];
    if (!skills.length) {
      box.innerHTML = '<li class="muted">還沒有學會的技能。你可以對我說「教你一個技能：…」，或到下面的技能中心發現安裝。</li>';
      return;
    }
    box.innerHTML = skills.map((sk) => {
      const name = escapeHtml(sk.name || sk.id || "(未命名技能)");
      const desc = sk.description ? " — " + escapeHtml(sk.description) : "";
      const off = sk.enabled === false ? ' <span class="muted">(已停用)</span>' : "";
      const err = sk.error ? ` <span class="muted">(${escapeHtml(sk.error)})</span>` : "";
      // 匯出成可分享 .zip（之後接雲端就能上傳給其他用戶下載）。
      const exp = (sk.id && !sk.error)
        ? ` <a class="skill-export" href="/api/skills/${encodeURIComponent(sk.id)}/export"
              download title="匯出成可分享的技能檔">匯出</a>` : "";
      return `<li><b>${name}</b>${desc}${off}${err}${exp}</li>`;
    }).join("");
  } catch (_) {
    box.innerHTML = '<li class="muted">技能清單載入失敗。</li>';
  }
}

function _safeGithubUrl(raw) {
  // Parse+validate via URL (not a regex on raw text): only https://github.com/… and the
  // NORMALIZED href (which percent-encodes any quotes/spaces) ever reaches the href attr.
  try {
    const u = new URL(String(raw || ""));
    if (u.protocol === "https:" && u.hostname === "github.com") return u.href;
  } catch (_) {}
  return "";
}

async function searchWebSkills() {
  const q = ($("#skillSearchQ") && $("#skillSearchQ").value || "").trim();
  const box = $("#skillSearchResults");
  if (!box) return;
  if (!q) { box.innerHTML = ""; return; }
  box.innerHTML = '<li class="muted">搜尋中…</li>';
  try {
    const s = await api("/api/skills/search-web", { method: "POST", body: JSON.stringify({ query: q, limit: 8 }) });
    const repos = (s && s.repositories) || [];
    if (!s || !s.ok || !repos.length) {
      const why = s && s.reason ? "搜尋暫時不可用（" + escapeHtml(s.reason) + "）" : "沒找到相關技能庫。";
      box.innerHTML = '<li class="muted">' + why + "</li>";
      return;
    }
    box.innerHTML = repos.map((r) => {
      const name = escapeHtml(r.name || "");
      // allowlist via URL parse — external data must never become a javascript:/data: link
      // nor break out of the href attribute (the normalized href is then escapeHtml'd for &).
      const safeUrl = escapeHtml(_safeGithubUrl(r.url));
      const n = Number(r.stars) || 0;
      const stars = n > 0 ? " ⭐" + n : "";
      const desc = r.description ? " — " + escapeHtml(r.description) : "";
      const title = safeUrl
        ? `<a href="${safeUrl}" target="_blank" rel="noopener"><b>${name}</b></a>`
        : `<b>${name}</b>`;
      return `<li>${title}${stars}${desc}</li>`;
    }).join("");
  } catch (_) { box.innerHTML = '<li class="muted">搜尋失敗。</li>'; }
}

async function importGithubSkill() {
  const url = ($("#skillImportUrl") && $("#skillImportUrl").value || "").trim();
  if (!url) return;
  try {
    const r = await api("/api/skills/import-github", { method: "POST", body: JSON.stringify({ url }) });
    if (!r || !r.ok) { toast("#skillToast", "匯入失敗：" + escapeHtml((r && (r.reason || r.message)) || "網址不支援"), false); return; }
    const name = (r.skill && (r.skill.name || r.skill.id)) || "這個技能";
    if (!confirm(`要安裝技能「${name}」嗎？（下載自你貼的網址，安裝前請確認來源可信）`)) return;
    const ins = await api("/api/skills/install-local", { method: "POST", body: JSON.stringify({ source_dir: r.candidate_dir, owner_confirmed: true }) });
    if (ins && ins.ok) { toast("#skillToast", `已安裝技能「${name}」。`); $("#skillImportUrl").value = ""; loadLearnedSkills(); }
    else { toast("#skillToast", "安裝失敗。", false); }
  } catch (_) { toast("#skillToast", "匯入時發生錯誤。", false); }
}

async function runDiagnostics() {
  const s = await api("/api/diagnostics");
  const box = $("#diagList");
  if (!s.checks) { box.textContent = "無法取得健檢結果。"; return; }
  const dot = (st) => st === "ok" ? "🟢" : st === "warning" ? "🟡" : "🔴";
  box.innerHTML = s.checks.map((c) =>
    `<div class="diag-row"><span class="diag-dot">${dot(c.status)}</span>` +
    `<span class="diag-label">${escapeHtml(c.label)}</span>` +
    `<span class="diag-msg">${escapeHtml(c.message)}</span></div>`).join("");
  state._diagText = s.checks.map((c) => `${c.label}: ${c.message}`).join("\n");
}

function renderWorkspaces(list) {
  const box = $("#wsList");
  if (!list.length) { box.innerHTML = `<div class="ws-empty">目前沒有自訂工作範圍。</div>`; return; }
  box.innerHTML = list.map((w) =>
    `<div class="ws-item"><div class="ws-main">` +
    `<div class="ws-name">${escapeHtml(w.display_name)}</div>` +
    `<div class="ws-path">${escapeHtml(w.path)}</div></div>` +
    `<span class="ws-lv ${w.permission_level}">${lvLabel(w.permission_level)}</span>` +
    `<button class="ws-del" data-del-ws="${w.id}">移除</button></div>`).join("");
  $$("[data-del-ws]", box).forEach((b) =>
    b.addEventListener("click", async () => {
      await api(`/api/settings/workspaces/${b.getAttribute("data-del-ws")}`, { method: "DELETE" });
      loadSettings();
    }));
}
function lvLabel(lv) {
  return lv === "read_only" ? "可讀" : lv === "output" ? "可產出" : "可整理";
}

function toast(id, msg, ok = true) {
  const el = $(id);
  if (!el) return;
  el.textContent = msg;
  el.className = "toast " + (ok ? "ok" : "bad");
  setTimeout(() => { el.textContent = ""; el.className = "toast"; }, 4000);
}

/* ---------- 動作分派 ---------- */
const actions = {
  "nav-home": () => nav("home"),
  "nav-settings": () => nav("settings"),
  "refresh-skills": () => loadLearnedSkills(),
  "search-skills": () => searchWebSkills(),
  "import-skill": () => importGithubSkill(),
  "send": () => sendMessage(),
  "attach": () => { const fi = $("#fileInput"); if (fi) fi.click(); },
  "check-updates": () => checkUpdates(),
  "voice-standby": (el) => setVoiceStandby(!voice.on),
  "save-nick": async () => {
    const name = $("#nick").value.trim() || "小言";
    await api("/api/settings/assistant-name", { method: "POST", body: JSON.stringify({ name }) });
    state.assistantName = name; applyName();
    toast("#nickToast", "已儲存名稱。");
  },
  "save-user-title": async () => {
    const title = $("#userTitle").value.trim();
    await api("/api/settings/user-title", { method: "POST", body: JSON.stringify({ title }) });
    toast("#userTitleToast", title ? `好的，之後我會稱呼你「${title}」。` : "好的，我不另外稱呼你。");
  },
  "save-ai-key": async () => {
    const provider = $("#aiProvider").value;
    const key = $("#aiKey").value.trim();
    if (!key) { toast("#aiToast", "請先貼上 API Key。", false); return; }
    const r = await api("/api/settings/ai-key", { method: "POST", body: JSON.stringify({ provider, key }) });
    $("#aiKey").value = "";
    if (r.ok) { toast("#aiToast", "已儲存 API Key。"); refreshAiPill(provider); }
    else toast("#aiToast", "儲存失敗，請確認服務商。", false);
  },
  "clear-ai-key": async () => {
    const provider = $("#aiProvider").value;   // act on the family shown in the UI
    await api("/api/settings/ai-key?provider=" + encodeURIComponent(provider), { method: "DELETE" });
    toast("#aiToast", "已清除這家的 API Key。"); refreshAiPill(provider);
  },
  "save-style-rules": async () => {
    const rules = $("#styleRules").value;
    const r = await api("/api/settings/style-rules", { method: "POST", body: JSON.stringify({ rules }) });
    toast("#styleRulesToast", r && r.ok ? "已儲存判斷守則。" : "儲存失敗。", !!(r && r.ok));
  },
  "test-ai": async () => {
    const provider = $("#aiProvider").value;   // test the family shown in the UI
    toast("#aiToast", "測試中…");
    const r = await api("/api/settings/ai-key/test",
      { method: "POST", body: JSON.stringify({ provider }) });
    toast("#aiToast", r.ok ? `連線成功（${r.model || ""}）`
      : `連線失敗：${r.message || r.hint || ""}`, !!r.ok);
  },
  "use-common": async () => {
    const r = await api("/api/settings/workspaces/setup-common", { method: "POST" });
    toast("#wsToast", `已加入 ${r.added ?? 0} 個常用位置。`); loadSettings();
  },
  "toggle-advanced": () => $("#advanced").classList.toggle("hidden"),
  "add-range": async () => {
    const display_name = $("#wsName").value.trim();
    const path = $("#wsPath").value.trim();
    const permission_level = $("#wsLevel").value;
    if (!display_name || !path) { toast("#wsToast", "請填寫名稱與路徑。", false); return; }
    const r = await api("/api/settings/workspaces", {
      method: "POST", body: JSON.stringify({ display_name, path, permission_level }),
    });
    $("#wsName").value = ""; $("#wsPath").value = "";
    toast("#wsToast", r.warning || "已加入工作範圍。", !r.warning);
    loadSettings();
  },
  "open-room": async () => { await api("/api/open-room", { method: "POST" }); },
  "copy-room": async () => { await copyText(state._room || ""); toast("#wsToast", "已複製路徑。"); },
  "recheck": () => runDiagnostics(),
  "copy-diag": async () => { await copyText(state._diagText || ""); },
};

async function copyText(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (_) {
    const ta = document.createElement("textarea");
    ta.value = text; document.body.appendChild(ta); ta.select();
    try { document.execCommand("copy"); } catch (_) {}
    ta.remove();
  }
}

/* ---------- 檔案上傳：給小言讀取／存取 ---------- */
const pendingUploads = [];   // [{id,name,path,kind,size}] 待隨下一則訊息送出

function _fmtSize(n) {
  if (n < 1024) return n + " B";
  if (n < 1024 * 1024) return (n / 1024).toFixed(0) + " KB";
  return (n / 1024 / 1024).toFixed(1) + " MB";
}
function renderPending() {
  const box = $("#attachPending");
  if (!box) return;
  if (!pendingUploads.length) { box.hidden = true; box.innerHTML = ""; return; }
  box.hidden = false;
  box.innerHTML = pendingUploads.map((u, i) => {
    const icon = u.kind === "image" ? "🖼️" : (u.kind === "document" ? "📄" : "📎");
    return `<span class="attach-chip">${icon} ${escapeHtml(u.name)}` +
           `<span class="attach-size">${_fmtSize(u.size || 0)}</span>` +
           `<button class="attach-x" data-rm="${i}" title="移除">×</button></span>`;
  }).join("");
}
async function uploadFiles(files) {
  for (const f of files) {
    if (f.size > 30 * 1024 * 1024) { toast && toast("#voiceToast", `「${f.name}」超過 30MB，沒有上傳。`, false); continue; }
    const tmp = { id: "", name: f.name, path: "", kind: "file", size: f.size, uploading: true };
    pendingUploads.push(tmp); renderPending();
    try {
      const fd = new FormData();
      fd.append("file", f);
      fd.append("conversation_id", state.conversationId || "");
      const r = await fetch("/api/uploads", { method: "POST", body: fd });
      const j = await r.json();
      if (j && j.ok) { Object.assign(tmp, j, { uploading: false }); }
      else { pendingUploads.splice(pendingUploads.indexOf(tmp), 1); toast && toast("#voiceToast", `「${f.name}」上傳失敗。`, false); }
    } catch (_) {
      pendingUploads.splice(pendingUploads.indexOf(tmp), 1);
      toast && toast("#voiceToast", `「${f.name}」上傳失敗。`, false);
    }
    renderPending();
  }
}
// Build the attachment note appended to the SENT message (the agent reads the path via its
// file tools — uploads dir is in allowed_roots). Returns "" when nothing is pending.
function takePendingAttachmentNote() {
  const ready = pendingUploads.filter((u) => u.path && !u.uploading);
  if (!ready.length) return { note: "", names: [] };
  const lines = ready.map((u) => `- ${u.name}（${u.kind === "image" ? "圖片" : "檔案"}，路徑：${u.path}）`);
  const note = "\n\n（我上傳了以下檔案，請你用工具讀取／處理它們：\n" + lines.join("\n") + "）";
  const names = ready.map((u) => u.name);
  pendingUploads.length = 0; renderPending();
  return { note, names };
}

/* ---------- 事件綁定 ---------- */
document.addEventListener("click", (e) => {
  const rm = e.target.closest("[data-rm]");
  if (rm) { pendingUploads.splice(+rm.getAttribute("data-rm"), 1); renderPending(); return; }
  const du = e.target.closest("[data-dismiss-update]");
  if (du) { dismissUpdate(du.getAttribute("data-dismiss-update")); return; }
  const el = e.target.closest("[data-action]");
  if (el) { const fn = actions[el.getAttribute("data-action")]; if (fn) fn(); return; }
  const quick = e.target.closest("[data-quick]");
  if (quick) { $("#ask").value = quick.getAttribute("data-quick"); nav("home"); $("#ask").focus(); }
});

document.addEventListener("DOMContentLoaded", () => {
  const ta = $("#ask");
  if (ta) {
    ta.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); }
    });
    ta.addEventListener("input", () => {
      ta.style.height = "auto"; ta.style.height = Math.min(ta.scrollHeight, 140) + "px";
    });
  }
  const fi = $("#fileInput");
  if (fi) {
    fi.addEventListener("change", () => {
      if (fi.files && fi.files.length) uploadFiles(Array.from(fi.files));
      fi.value = "";   // allow re-selecting the same file
    });
  }
  // Files dragged onto the page are attached like the 📎 button's and go with the next
  // message (owner, 2026-11-09: 「把檔案拉到對話框就可以上傳」).
  document.addEventListener("dragover", (e) => {
    const types = Array.from((e.dataTransfer && e.dataTransfer.types) || []);
    if (types.includes("Files")) e.preventDefault();
  });
  document.addEventListener("drop", (e) => {
    const files = e.dataTransfer && e.dataTransfer.files;
    if (!files || !files.length) return;
    e.preventDefault();
    uploadFiles(Array.from(files));
  });
  const net = $("#netToggle");
  if (net) net.addEventListener("change", async () => {
    await api("/api/settings/net-enabled", { method: "POST", body: JSON.stringify({ enabled: net.checked }) });
    $("#netLabel").textContent = net.checked ? "開啟" : "關閉";
  });
  const bg = $("#bgBrowserToggle");
  if (bg) bg.addEventListener("change", async () => {
    await api("/api/settings/browser-mode", { method: "POST", body: JSON.stringify({ background: bg.checked }) });
    $("#bgBrowserLabel").textContent = bg.checked ? "背景" : "前台(真Chrome)";
  });
  // 切換服務商時，立即查「這家」是否已存 key 並更新狀態（每家獨立，不靠記憶體舊值）。
  const prov = $("#aiProvider");
  if (prov) prov.addEventListener("change", async () => {
    await api("/api/settings/ai-provider", {
      method: "POST",
      body: JSON.stringify({ provider: prov.value }),
    });
    refreshAiPill(prov.value);
  });
  // 開發者模式：?dev=1 開啟並記住、?dev=0 關閉；只有開發者看得到進階設定（dev-only）。
  try {
    const _p = new URLSearchParams(location.search);
    if (_p.get("dev") === "1") localStorage.setItem("xy_dev", "1");
    if (_p.get("dev") === "0") localStorage.removeItem("xy_dev");
    if (localStorage.getItem("xy_dev") === "1") document.body.classList.add("dev-mode");
  } catch (_) {}
  // 對話球的 🎤 以 ?voice=1 開啟本頁 → 一鍵進入常駐聆聽(喊名字喚醒);首次需允許麥克風。
  try {
    if (new URLSearchParams(location.search).get("voice") === "1") {
      setVoiceStatus("正在啟用語音…請允許麥克風");
      setTimeout(() => { try { setVoiceStandby(true); } catch (_) {} }, 700);
    }
  } catch (_) {}
  // 初始載入名稱
  api("/api/settings").then((s) => { state.assistantName = s.assistant_nickname || "小言"; applyName(); });

  // 語音設定初始化（§六）：讀取目前語音狀態，誠實顯示是否支援。
  state.voiceReply = true;
  const vReply = $("#voiceReply");
  if (vReply) vReply.addEventListener("change", () => {
    state.voiceReply = vReply.checked;
    api("/api/voice/runtime/configure", { method: "POST", body: JSON.stringify({ voice_reply: vReply.checked }) });
    if (vReply.checked) warmUpVoice();   // 開「語音回覆」就先預熱引擎，首句不必等模型載入
  });
  const vText = $("#voiceStatusText");
  api("/api/voice/runtime").then((v) => {
    state.voiceReply = !!(v.settings && v.settings.voice_reply);
    if (vReply) vReply.checked = state.voiceReply;
    if (state.voiceReply) warmUpVoice();   // 預設開啟時，載入頁面就背景預熱
    const supported = !!(window.SpeechRecognition || window.webkitSpeechRecognition);
    if (vText) vText.textContent = supported
      ? "這個瀏覽器支援語音輸入。"
      : "這個瀏覽器沒有可用的語音辨識，語音功能尚未啟用。";
    // 預設自動待命聆聽（語音預設開，不需手動開關）。瀏覽器會跳麥克風授權；授權後連續聆聽，
    // 只對喚醒詞「小言」反應。被瀏覽器擋(需手勢)→ 第一個點擊/按鍵再啟動；不支援→誠實不啟動。
    if (supported) setVoiceStandby(true).catch(() => { armGestureStart(); });
  }).catch(() => {});

  // 點一下語音狀態列 → 立即手動重啟聆聽（萬一還是死掉，不必等看門狗，自己點就救回）。
  const vStatus = $("#voiceStatus");
  if (vStatus) {
    vStatus.style.cursor = "pointer";
    vStatus.title = "點一下重新聆聽";
    vStatus.addEventListener("click", () => {
      if (!(window.SpeechRecognition || window.webkitSpeechRecognition)) return;
      voice.lastActivity = Date.now();
      setVoiceStatus("重新聆聽中…");
      if (voice.on) { _buildRecognizer(); }
      else { setVoiceStandby(true).catch(() => armGestureStart()); }
    });
  }
});
