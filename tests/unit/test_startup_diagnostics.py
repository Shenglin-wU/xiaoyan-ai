from __future__ import annotations


def test_startup_diagnostics_returns_checks(monkeypatch, tmp_path):
    from app.runtime import startup_diagnostics as sd

    monkeypatch.setattr(sd.paths, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(sd.paths, "LOGS_PATH", tmp_path / "logs")
    monkeypatch.setattr(sd.paths, "ensure_dirs",
                        lambda: (tmp_path / "logs").mkdir(parents=True, exist_ok=True))
    monkeypatch.setattr(sd, "_importable", lambda mod: mod != "faster_whisper")

    out = sd.run()

    assert "checks" in out and out["checks"]
    names = {c["name"] for c in out["checks"]}
    assert "runtime_paths" in names
    assert "python" in names
    assert "module:edge_tts" in names
    assert out["summary"]


def test_runtime_diagnostics_endpoint(monkeypatch):
    from app.api import runtime

    monkeypatch.setattr("app.runtime.startup_diagnostics.run",
                        lambda: {"ok": True, "checks": [], "issues": [], "summary": "ok"})

    out = runtime.runtime_diagnostics()

    assert out["ok"] is True
    assert out["diagnostics"]["ok"] is True


def test_provider_health_probe_does_not_block_startup(monkeypatch):
    import app.main as main

    started = []

    class _Thread:
        def __init__(self, *, target, name="", daemon=False):
            self.target = target
            self.name = name
            self.daemon = daemon

        def start(self):
            started.append({"name": self.name, "daemon": self.daemon})

    monkeypatch.setattr(main.threading, "Thread", _Thread)
    monkeypatch.setattr("app.providers.http_client_factory.info",
                        lambda: {"ssl_backend": "test"})

    def fail_if_called_on_startup(*_args, **_kwargs):
        raise AssertionError("provider_health.check must run only inside the background thread")

    monkeypatch.setattr("app.providers.provider_health.check", fail_if_called_on_startup)

    main._start_provider_health_probe()

    assert started == [{"name": "provider-health-probe", "daemon": True}]
