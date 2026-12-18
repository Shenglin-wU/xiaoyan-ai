"""offline_voice_status / offline_voice_install: the natural voice that works without
network (app/voice/tts/sherpa_melo.py). Installing downloads its model once, in the
background, after the owner says yes."""

from __future__ import annotations

from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult
from app.voice.tts import sherpa_melo


def _available() -> bool:
    import importlib.util

    return importlib.util.find_spec("sherpa_onnx") is not None


_STATES = {"installed": "離線語音已經裝好了：沒有網路時也會用自然的聲音回話。",
           "not_installed": "還沒裝離線語音：沒有網路時會改用 Windows 內建的聲音（比較生硬）。",
           "unpacking": "離線語音下載好了，正在解開。",
           "failed": "上次安裝離線語音沒有成功"}


def _status(payload: dict) -> ToolResult:
    st = sherpa_melo.status()
    state = st.get("state") or ("installed" if sherpa_melo.installed() else "not_installed")
    if state == "downloading":
        text = f"離線語音下載中：{st.get('done_mb', 0)} / {st.get('total_mb', sherpa_melo.MODEL_MB)} MB。"
    else:
        text = _STATES.get(state, state) + (f"（{st.get('reason')}）" if state == "failed" and st.get("reason") else "")
    return results.ok(text, {"state": state, **st}, verified=True)


def _install(payload: dict) -> ToolResult:
    if sherpa_melo.installed():
        return results.ok(_STATES["installed"], {"state": "installed"}, verified=True)
    started = sherpa_melo.install_in_background()
    return results.ok(("開始在背景下載離線語音模型（約 " + str(sherpa_melo.MODEL_MB) + " MB），"
                       "裝好之後沒網路也能用自然的聲音；可以問我「離線語音裝好了嗎」。")
                      if started else "離線語音已經在下載了。",
                      {"state": "downloading", "started": started}, executed=True, verified=started)


register(ToolSpec(
    name="offline_voice_status", capability_category="system",
    description="離線語音（沒網路也能用的自然聲音）裝了沒、下載到哪裡。",
    parameters_schema={"type": "object", "properties": {}},
    handler=_status, capability=_available, payload_mapper=lambda a: {},
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))

register(ToolSpec(
    name="offline_voice_install", capability_category="system",
    description=(f"在背景下載並安裝離線語音模型（MeloTTS 中英，約 {sherpa_melo.MODEL_MB} MB，來源 "
                 f"{sherpa_melo.SOURCE}）：裝好後網路語音不能用時，改用這個自然的聲音，而不是 Windows 生硬的聲音。"
                 "只在使用者想要時用；會先請使用者確認。"),
    parameters_schema={"type": "object", "properties": {}},
    handler=_install, capability=_available, payload_mapper=lambda a: {},
    risk_level="medium", state=STABLE, has_integration_test=True, domain="system",
))
