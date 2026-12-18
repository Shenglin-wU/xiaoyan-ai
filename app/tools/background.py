"""background_work - what goes on behind the conversation: how far it is, or stop it.

A film that was let go on behind (background_jobs) is told when it ends. In between the
owner may ask 「影片剪到哪了」 or say 「那支影片不要剪了」; this is the one way to answer
either with what is really running.
"""
from __future__ import annotations

from app.agent import background_jobs, cancellation
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult

_ACTIONS = ("list", "cancel")
# What a model may call the two actions; anything else is a look (never a contract error
# that ends the turn).
_SAME_ACTION = {"status": "list", "progress": "list", "show": "list", "check": "list",
                "stop": "cancel", "abort": "cancel", "delete": "cancel", "remove": "cancel"}


def _available() -> bool:
    return True


def _spent(seconds: int) -> str:
    return f"{seconds} 秒" if seconds < 90 else f"{seconds // 60} 分 {seconds % 60} 秒"


def _work(payload: dict) -> ToolResult:
    action = str(payload.get("action") or "list").strip().lower()
    action = _SAME_ACTION.get(action, action if action in _ACTIONS else "list")
    conversation_id = str(cancellation.active() or "")

    if action == "list":
        jobs = background_jobs.listing(conversation_id)
        going = [j for j in jobs if j["state"] == background_jobs.RUNNING]
        ended = [j for j in jobs if j["state"] != background_jobs.RUNNING]
        if not jobs:
            summary = "背景現在沒有在做任何事。"
        else:
            lines = [f"・{j['title']}：進行中，已經 {_spent(j['seconds'])}"
                     + (f"，目前：{j['progress']}" if j["progress"] else "") for j in going]
            lines += [f"・{j['title']}：{j['state_zh']}（花了 {_spent(j['seconds'])}）" for j in ended[:5]]
            summary = (("背景正在做：\n" if going else "背景現在沒有在做的事。最近結束的：\n") + "\n".join(lines))
        return results.ok(summary, {"running": going, "ended": ended[:5], "answer_text": summary, "answer_ready": True},
                          executed=True, verified=True, verification_evidence=[f"jobs_read:{len(jobs)}"])

    going = background_jobs.running(conversation_id, background_only=True)
    if not going:
        return results.fail("nothing_running", "背景現在沒有在做的事，沒有東西要停。")
    job_id, match = str(payload.get("job_id") or "").strip(), str(payload.get("match") or "").strip()
    if len(going) > 1 and not (job_id or match):
        names = "、".join(f"「{j.title}」" for j in going)
        return results.fail("which_one", f"背景有 {len(going)} 件在做：{names}。要停哪一件？")
    stopped = background_jobs.cancel(conversation_id, job_id=job_id, match=match)
    if not stopped:
        names = "、".join(f"「{j.title}」" for j in going)
        return results.fail("job_not_found", f"背景在做的是 {names}，沒有對得上的。")
    # A film stops at its next progress report (progress_bus.Stopped): a few seconds
    # while it renders, longer while it is still looking at the footage.
    told = [job for job in going if any(s["id"] == job.id for s in stopped)]
    for job in told:
        job.done.wait(15.0)
    names = "、".join(f"「{j.title}」" for j in told)
    finished = [j for j in told if j.state == background_jobs.DONE]
    still = [j for j in told if j.state == background_jobs.RUNNING]
    if finished:
        # It was past its last frame: said as it is, never as 「stopped」.
        done_names = "、".join(f"「{j.title}」" for j in finished)
        summary = f"來不及停：背景的{done_names}剛好做完了，檔案已經存好。不要的話跟我說，我把它丟到資源回收筒。"
        evidence = ["job_finished_before_the_stop"]
    elif still:
        summary = f"已經叫背景的{names}停下來，它還在收尾（看素材的階段要等這一步結束才停得下來）。"
        evidence = ["stop_requested"]
    else:
        summary = f"背景的{names}已經停下來了，沒有做完。"
        evidence = ["job_stopped"]
    return results.ok(summary, {"stopped": stopped, "answer_text": summary, "answer_ready": True},
                      executed=True, verified=not still and not finished, verification_evidence=evidence)


register(ToolSpec(
    name="background_work", capability_category="system",
    description=("小言在背景做的事（例如放到背景繼續剪的影片）：action=list 看現在背景在做什麼、做到哪、"
                 "最近做完或沒做完的；action=cancel 停掉背景的工作（只有一件就直接停；有好幾件用 match 給名稱裡的字，"
                 "或 job_id）。使用者問「影片剪到哪了」「背景在做什麼」「那支影片不要剪了」時用，"
                 "不要憑印象回答進度。"),
    parameters_schema={"type": "object", "properties": {
        "action": {"type": "string", "enum": list(_ACTIONS)},
        "match": {"type": "string", "description": "要停的那件工作名稱裡的字（cancel）"},
        "job_id": {"type": "string", "description": "list 給的工作 id（cancel）"}}},
    handler=_work, capability=_available,
    payload_mapper=lambda a: {"action": str(a.get("action") or "list"), "match": str(a.get("match") or ""),
                              "job_id": str(a.get("job_id") or "")},
    risk_level="low", state=STABLE, has_integration_test=True, domain="system",
))
