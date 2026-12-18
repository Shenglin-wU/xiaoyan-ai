from app import RELEASE_VERSION
from app.agent import product_update_intent, product_version_intent


def test_product_version_is_read_from_public_release_constant():
    env = product_version_intent.answer("小言版本號是多少？")
    assert env is not None
    assert RELEASE_VERSION in env["friendly_message"]
    assert "2.6.2" not in env["friendly_message"]
    assert env["meta"]["tool_loop"] is False


def test_other_software_version_is_not_claimed():
    assert product_version_intent.answer("Windows 版本是多少？") is None
    assert product_version_intent.answer("幫我更新版本") is None


def test_bare_update_requires_an_object():
    env = product_update_intent.answer("更新")
    assert env is not None
    assert env["meta"]["product_update_action"] == "clarify"
    assert "更新什麼" in env["friendly_message"]


def test_explicit_xiaoyan_update_is_deterministic():
    env = product_update_intent.answer("更新小言")
    assert env is not None
    assert env["meta"]["product_update_action"] == "install"
    assert env["meta"]["tool_loop"] is False


def test_other_update_targets_are_not_hijacked():
    for text in ("更新實價登錄資料", "更新房市報告", "更新 Windows", "更新 Chrome"):
        assert product_update_intent.answer(text) is None
