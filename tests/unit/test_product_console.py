from fastapi.testclient import TestClient

from app.main import app
from app.product import store


def test_product_overview_and_marketplace_contract():
    data = store.overview()
    assert data["account"]["role"] == "owner"
    assert data["subscription"]["plan"] in {"free", "pro", "team", "enterprise"}
    assert data["remote"]["mode"] == "one_owner_to_one_pc"

    listings = store.marketplace_list()
    ids = [x["skill_id"] for x in listings]
    assert "social_publisher" in ids
    assert "daily_briefing" in ids


def test_product_pairing_keeps_secret_hash_only_in_status():
    pairing = store.create_pairing("iPhone")
    assert len(pairing["pairing_code"]) == 6
    activated = store.activate_pairing(pairing["pairing_code"])
    assert activated["ok"] is True
    assert activated["device"]["status"] == "active"
    remote = store.remote_status()
    assert "pairing_code_hash" not in str(remote)
    assert any(x["device_name"] == "iPhone" for x in remote["active_devices"])


def test_product_update_notice_and_subscription():
    sub = store.set_subscription(plan="pro", status="trialing", billing_provider="test")
    assert sub["plan"] == "pro"
    assert sub["status"] == "trialing"
    notice = store.publish_update_notice(version="9.9.9", title="測試更新", notes="hello")
    assert notice["version"] == "9.9.9"
    status = store.update_status()
    assert any(x["version"] == "9.9.9" for x in status["available"])


def test_product_api_and_pages_smoke():
    client = TestClient(app)
    for path in [
        "/console",
        "/mobile",
        "/static/console.css",
        "/static/console.js",
        "/static/mobile.js",
        "/api/product/overview",
        "/api/product/marketplace",
    ]:
        res = client.get(path)
        assert res.status_code == 200, path

    res = client.post("/api/product/remote/pairing", json={"device_name": "Android"})
    assert res.status_code == 200
    code = res.json()["pairing"]["pairing_code"]
    assert len(code) == 6
    res = client.post("/api/product/remote/activate", json={"code": code})
    assert res.status_code == 200
    assert res.json()["ok"] is True
