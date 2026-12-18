"""cutout_engine_status / cutout_engine_install: the AI background-removal model
(app/media/ai_cutout.py). Installing downloads it once, in the background, after the
owner says yes."""

from __future__ import annotations

from app.media import ai_cutout
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_STATES = {"installed": "AI 去背已經裝好了：人像、髮絲、複雜背景都能去背。",
           "not_installed": "還沒裝 AI 去背：現在只能去掉單一顏色的背景。",
           "failed": "上次安裝 AI 去背沒有成功"}


def _status(payload: dict) -> ToolResult:
    st = ai_cutout.status()
    state = st.get("state") or ("installed" if ai_cutout.installed() else "not_installed")
    if state == "downloading":
        text = f"AI 去背模型下載中：{st.get('done_mb', 0)} / {st.get('total_mb', ai_cutout.MODEL_MB)} MB。"
    else:
        text = _STATES.get(state, state) + (f"（{st.get('reason')}）" if state == "failed" and st.get("reason") else "")
    return results.ok(text, {"state": state, **st}, verified=True)


def _install(payload: dict) -> ToolResult:
    if ai_cutout.installed():
        return results.ok(_STATES["installed"], {"state": "installed"}, verified=True)
    started = ai_cutout.install_in_background()
    return results.ok((f"開始在背景下載 AI 去背模型（約 {ai_cutout.MODEL_MB} MB），裝好之後照片、"
                       "人像、商品都能 AI 去背；可以問我「AI 去背裝好了嗎」。")
                      if started else "AI 去背模型已經在下載了。",
                      {"state": "downloading", "started": started}, executed=True, verified=started)


register(ToolSpec(
    name="cutout_engine_status", capability_category="system",
    description="AI 去背引擎（人像、髮絲、複雜背景）裝了沒、下載到哪裡。",
    parameters_schema={"type": "object", "properties": {}},
    handler=_status, capability=ai_cutout.runtime_ok, payload_mapper=lambda a: {},
    risk_level="low", state=STABLE, has_integration_test=True, domain="media",
))

register(ToolSpec(
    name="cutout_engine_install", capability_category="system",
    description=(f"在背景下載並安裝 AI 去背模型（ISNet，約 {ai_cutout.MODEL_MB} MB，來源 {ai_cutout.SOURCE}）："
                 "裝好後 remove_background 能去掉人像、商品照的複雜背景，不只單色背景。"
                 "只在使用者想要時用；會先請使用者確認。"),
    parameters_schema={"type": "object", "properties": {}},
    handler=_install, capability=ai_cutout.runtime_ok, payload_mapper=lambda a: {},
    risk_level="medium", state=STABLE, has_integration_test=True, domain="media",
))
