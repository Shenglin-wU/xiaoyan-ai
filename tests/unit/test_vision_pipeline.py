"""Vision pipeline: locator + verifier + observer + router orchestration
(開發指令 §二/§三/§四/§八/§九)."""

from app.browser import browser_action_verifier as bav
from app.browser import runtime_router as rr
from app.browser import vision_observer as vo
from app.browser import visual_element_locator as vel


# --- visual element locator (§三/§九) ---
def test_select_target_excludes_ads_shorts_dead_rejected():
    targets = [
        {"id": "a", "role": "ad", "confidence": 0.99, "bounds": [0, 0, 10, 10]},
        {"id": "s", "role": "shorts_result", "confidence": 0.9, "bounds": [0, 0, 10, 10]},
        {"id": "d", "role": "video_result", "is_dead": True, "confidence": 0.9, "bounds": [0, 0, 10, 10]},
        {"id": "v1", "role": "video_result", "confidence": 0.8, "bounds": [10, 20, 30, 40]},
        {"id": "v2", "role": "video_result", "confidence": 0.95, "bounds": [0, 0, 10, 10]},
    ]
    pick = vel.select_target(targets, prefer_roles=("video_result",))
    assert pick["id"] == "v2"                       # best non-ad/shorts/dead video
    # reject v2 -> next is v1
    pick2 = vel.select_target(targets, prefer_roles=("video_result",), rejected_ids={"v2"})
    assert pick2["id"] == "v1"
    assert vel.click_point({"bounds": [10, 20, 30, 40]}) == (20, 30)


def test_rejected_targets_accumulate():
    r = vel.RejectedTargets()
    r.reject("x"); r.reject("y")
    assert r.ids == {"x", "y"}


# --- action verifier (§四.9-10) ---
def test_dead_video_detected():
    assert bav.is_dead_video({"page_text": "無法播放這部直播影片的錄影存檔"}) is True
    assert bav.is_dead_video({"page_text": "正常播放中"}) is False


def test_media_playing_evidence():
    assert bav.verify_media_playing({"time_before": 0, "time_after": 3})["playing"] is True
    assert bav.verify_media_playing({"play_button_is_pause": True})["playing"] is True
    assert bav.verify_media_playing({})["playing"] is False


def test_classify_click_dead_then_next():
    v = bav.classify_click_result({}, {"page_text": "影片無法使用"}, goal="play_media")
    assert v["result"] == "dead_video" and v["action"] == "reject_and_pick_next"
    v2 = bav.classify_click_result({}, {"player_state": "playing"}, goal="play_media")
    assert v2["result"] == "ok"


# --- vision observer parsing (pure) + honest availability ---
def test_parse_vision_json():
    text = ('亂碼前綴 {"page_type":"youtube_search_results","clickable_targets":'
            '[{"id":"visual:001","label":"第一首","role":"video_result","bounds":[1,2,3,4],'
            '"confidence":0.94,"is_ad":false,"visible":true}],'
            '"player_state":{"visible":false,"playing":false}} 後綴')
    p = vo.parse_vision_response(text)
    assert p["page_type"] == "youtube_search_results"
    assert p["clickable_targets"][0]["bounds"] == [1, 2, 3, 4]
    assert p["clickable_targets"][0]["confidence"] == 0.94


def test_parse_vision_own_profile_signal_is_strict_boolean():
    own = vo.parse_vision_response(
        '{"page_type":"facebook_profile","own_profile":true,'
        '"clickable_targets":[],"player_state":{}}'
    )
    uncertain = vo.parse_vision_response(
        '{"page_type":"facebook_profile","own_profile":"maybe",'
        '"clickable_targets":[],"player_state":{}}'
    )

    assert own["own_profile"] is True
    assert uncertain["own_profile"] is False


def test_observe_with_injected_vision_call(tmp_path):
    img = tmp_path / "shot.png"
    img.write_bytes(b"\x89PNG\r\n")
    fake = lambda b64, mime, prompt: ('{"page_type":"x","clickable_targets":'
                                      '[{"id":"v","role":"video_result","bounds":[0,0,2,2],'
                                      '"confidence":0.9}],"player_state":{"playing":false}}')
    obs = vo.observe(str(img), goal="play", vision_call=fake)
    assert obs["available"] is True and obs["clickable_targets"][0]["id"] == "v"


