"""語音速度、句子切分、口語改寫 (任務-FB §十, §十一, §十二, §十五 E)."""

from app.agent import interrupt_controller as ic
from app.voice import prosody, speech_chunker as ch, tts_manager
from app.voice import voice_settings as vs


# --- §十一: default rate 1.15–1.2, adjustable, clamped ---
def test_default_rate_in_band():
    assert 1.15 <= vs.RATE_DEFAULT <= 1.2
    assert vs.DEFAULTS["humor_style"] == "contextual_witty"


def test_rate_commands_adjust_and_clamp():
    assert vs.adjust_from_command("講快一點")["settings"]["speech_rate"] > vs.RATE_DEFAULT
    assert vs.adjust_from_command("慢一點")["settings"]["speech_rate"] < vs.RATE_DEFAULT
    assert vs.clamp_rate(99) == vs.RATE_MAX and vs.clamp_rate(0.0) == vs.RATE_MIN
    assert vs.adjust_from_command("正式一點")["settings"]["humor_style"] == "plain"
    assert vs.adjust_from_command("幽默一點")["settings"]["humor_style"] == "contextual_witty"
    assert vs.adjust_from_command("不要念文章")["settings"]["read_article_aloud"] is False
    assert vs.adjust_from_command("你好嗎")["changed"] == []  # nothing to change


def test_prosody_mapping():
    assert prosody.rate_to_sapi(1.0) == 0
    assert prosody.rate_to_sapi(vs.RATE_DEFAULT) == 2   # 1.18 → +2
    assert prosody.rate_to_sapi(0.85) < 0 and prosody.rate_to_sapi(1.35) > 0
    assert -10 <= prosody.rate_to_sapi(1.35) <= 10


# --- §十二: full-sentence chunking; never split URL / number ---
def test_chunk_basic_sentences():
    cks = ch.chunk("我幫你查好了。新青安還在研擬中。要我發嗎？")
    assert len(cks) == 3 and cks[0].endswith("。")


def test_chunk_does_not_break_url_or_number():
    t = "詳情看 https://mof.gov.tw/a,b,c 這裡。額度約1,234萬元喔。"
    cks = ch.chunk(t)
    assert any("https://mof.gov.tw/a,b,c" in c for c in cks)
    assert any("1,234" in c for c in cks)


def test_chunk_merges_short_fragments():
    cks = ch.chunk("好。我已經幫你把房地產的最新新聞整理成一篇貼文草稿了。")
    # the lone "好。" must not be its own 1-char chunk
    assert all(len(c) >= vs.RATE_MIN * 0 + 2 for c in cks)
    assert cks[0].startswith("好")


def test_chunk_empty():
    assert ch.chunk("") == [] and ch.chunk("   \n ") == []


def test_first_tts_chunk_is_aggressive_for_fast_ack():
    assert ch.LEAD_CHARS <= 8


# --- §十: TTS plan speaks the SHORT form, not the article / urls / sources ---
def test_tts_plan_strips_screen_only_and_uses_rate():
    display = ("好的，我幫你把房地產最新新聞整理好了。\n\n"
               "【草稿】這是很長的一篇文章內容……\n資料來源\n・中央社：https://cna.com.tw/x #房地產")
    p = tts_manager.plan(display, settings=None)
    assert "http" not in p["speakable_text"]
    assert "#房地產" not in p["speakable_text"]
    assert "資料來源" not in p["speakable_text"]
    assert p["rate"] == vs.RATE_DEFAULT and p["sapi_rate"] == 2
    assert isinstance(p["chunks"], list)


def test_tts_plan_brief_limits_sentences():
    long = "第一句話。第二句話。第三句話。第四句話。"
    p = tts_manager.plan(long, settings={"response_length": "brief"})
    # brief → at most 2 spoken sentences
    assert p["speakable_text"].count("。") <= 2


def test_tts_plan_verbatim_speaks_whole_reply_no_truncation():
    # 朗讀「全念」: the full read-aloud text must NOT be chopped back to 2–3 sentences.
    full = "".join(f"這是第{i}段新聞內容描述上海物業市場的變化。" for i in range(1, 10))  # 9 句
    p = tts_manager.plan(full, speakable_text=full, verbatim=True)
    assert p["speakable_text"] == full                      # whole reply, verbatim
    joined = "".join(p["chunks"])
    assert all(f"第{i}段" in joined for i in range(1, 10))    # every sentence in the clauses
    assert len(p["chunks"]) >= 9                             # clauses cover all 9, not 2


def test_tts_plan_non_verbatim_still_truncates():
    # legacy short speakable path unchanged (only the verbatim path is full).
    full = "".join(f"這是第{i}段內容說明。" for i in range(1, 10))
    p = tts_manager.plan(full, speakable_text=full)          # verbatim defaults False
    assert p["speakable_text"].count("。") <= 3
    assert len(p["speakable_text"]) < len(full)


def test_prewarm_runs_one_real_synth(monkeypatch):
    # cold-start prewarm must actually synthesize (not just load) — absorbs the ~18s JIT.
    calls = {}

    class _Prov:
        name = "windows_sapi"          # non-melotts → provider one-shot path
        def synthesize(self, text, **k):
            calls["text"] = text
            return {"bytes": 1234}

    monkeypatch.setattr("app.voice.select_tts", lambda: _Prov())
    r = tts_manager.prewarm()
    assert r["ok"] and r["provider"] == "windows_sapi" and calls["text"]


def test_prewarm_honest_noop_without_provider(monkeypatch):
    monkeypatch.setattr("app.voice.select_tts", lambda: None)
    r = tts_manager.prewarm()
    assert r["ok"] is False and r["reason"] == "no_tts_provider"


def test_diagnose_delegates_to_single_provider_registry(monkeypatch):
    monkeypatch.setattr(
        "app.voice.tts_provider_registry.status",
        lambda: {
            "providers": [{"provider": "melotts", "available": True}],
            "selected": "melotts",
            "priority": ["melotts", "windows_sapi"],
        },
    )

    result = tts_manager.diagnose()

    assert result["available"] is True
    assert result["selected"] == "melotts"
    assert result["reason"] == "ok"


def test_synthesize_queue_honest_without_provider():
    # No provider injected and (in CI) none available → honest, not fake success.
    class _NoProvider:
        pass

    out = tts_manager.synthesize_queue("你好。", provider=None)
    # Either a real provider exists (Windows) → available True, or honest False.
    assert "available" in out and "segments" in out
    if not out["available"]:
        assert out["reason"] == "no_tts_provider" and out["segments"] == []


# --- §十四: an interrupt stops speech (barge-in) ---
def test_interrupt_sets_stop_voice():
    out = ic.handle("conv-voice", "停")
    assert out["handled"] and out.get("stop_voice") is True
