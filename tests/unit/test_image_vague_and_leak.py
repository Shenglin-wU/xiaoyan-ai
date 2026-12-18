"""真機回報:「幫我製作圖片」沒說做什麼圖 → 應先問,不自作主張生通用圖;
且回覆不可外露內部提示詞(圖片需求：社群配圖 / 生成社群配圖…無浮水印)。"""
from __future__ import annotations

from app.agent import router


def test_vague_image_request_asks(monkeypatch):
    called = {"gen": False}

    def _no_gen(*a, **k):
        called["gen"] = True
        return {"artifact_id": "x", "prompt": "p"}

    monkeypatch.setattr(router.image_assets, "create_social_image", _no_gen)
    env = router.handle_chat("幫我製作圖片", conversation_id="t_img_vague")
    assert env["meta"]["reason"] == "image_topic_needed"
    assert "什麼" in env["friendly_message"]           # 反問要做什麼圖
    assert called["gen"] is False                       # 沒有真的去生圖
    assert "artifacts" not in (env.get("context_update") or {})


def test_concrete_image_request_generates_without_prompt_leak(monkeypatch):
    monkeypatch.setattr(router.image_assets, "create_social_image",
                        lambda *a, **k: {"artifact_id": "art_1",
                                         "prompt": "生成社群配圖（現代乾淨、無浮水印）",
                                         "local_path": "x.png"})
    env = router.handle_chat("幫我做一張貓咪在海邊的圖", conversation_id="t_img_real")
    assert env["meta"]["reason"] == "local_image_generation"
    fm = env["friendly_message"]
    # 內部提示詞不可出現在給使用者的訊息裡
    assert "生成社群配圖" not in fm and "無浮水印" not in fm and "圖片需求" not in fm
    assert "content_block" not in env                    # 不再把提示詞塞進卡片
    assert env["meta"].get("image_prompt")               # 提示詞留在 meta(查看執行過程)
