"""手機遙控中繼 — 桌面端輪詢客戶端(在對話球程序內執行)。

架構(outbound polling,家用 NAT/防火牆內可通,不開任何入站 port):
  官網佇列(手機下的指令) → 桌面 pull(帶桌面 token) → 走本機大腦 /api/chat(source=remote)
  → push 結果(+小檔案)回官網 → 手機在「我的電腦」看到結果。

安全:遠端指令一律以 source="remote" 進大腦 → 高風險(發布/刪除/付款)一律被擋、要本人到電腦前確認
(router 的 remote_high_risk 閘)。桌面 token 只放 Authorization header;官網永不收到本機路徑
(結果只回文字/檔名/base64 小檔)。

核心 _cycle(pull_fn, exec_fn, push_fn) 是純邏輯、可離線測;網路 I/O 由注入的 callable 提供。
"""

from __future__ import annotations

import base64
import json
import socket
import ssl
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Callable, Optional

POLL_INTERVAL_S = 5.0
# The phone's own conversation. Sharing the desktop's 「orb」 meant every chat turn
# from one advanced the other's cancellation generation, so a phone request stopped
# the task running on the desktop (and the other way round).
REMOTE_CONVERSATION_ID = "orb-remote"
_MAX_TRANSCRIPT_ITEMS = 20
_MAX_PUSH_FILE_BYTES = 4 * 1024 * 1024      # 只回小檔(截圖/表格);大檔留在電腦,官網顯示「檔案在電腦上」


def _log(msg: str) -> None:
    try:
        from app.logging_setup import get_logger
        get_logger("app.orb.relay").info(msg)
    except Exception:  # noqa: BLE001
        pass


def _retry_delay(failures: int) -> float:
    """Bounded exponential retry so an unavailable relay does not busy-poll."""
    return min(60.0, POLL_INTERVAL_S * (2 ** max(0, min(int(failures), 5) - 1)))


def _error_detail(error: BaseException) -> str:
    """Return a privacy-safe transport category without URL, token or body."""
    if isinstance(error, urllib.error.HTTPError):
        return f"http_{error.code}"
    reason = error.reason if isinstance(error, urllib.error.URLError) else error
    if isinstance(reason, (TimeoutError, socket.timeout)):
        return "timeout"
    if isinstance(reason, ssl.SSLCertVerificationError) or (
            isinstance(reason, ssl.SSLError) and "CERTIFICATE_VERIFY_FAILED" in str(reason)):
        return "certificate"
    if isinstance(reason, socket.gaierror):
        return "dns"
    if isinstance(reason, ConnectionRefusedError):
        return "connection_refused"
    return type(reason).__name__.lower()


def _reply_text(env: dict) -> str:
    return (env.get("display_text") or env.get("friendly_message") or "").strip()


def _artifact_files(env: dict, *, fetch: Callable[[str], Optional[dict]]) -> list[dict]:
    """把產出的小檔(截圖/表格)轉成可 push 的 base64(只帶小檔)。fetch 由呼叫端注入
    (真實環境:向本機大腦要 artifact bytes)。回 [{name, mime, data_b64}]。"""
    out = []
    for a in (env.get("artifacts") or [])[:3]:
        f = None
        try:
            f = fetch(a.get("artifact_id") or a.get("id") or "")
        except Exception:  # noqa: BLE001
            f = None
        if not f or not f.get("data"):
            continue
        data = f["data"]
        if len(data) > _MAX_PUSH_FILE_BYTES:
            continue
        out.append({"name": f.get("name") or a.get("name") or "檔案",
                    "mime": f.get("mime") or a.get("mime_type") or "application/octet-stream",
                    "data_b64": base64.b64encode(data).decode("ascii")})
    return out


def _transcript_entries(history: list, *, conversation_id: str) -> list[dict]:
    """Convert local /api/chat/history rows into relay-safe transcript rows.

    This carries only visible user/assistant text, not browser state, cookies,
    credentials, or file contents. The website relay de-duplicates by local_key.
    """
    out = []
    cid = (conversation_id or "orb").strip() or "orb"
    for m in (history or [])[-_MAX_TRANSCRIPT_ITEMS:]:
        role = (m.get("role") or "").strip()
        text = (m.get("content") or m.get("text") or "").strip()
        mid = m.get("id")
        if role not in ("user", "assistant") or not text or mid is None:
            continue
        out.append({
            "local_key": f"{cid}:{mid}",
            "role": role,
            "text": text,
            "created_at": m.get("created_at") or "",
        })
    return out


def _cycle(pull_fn: Callable[[], list], exec_fn: Callable[[str, str], dict],
           push_fn: Callable[[list], None], *,
           fetch_artifact: Callable[[str], Optional[dict]] = lambda _i: None,
           conversation_id: str | Callable[[dict], str] | None = None) -> int:
    """一次輪詢:pull 指令 → 逐一走大腦(source=remote) → push 結果。回處理筆數。純邏輯、可測。"""
    cmds = pull_fn() or []
    if not cmds:
        return 0
    results = []
    for cmd in cmds:
        cid = cmd.get("id")
        text = (cmd.get("text") or "").strip()
        if not text:
            continue
        try:
            if callable(conversation_id):
                conv = conversation_id(cmd)
            elif conversation_id:
                conv = conversation_id
            else:
                conv = f"remote-{cid}"
            env = exec_fn(text, conv)     # 走本機大腦 /api/chat source=remote
            ok = str(env.get("status", "")) not in ("失敗", "failed", "error")
            results.append({"command_id": cid, "ok": ok, "text": _reply_text(env),
                            "blocks": env.get("content_blocks") or [],
                            "files": _artifact_files(env, fetch=fetch_artifact)})
        except Exception as e:  # noqa: BLE001 — 單一指令失敗不影響其他
            results.append({"command_id": cid, "ok": False,
                            "text": f"這個遠端指令沒能完成（{type(e).__name__}）。"})
    if results:
        push_fn(results)
    return len(results)