def test_observe_honest_when_no_vision_provider(monkeypatch, tmp_path):
    monkeypatch.setattr(vo, "available", lambda: {"available": False, "reason": "no_api_key"})
    obs = vo.observe(str(tmp_path / "none.png"), goal="x")
    assert obs["available"] is False and obs["clickable_targets"] == []


# --- router orchestration: UIA unavailable -> Vision (never "you click it") ---
def _setup_vision(monkeypatch, observe_result):
    monkeypatch.setenv("XIAOYAN_BROWSER_RUNTIME", "existing_uia")
    monkeypatch.setattr(rr.uia, "available", lambda: True)
    monkeypatch.setattr(rr, "_cdp_available", lambda: False)
    monkeypatch.setattr(rr, "_use_extension", lambda: False)
    monkeypatch.setattr(rr, "_active_task_id", lambda: "t1")
    monkeypatch.setattr(rr, "_ensure_normal_window", lambda: {"ok": True, "handle": "7"})
    import app.browser.browser_accessibility_reader as acc
    monkeypatch.setattr(acc, "read_page", lambda h: {"available": False, "reason": "page_not_exposed"})
    import app.browser.page_visual_observer as pvo
    monkeypatch.setattr(pvo, "observe", lambda goal="", handle="": observe_result)


def test_router_snapshot_uses_vision_when_uia_empty(monkeypatch):
    _setup_vision(monkeypatch, {"available": True, "page_type": "youtube_search_results",
                                "clickable_targets": [{"id": "v1", "role": "video_result",
                                                       "confidence": 0.9, "bounds": [0, 0, 4, 4]}],
                                "player_state": {"playing": False}, "capture": {}})
    r = rr.execute("snapshot", {"goal": "play music"})
    assert r["success"] is True and r["source"] == "vision"
    assert r["clickable_targets"][0]["id"] == "v1"


def test_no_random_click_when_no_target_or_low_confidence():
    # §五: Vision-fail / no target -> NO coordinate click (never guess).
    rr._OBS.update(task_id=None, revision=0, targets=[], capture={}, page_type="", player_state={})
    r = rr._click_target("7", {"target_id": "nope", "goal": "play_media"})
    assert r["success"] is False and r["error_type"] in ("no_target", "stale_element_ref")
    low = [{"id": "x", "role": "video_result", "confidence": 0.2, "visible": True, "bounds": [0, 0, 4, 4]}]
    assert vel.select_target(low, prefer_roles=("video_result",)) is None


def test_router_vision_unavailable_is_honest_not_you_click_it(monkeypatch):
    _setup_vision(monkeypatch, {"available": False, "reason": "no_api_key",
                                "clickable_targets": [], "player_state": {}})
    r = rr.execute("snapshot", {})
    assert r["success"] is False and r["error_type"] == "page_understanding_unavailable"
    assert "你可以自己點" not in r["error_message"] and "擴充套件" not in r["error_message"]


def test_vision_boxes_come_back_in_screenshot_pixels(tmp_path):
    """The model is asked for 0-1000 and the box is turned into the screenshot's own
    pixels: a canvas button at x 678-1018 of a 1696-wide shot came back 400-600 and
    the click landed beside it."""
    from PIL import Image

    img = tmp_path / "shot.png"
    Image.new("RGB", (1696, 1026), "white").save(img)
    fake = lambda b64, mime, prompt: ('{"page_type":"x","clickable_targets":'
                                      '[{"id":"v","role":"button","bounds":[400,500,600,620],'
                                      '"confidence":0.9}],"player_state":{}}')
    obs = vo.observe(str(img), goal="press", vision_call=fake)
    assert obs["clickable_targets"][0]["bounds"] == [678, 513, 1018, 636]
    assert "0 到 1000" in vo._VISION_PROMPT
