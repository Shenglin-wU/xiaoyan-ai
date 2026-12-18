from app.voice.stt import model_selection


def test_first_launch_microbenchmark_persists_selected_model(tmp_path, monkeypatch):
    profile = tmp_path / "profile.json"
    monkeypatch.setattr(model_selection, "_profile_path", lambda: profile)
    calls = []
    monkeypatch.setattr(model_selection, "run_microbenchmark", lambda: (
        calls.append(True) or {
            "benchmark": "whisper_inference_v1", "results": [],
            "selected_model": "small",
        }
    ))
    assert model_selection.select_whisper_model() == "small"
    assert model_selection.select_whisper_model() == "small"
    assert calls == [True]


def _bench(model, *, rtf, init_ms=1000.0, peak_memory_mb=900.0, ok=True):
    return {"model": model, "ok": ok, "rtf": rtf, "init_ms": init_ms,
            "peak_memory_mb": peak_memory_mb, "inference_ms": rtf * 2000.0}


def test_real_benchmark_prefers_small_on_normal_laptop(monkeypatch):
    calls = []
    values = {
        "base": _bench("base", rtf=0.30),
        "small": _bench("small", rtf=0.55),
    }
    monkeypatch.setattr(model_selection, "benchmark_model",
                        lambda model: calls.append(model) or values[model])

    result = model_selection.run_microbenchmark()

    assert result["benchmark"] == "whisper_inference_v1"
    assert result["selected_model"] == "small"
    assert calls == ["base", "small"]


def test_medium_is_evaluated_only_when_small_has_headroom(monkeypatch):
    calls = []
    values = {
        "base": _bench("base", rtf=0.25),
        "small": _bench("small", rtf=0.25, init_ms=5000.0, peak_memory_mb=1200.0),
        "medium": _bench("medium", rtf=0.70, init_ms=9000.0, peak_memory_mb=2400.0),
    }
    monkeypatch.setattr(model_selection, "benchmark_model",
                        lambda model: calls.append(model) or values[model])

    result = model_selection.run_microbenchmark()

    assert result["selected_model"] == "medium"
    assert calls == ["base", "small", "medium"]


def test_base_is_selected_when_small_misses_real_time_target(monkeypatch):
    values = {
        "base": _bench("base", rtf=0.60),
        "small": _bench("small", rtf=1.20),
    }
    monkeypatch.setattr(model_selection, "benchmark_model", lambda model: values[model])
    assert model_selection.run_microbenchmark()["selected_model"] == "base"


def test_warmup_status_records_installed_and_ready(tmp_path, monkeypatch):
    monkeypatch.setattr(model_selection, "_profile_path", lambda: tmp_path / "none.json")
    model_selection.mark_warmup(model="small", installed=True, warmed=True,
                                reason="ready", warmup_ms=321.4)
    status = model_selection.warmup_status()
    assert status["installed"] is True
    assert status["warmed"] is True
    assert status["warmup_ms"] == 321.4
