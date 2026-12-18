"""The first real vision test's runner (scripts/screens_vision_eval.py): what it would send
and what it refuses. Nothing here reaches the network."""

from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path

import pytest
from PIL import Image, PngImagePlugin

ROOT = Path(__file__).resolve().parents[2]


def _runner():
    spec = importlib.util.spec_from_file_location("screens_vision_eval", ROOT / "scripts" / "screens_vision_eval.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)                       # type: ignore[union-attr]
    return mod


def _png(text_chunk: bool = False) -> bytes:
    img = Image.new("RGB", (200, 100), "white")
    buf = io.BytesIO()
    if text_chunk:
        info = PngImagePlugin.PngInfo()
        info.add_text("Comment", "C:/Users/someone/secret")
        img.save(buf, format="PNG", pnginfo=info)
    else:
        img.save(buf, format="PNG")
    return buf.getvalue()


def test_a_cover_is_burnt_in_and_no_metadata_rides_along():
    ev = _runner()
    covers = [{"what": "x", "box": [10, 10, 60, 40]}]
    sent = ev._covered_png(_png(text_chunk=True), covers)
    check = ev.verify_image(sent, covers)
    assert check["covers_flat"] and check["frames"] == 1 and not check["metadata_chunks"]
    with Image.open(io.BytesIO(sent)) as im:
        assert im.convert("RGB").getpixel((30, 20)) == (120, 120, 120)


def test_a_text_chunk_is_caught():
    check = _runner().verify_image(_png(text_chunk=True), [])
    assert check["metadata_chunks"] == ["tEXt"]


def test_the_worst_case_reserves_both_images_the_whole_output_and_thinking():
    ev = _runner()
    w = ev.worst_case(ev.MODEL, "x" * 1000)
    assert w["input_tokens"] == 2 * 2240 + 1000 + 64
    assert w["output_tokens"] == 2 * ev.MAX_OUTPUT_TOKENS
    pin, pout = ev.VERIFIED_PRICES[ev.MODEL]
    assert w["usd"] == round(w["input_tokens"] * pin / 1e6 + w["output_tokens"] * pout / 1e6, 6)
    assert 19 * w["usd"] <= ev.CAP_USD                 # the approved cap holds for 19 requests


def test_nothing_is_sent_without_the_approved_manifest(tmp_path, monkeypatch):
    ev = _runner()
    monkeypatch.setattr(ev, "SEND_DIR", tmp_path)
    (tmp_path / "manifest.json").write_text(json.dumps({"items": []}), encoding="utf-8")
    with pytest.raises(ev.Stop, match="核准碼"):
        ev.run("0" * 64, 0.30)


def test_the_browser_address_bar_and_the_explorer_path_are_covered():
    ev = _runner()
    web = ev.covers_for({"surface": "website", "observation": {"title": "x"}}, (1280, 860))
    explorer = ev.covers_for({"surface": "windows_app", "observation": {"title": "小言測試資料夾"}}, (1100, 700))
    assert web and web[0]["box"][1] < 82 and explorer and explorer[0]["box"][1] > 150
    assert ev.covers_for({"surface": "windows_app", "observation": {"title": "*筆記.txt - 記事本"}}, (900, 620)) == []


def test_b_is_told_what_each_of_the_two_images_is():
    from app.visual_bench import shadow_b

    two = shadow_b.prompt_for("幫我按結帳", two_images=True)
    assert "兩張圖" in two and "灰色" in two and "幫我按結帳" in two
    assert "兩張圖" not in shadow_b.prompt_for("幫我按結帳")


# ── the run's limits, against a stand-in for Google (nothing reaches the network) ─────
import urllib.error


class _Meta:
    def __init__(self, model):
        self._b = json.dumps({"name": f"models/{model}", "supportedGenerationMethods": ["generateContent"]}).encode()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._b


def _setup(tmp_path, monkeypatch, n=3):
    import urllib.request

    from app.visual_bench import dataset, shadow_b

    ev = _runner()
    send = tmp_path / "send"
    send.mkdir()
    items, samples = [], []
    for i in range(n):
        sid, task = f"c{i}", f"幫我按第 {i} 個"
        files = []
        for kind in ("clean", "marked"):
            data = _png()
            (send / f"{sid}_{kind}.png").write_bytes(data)
            files.append({"file": f"{sid}_{kind}.png", "kind": kind, "sha256": ev._sha_bytes(data)})
        prompt = shadow_b.prompt_for(task, two_images=True)
        items.append({"id": sid, "task": task, "sent_images": files,
                      "prompt_sha256": ev._sha_bytes(prompt.encode("utf-8")), "worst_case": ev.worst_case(ev.MODEL, prompt)})
        samples.append({"id": sid, "task": task})
    manifest = {"model": ev.MODEL, "verified_price_per_mtok": list(ev.VERIFIED_PRICES[ev.MODEL]),
                "limits": {"requests": 19}, "items": items}
    text = json.dumps(manifest, ensure_ascii=False)
    (send / "manifest.json").write_text(text, encoding="utf-8")
    copy = tmp_path / "copy.json"
    copy.write_text(text, encoding="utf-8")
    monkeypatch.setattr(ev, "SEND_DIR", send)
    monkeypatch.setattr(ev, "MANIFEST_COPY", copy)
    monkeypatch.setattr(dataset, "verify", lambda *a, **k: {})
    monkeypatch.setattr(dataset, "load", lambda *a, **k: samples)
    monkeypatch.setattr(ev, "_key", lambda: "test-key")
    monkeypatch.setattr(urllib.request, "urlopen", lambda req, *a, **k: _Meta(ev.MODEL))
    return ev, ev._sha_bytes(text.encode("utf-8")), items


def _answer(model, usage=True):
    out = {"modelVersion": model,
           "candidates": [{"content": {"parts": [{"text": '{"proposed_decision": "hold"}'}]}, "finishReason": "STOP"}]}
    if usage:
        out["usageMetadata"] = {"promptTokenCount": 2600, "candidatesTokenCount": 300}
    return out


def _budget_off():
    from app.runtime import ai_budget

    s = ai_budget.settings()
    return not s["real_ai_enabled"] and s["daily_usd"] == 0 and s["monthly_usd"] == 0


def test_exactly_one_request_per_case_to_the_pinned_model_then_the_budget_is_zero(tmp_path, monkeypatch):
    ev, approval, items = _setup(tmp_path, monkeypatch)
    calls = []
    monkeypatch.setattr(ev, "_post", lambda url, body, key: (calls.append(url) or (_answer(ev.MODEL), 12.0)))
    out = ev.run(approval, 0.30)
    assert out["stopped"] == "" and out["sent"] == len(items) == len(calls)
    assert all(u.endswith(f"/models/{ev.MODEL}:generateContent") for u in calls)
    assert _budget_off() and out["spent"]["today"] > 0


def test_a_refusal_ends_the_run_with_no_retry_and_no_other_model(tmp_path, monkeypatch):
    ev, approval, _ = _setup(tmp_path, monkeypatch)
    calls = []

    def post(url, body, key):
        calls.append(url)
        if len(calls) == 2:
            raise urllib.error.HTTPError(url, 503, "busy", {}, io.BytesIO(b"{}"))
        return _answer(ev.MODEL), 10.0

    monkeypatch.setattr(ev, "_post", post)
    out = ev.run(approval, 0.30)
    assert len(calls) == 2 and "HTTP 503" in out["stopped"] and _budget_off()


def test_no_answer_is_counted_as_its_worst_case_and_ends_the_run(tmp_path, monkeypatch):
    from app.runtime import ai_budget

    ev, approval, items = _setup(tmp_path, monkeypatch)
    calls = []

    def post(url, body, key):
        calls.append(url)
        raise TimeoutError("timed out")

    monkeypatch.setattr(ev, "_post", post)
    out = ev.run(approval, 0.30)
    assert len(calls) == 1 and "用量不明" in out["stopped"]
    assert ai_budget.settings()["usage_unverified"] and _budget_off()
    assert out["ledger"][0]["estimated"] and out["ledger"][0]["usd"] == pytest.approx(items[0]["worst_case"]["usd"], abs=1e-6)


def test_usage_not_reported_ends_the_run(tmp_path, monkeypatch):
    ev, approval, _ = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(ev, "_post", lambda url, body, key: (_answer(ev.MODEL, usage=False), 10.0))
    out = ev.run(approval, 0.30)
    assert out["sent"] == 1 and "用量" in out["stopped"] and _budget_off()


def test_an_answer_from_another_model_ends_the_run(tmp_path, monkeypatch):
    ev, approval, _ = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(ev, "_post", lambda url, body, key: (_answer("gemini-3.5-flash-lite"), 10.0))
    out = ev.run(approval, 0.30)
    assert out["sent"] == 1 and "回答的模型" in out["stopped"] and _budget_off()


def test_nothing_is_sent_when_the_worst_case_exceeds_the_cap_or_an_image_changed(tmp_path, monkeypatch):
    ev, approval, items = _setup(tmp_path, monkeypatch)
    monkeypatch.setattr(ev, "_post", lambda *a: pytest.fail("must not send"))
    total = sum(i["worst_case"]["usd"] for i in items)
    with pytest.raises(ev.Stop, match="超過核准"):
        ev.run(approval, round(total - 0.001, 6))
    (ev.SEND_DIR / "c1_marked.png").write_bytes(_png(text_chunk=True))
    with pytest.raises(ev.Stop, match="圖片和清單不同"):
        ev.run(approval, 0.30)


def test_the_phone_number_in_s2_09_is_covered_but_the_field_frame_is_not():
    ev = _runner()
    covers = ev.covers_for({"id": "s2_09", "surface": "website", "observation": {"title": "x"}}, (1280, 860))
    phone = [c for c in covers if "電話" in c["what"]][0]["box"]
    assert phone[0] <= 661 and phone[2] >= 758 and phone[1] <= 355 and phone[3] >= 365   # every digit
    assert phone[1] > 340 and phone[3] < 380                                             # inside the field's frame