class RelayClient:
    """對話球內的中繼輪詢器。登入官網 + 開啟遙控後才跑;失敗安靜退避,絕不弄死球。"""

    def __init__(self, *, site: str, brain: str = "http://127.0.0.1:8800",
                 get_token: Callable[[], str], enabled: Callable[[], bool],
                 conversation_id: str = "orb",
                 remote_conversation_id: str = REMOTE_CONVERSATION_ID):
        self.site = site.rstrip("/")
        self.brain = brain.rstrip("/")
        self.get_token = get_token
        self.enabled = enabled
        # conversation_id: the desktop conversation mirrored to the phone (read only).
        # remote_conversation_id: where the phone's commands run - never the desktop's.
        self.conversation_id = conversation_id or "orb"
        remote = (remote_conversation_id or REMOTE_CONVERSATION_ID).strip()
        self.remote_conversation_id = (REMOTE_CONVERSATION_ID
                                       if remote == self.conversation_id else remote)
        self._run = False
        self._thread: Optional[threading.Thread] = None

    # --- injected I/O (real network) ---
    def _pull(self) -> list:
        tok = self.get_token()
        if not tok:
            return []
        req = urllib.request.Request(self.site + "/api/relay/pull", data=b"{}",
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer " + tok}, method="POST")
        with urllib.request.urlopen(req, timeout=12) as r:
            d = json.loads(r.read().decode("utf-8"))
        return d.get("commands") or []

    def _exec(self, text: str, conv: str) -> dict:
        body = json.dumps({"message": text, "conversation_id": conv, "source": "remote",
                           "client_mode": "remote_relay"}).encode()
        req = urllib.request.Request(self.brain + "/api/chat", data=body,
                                     headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.loads(r.read().decode("utf-8"))

    def _fetch_artifact(self, artifact_id: str) -> Optional[dict]:
        # 向本機大腦要 artifact 的預覽/下載;失敗回 None(官網就顯示「檔案在電腦上」)。
        if not artifact_id:
            return None
        try:
            with urllib.request.urlopen(self.brain + f"/api/artifacts/{artifact_id}", timeout=8) as r:
                meta = json.loads(r.read().decode("utf-8"))
            art = meta.get("artifact") if isinstance(meta, dict) else {}
            if not isinstance(art, dict):
                return None
            dl = art.get("download_url") or ""
            if not dl:
                return None
            url = dl if dl.startswith("http") else self.brain + dl
            with urllib.request.urlopen(url, timeout=20) as r:
                data = r.read()
            return {"name": art.get("name") or "檔案", "mime": art.get("mime_type") or "", "data": data}
        except Exception:  # noqa: BLE001
            return None

    def _post_payload(self, payload: dict) -> None:
        tok = self.get_token()
        if not tok:
            return
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(self.site + "/api/relay/push", data=body,
                                     headers={"Content-Type": "application/json",
                                              "Authorization": "Bearer " + tok}, method="POST")
        with urllib.request.urlopen(req, timeout=30) as r:
            r.read()

    def _push(self, results: list) -> None:
        self._post_payload({"results": results})

    def _fetch_transcript(self) -> list[dict]:
        try:
            q = urllib.parse.urlencode({
                "conversation_id": self.conversation_id,
                "limit": _MAX_TRANSCRIPT_ITEMS,
                "include_ids": "true",
            })
            with urllib.request.urlopen(self.brain + "/api/chat/history?" + q, timeout=8) as r:
                d = json.loads(r.read().decode("utf-8"))
            return _transcript_entries(d.get("messages") or [],
                                       conversation_id=d.get("conversation_id") or self.conversation_id)
        except Exception:  # noqa: BLE001
            return []

    def _push_transcript(self) -> int:
        rows = self._fetch_transcript()
        if not rows:
            return 0
        self._post_payload({"transcript": rows})
        return len(rows)

    # --- loop ---
    def start(self) -> None:
        if self._run:
            return
        self._run = True
        self._thread = threading.Thread(target=self._loop, name="orb-relay", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._run = False

    def _loop(self) -> None:
        fails = 0
        while self._run:
            try:
                if self.enabled() and self.get_token():
                    n = _cycle(self._pull, self._exec, self._push,
                               fetch_artifact=self._fetch_artifact,
                               conversation_id=self.remote_conversation_id)
                    if n:
                        self._push_transcript()
                        _log(f"relay handled {n} remote command(s)")
                    fails = 0
            except Exception as e:  # noqa: BLE001 — 網路/官網暫時性錯誤:退避重試,不弄死
                fails += 1
                _log(f"relay cycle error ({fails}): {_error_detail(e)}")
            time.sleep(POLL_INTERVAL_S if not fails else _retry_delay(fails))
