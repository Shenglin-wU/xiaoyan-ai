"""Named flows over HTTP, so the owner can SEE what 小言 has learned to do.

Flows were chat-only: they could be taught, run and deleted by talking, and there
was no way to look at the list. Now that 小言 drafts the steps itself, a flow the
owner cannot see is a thing running on their computer that they did not read.

Reading is free. Running goes through the same runner a spoken 「跑X流程」 uses, so
every step still passes the safety gate; deleting is the owner's own call.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from app.flows import runner, store

api = APIRouter(prefix="/api")


class FlowNameRequest(BaseModel):
    name: str
    owner_confirmed: bool = False


@api.get("/flows")
def list_flows() -> dict:
    return {"ok": True, "flows": store.list_flows(include_disabled=True)}


@api.post("/flows/delete")
def delete_flow(req: FlowNameRequest) -> dict:
    """Deleting is the owner's call, and it says so: the same gate the skills API has.

    Nothing here is reachable from the internet, but a flow is work the owner built
    and a local page or another program should not be able to erase it in one
    unacknowledged request."""
    if not req.owner_confirmed:
        return {"ok": False, "reason": "owner_confirmation_required",
                "name": store.normalize_name(req.name)}
    return store.delete(req.name)


@api.post("/flows/run")
def run_flow(req: FlowNameRequest) -> dict:
    flow = store.find(req.name)
    if not flow:
        return {"ok": False, "reason": "flow_not_found",
                "name": store.normalize_name(req.name)}
    # The orb's own conversation, so a spoken 「停」 stops this run too - started from
    # a button it was previously unstoppable.
    report = runner.run(flow, owner_conversation_id="orb")
    return {"ok": report.get("outcome") == runner.COMPLETED, "name": flow["name"],
            "outcome": report.get("outcome"), "total_steps": report.get("total_steps"),
            "completed_steps": report.get("completed_steps") or [],
            "stopped_at": report.get("stopped_at") or {}}
