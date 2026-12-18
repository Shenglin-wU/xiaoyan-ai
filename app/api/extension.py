"""Companion extension API (開發指令 §二/§四) — localhost-only token endpoint +
WebSocket the user's Companion browser extension connects to.

Security: bound to 127.0.0.1, requires the session token, and the extension only
ever sends the authorized tab's operable structure (never cookies/passwords —
also filtered server-side).
"""

from __future__ import annotations

import asyncio
import uuid

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.browser import browser_companion_server as server
from app.logging_setup import get_logger

logger = get_logger("app.api.extension")
api = APIRouter(prefix="/api")

_LOCAL_HOSTS = {"127.0.0.1", "::1", "localhost", None}


@api.get("/ext/token")
def ext_token() -> dict:
    # Token is read by the locally-installed extension; localhost-scoped.
    return {"ok": True, "token": server.session_token()}


@api.get("/ext/status")
def ext_status() -> dict:
    return {"ok": True, **server.status()}


@api.websocket("/ext/ws")
async def ext_ws(ws: WebSocket) -> None:
    host = ws.client.host if ws.client else None
    if host not in _LOCAL_HOSTS:
        await ws.close(code=4403)
        return
    token = ws.query_params.get("token", "")
    if token != server.session_token():
        await ws.close(code=4401)
        return
    await ws.accept()
    conn_id = uuid.uuid4().hex[:12]
    server.on_connect(conn_id)

    async def _pump_outbound() -> None:
        loop = asyncio.get_event_loop()
        while True:
            msg = await loop.run_in_executor(None, server.pop_outbound, 0.4)
            if msg is not None:
                await ws.send_json(msg)

    pump = asyncio.create_task(_pump_outbound())
    try:
        while True:
            data = await ws.receive_json()
            server.deliver(data)
    except WebSocketDisconnect:
        pass
    except Exception as e:  # noqa: BLE001
        logger.info("ext ws closed: %s", e)
    finally:
        pump.cancel()
        server.on_disconnect(conn_id)
