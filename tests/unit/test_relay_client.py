"""手機遙控中繼桌面客戶端:pull→大腦(source=remote)→push 的核心迴圈(離線,注入 I/O)。"""
from __future__ import annotations

import socket
import ssl
import urllib.error

from app.orb import relay_client as R


def test_cycle_pulls_executes_pushes():
    pulled = [{"id": 1, "text": "查台北天氣"}, {"id": 2, "text": "現在幾點"}]
    execed, pushed = [], []

    def pull(): return pulled
    def exec_(text, conv):
        execed.append((text, conv))
        return {"status": "已完成", "friendly_message": f"結果:{text}", "artifacts": []}
    def push(results): pushed.append(results)

    n = R._cycle(pull, exec_, push)
    assert n == 2
    assert execed == [("查台北天氣", "remote-1"), ("現在幾點", "remote-2")]  # conv 帶 remote 前綴
    assert len(pushed) == 1 and len(pushed[0]) == 2
    assert pushed[0][0]["command_id"] == 1 and pushed[0][0]["ok"] is True
    assert "台北" in pushed[0][0]["text"]


def test_cycle_empty_pull_no_push():
    pushed = []
    assert R._cycle(lambda: [], lambda t, c: {}, lambda r: pushed.append(r)) == 0
    assert pushed == []


def test_cycle_one_command_failure_isolated():
    def pull(): return [{"id": 1, "text": "好"}, {"id": 2, "text": "壞"}]
    def exec_(text, conv):
        if text == "壞":
            raise RuntimeError("boom")
        return {"status": "已完成", "friendly_message": "ok", "artifacts": []}
    pushed = []
    R._cycle(pull, exec_, lambda r: pushed.append(r))
    res = pushed[0]
    assert res[0]["ok"] is True and res[1]["ok"] is False   # 壞的那筆誠實標失敗,不影響好的


def test_exec_sends_source_remote(monkeypatch):
    # RelayClient._exec 必須帶 source=remote(高風險遠端擋閘的關鍵)
    captured = {}
    import urllib.request

    class _R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return b'{"status":"done","friendly_message":"ok"}'

    def fake_urlopen(req, timeout=0):
        import json
        captured["body"] = json.loads(req.data.decode())
        return _R()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    c = R.RelayClient(site="http://s", get_token=lambda: "t", enabled=lambda: True)
    c._exec("發文到臉書", "remote-9")
    assert captured["body"]["source"] == "remote"
    assert captured["body"]["conversation_id"] == "remote-9"


def test_retry_delay_is_exponential_and_capped():
    assert [R._retry_delay(n) for n in range(1, 8)] == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0, 60.0]


def test_error_detail_is_safe_and_actionable():
    assert R._error_detail(urllib.error.URLError(socket.timeout())) == "timeout"
    assert R._error_detail(urllib.error.URLError(socket.gaierror())) == "dns"
    assert R._error_detail(urllib.error.URLError(ConnectionRefusedError())) == "connection_refused"
    cert = ssl.SSLCertVerificationError(1, "CERTIFICATE_VERIFY_FAILED")
    assert R._error_detail(urllib.error.URLError(cert)) == "certificate"
    http = urllib.error.HTTPError("https://secret.invalid/?token=hidden", 401, "", {}, None)
    assert R._error_detail(http) == "http_401"
