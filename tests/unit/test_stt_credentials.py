from app.voice.stt import credentials


class _Backend:
    def __init__(self):
        self.values = {}

    def get(self, name):
        return self.values.get(name, "")

    def save(self, name, value):
        self.values[name] = value

    def delete(self, name):
        self.values.pop(name, None)


def test_internal_byok_key_and_region_use_credential_manager(monkeypatch):
    backend = _Backend()
    monkeypatch.setenv("XIAOYAN_INTERNAL_STT_BYOK", "1")
    monkeypatch.setattr(credentials, "_backend", lambda: backend)

    credentials.save_key("internal-test-key")
    credentials.save_region("EastAsia")

    assert credentials.get_key() == "internal-test-key"
    assert credentials.get_region() == "eastasia"
    status = credentials.status()
    assert status["key_configured"] is True
    assert status["region_configured"] is True
    assert status["packaged_master_key"] is False

    credentials.delete_key()
    assert credentials.get_key() == ""
    assert credentials.get_region() == ""


def test_byok_is_refused_when_internal_mode_is_disabled(monkeypatch):
    monkeypatch.delenv("XIAOYAN_INTERNAL_STT_BYOK", raising=False)
    monkeypatch.setattr(credentials, "_backend", lambda: _Backend())

    try:
        credentials.save_key("must-not-save")
    except PermissionError as exc:
        assert str(exc) == "internal_byok_disabled"
    else:
        raise AssertionError("BYOK must stay disabled in commercial builds")
