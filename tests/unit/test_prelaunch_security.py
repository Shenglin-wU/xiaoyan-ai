"""上線前安全審查修正的回歸測試:
- 工具結果不把本機路徑送 LLM
- learn_from_url 擋私網/loopback(SSRF)
- 本機控制端點對非 loopback 來源回 403,mobile/健康/靜態放行
"""
from __future__ import annotations

import json

from app.tools import results


def test_local_path_never_sent_to_llm():
    for key in ("local_path", "path", "file_path", "screenshot_path"):
        r = results.ok("ok", {key: "C:/Users/example/private/x", "name": "x", "mime_type": "image/png"})
        d = json.loads(r.content_for_llm())
        assert key not in (d.get("data") or {}), key
        assert (d.get("data") or {}).get("name") == "x"     # 非路徑欄位保留


def test_get_text_raises_on_private_host():
    from app.skills import web_discovery as wd
    for bad in ("http://127.0.0.1/x", "http://169.254.169.254/latest", "http://10.0.0.5/"):
        try:
            wd._get_text(bad)
            assert False, f"應該擋掉 {bad}"
        except ValueError as e:
            assert "blocked_host" in str(e)


def test_local_control_guard_blocks_non_loopback():
    from fastapi.testclient import TestClient

    from app.main import app
    c = TestClient(app, base_url="http://127.0.0.1:8800",
                   client=("192.168.1.77", 50123))
    for path in ("/api/settings", "/api/runtime/status", "/api/memory",
                 "/api/routines", "/api/skills", "/api/ext/token"):
        response = c.get(path)
        assert response.status_code == 403, path
        assert response.json()["error"] == "local_only", path


def test_remote_mobile_gateway_remains_reachable():
    from fastapi.testclient import TestClient

    from app.main import app
    c = TestClient(app, base_url="http://192.168.1.10:8800",
                   client=("192.168.1.77", 50123))
    response = c.get("/api/mobile/status")
    assert response.status_code == 200
    assert response.json()["ok"] is True


def test_local_control_rejects_dns_rebinding_host():
    from fastapi.testclient import TestClient

    from app.main import app
    c = TestClient(app, base_url="http://attacker.example",
                   client=("127.0.0.1", 50123))
    response = c.get("/api/settings")
    assert response.status_code == 403
    assert response.json()["error"] == "invalid_local_host"


def test_local_control_rejects_cross_site_state_change():
    from fastapi.testclient import TestClient

    from app.main import app
    c = TestClient(app, base_url="http://127.0.0.1:8800",
                   client=("127.0.0.1", 50123))
    response = c.post("/api/runtime/pause",
                      headers={"Origin": "https://attacker.example"})
    assert response.status_code == 403
    assert response.json()["error"] == "cross_site_request_blocked"


def test_official_site_origin_can_use_local_control_api():
    from fastapi.testclient import TestClient

    from app.main import app
    c = TestClient(app, base_url="http://127.0.0.1:8800",
                   client=("127.0.0.1", 50123))
    response = c.post("/api/cache/clear",
                      headers={"Origin": "https://twfzai.com"})
    assert response.status_code == 200
