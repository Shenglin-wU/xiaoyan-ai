"""One sentence to 小言 on the owner's own Facebook Page, through the ONE agent loop
(2026-12-13; the owner present and approving this run).

The model decides every step; this file supplies only what a harness may:
  * the sentence (the Page name comes from the command line, never from code);
  * the owner's own Chrome tab, which the owner puts in front - 小言 opens no window for
    the personal account (`work_window` is never asked: the sentence has no 「打開」), and the
    window is left as it is (no maximize);
  * no picture of the screen to any model (`runtime_router.no_picture_model`);
  * the model budget of the Notepad run (SpendGate: one pinned model, its official price, at
    most MAX_MODEL_CALLS requests, no resend, BUDGET_USD) and the network refused to anything
    but that model (Facebook is worked through Chrome's accessibility, not from Python);
  * a stop: the owner's own keyboard or mouse ends the run (the owner-input watch), and so does
    closing this window.
The workflow guard decides what may be pressed: never 「發佈」, 「繼續」 once and only because
the sentence asks for it.

    run --page <name> [--dir <run folder>]
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import autonomous_notepad_live as base  # noqa: E402

CONVERSATION = "page-composer-loop-live"
MAX_MODEL_CALLS = 20
BUDGET_USD = 0.50
SESSION_LIMIT_S = 420
FRONT_WAIT_S = 180


def sentence(page: str, publish: bool = False) -> str:
    if publish:
        return (f"幫我在粉專「{page}」寫一篇介紹小言 AI 的短貼文（三到四行），放進發文框，"
                "按到發佈前一步，問過我之後再幫我按發佈。")
    return (f"幫我在粉專「{page}」寫一篇介紹小言 AI 的短貼文（三到四行），放進發文框，"
            "幫我按到發佈前一步，發佈我自己按。")


# Only the owner answers, typed in this window (never a script or an agent).
YES_WORDS = ("好", "確認", "發", "可以")


def _ask_the_owner(summary: str) -> str:
    print("\n" + "=" * 60, flush=True)
    print("小言要先問你：", flush=True)
    print(summary or "（沒有讀到問題內容）", flush=True)
    print("要發佈就打「好」再按 Enter；打其他字或直接 Enter 就不發。", flush=True)
    try:
        said = input("> ").strip()
    except EOFError:
        said = ""
    return said


def _held_keys() -> set:
    import ctypes

    get = ctypes.windll.user32.GetAsyncKeyState
    return {vk for vk in range(8, 255) if get(vk) & 0x8000}


def _wait_until_no_key_is_held(before: set, limit_s: float = 5.0) -> None:
    """The Enter that answered is still being let go when the watch starts again; its key-up
    stopped the 16:19 run (the owner's own yes cancelled the press). Wait until no key is
    down that was not already down before the question (this machine reads PageUp as held
    all the time), then a moment more."""
    end = time.monotonic() + limit_s
    while time.monotonic() < end and not _held_keys() <= before:
        time.sleep(0.05)
    time.sleep(0.5)


def _front_is_facebook() -> bool:
    from app.desktop.drivers import windows_uia as win

    try:
        w = win.get_foreground() or {}
    except Exception:  # noqa: BLE001
        return False
    title = str(w.get("title") or "").lower()
    proc = str(w.get("process_name") or "").lower()
    return "facebook" in title and proc in ("chrome.exe", "msedge.exe", "brave.exe")


def run(page: str, run_dir: Path, publish: bool = False) -> int:
    run_dir.mkdir(parents=True, exist_ok=True)
    if (run_dir / "record.json").exists():
        print("這個資料夾已經跑過一次，不再重跑。", flush=True)
        return 2
    base._use_run_data(run_dir)
    import os

    os.environ["XIAOYAN_BROWSER_RUNTIME"] = "existing_uia"
    record: dict = {"started_at": time.strftime("%Y-%m-%d %H:%M:%S"), "events": [], "sentence_has_page_name": True}
    from app.db import database

    database.init_db()                         # a fresh data folder has no tables yet
    from app.agent import model_router, router
    from app.agent.providers import gemini as gemini_provider
    from app.agent.providers import retry as provider_retry
    from app.browser import runtime_router

    problem = base.pricing_problem(base._taiwan_date(), model_router.price_per_mtok(base.PINNED_MODEL))
    provider, why = router.select_provider()
    if not problem and (provider is None or not isinstance(provider, gemini_provider.GeminiAgentProvider)):
        problem = "no_gemini_brain:" + str(why)
    if problem:
        record["not_started"] = problem
        base._write(run_dir / "record.json", record)
        print("沒有開始：" + problem, flush=True)
        return 3
    base.pin_provider(provider, router, provider_retry)

    # A new console window takes the front when it opens, so the wait for the Page tab starts
    # only once the owner says so here (three runs ended unseen at 90 s while this window was
    # still in front).
    print("準備好了就在這裡按 Enter，然後在 3 分鐘內把 Chrome 切到你的粉專分頁"
          "（用粉專身分、發文框先關著），放在最前面。", flush=True)
    try:
        input("> ")
    except EOFError:
        pass
    print("好，等你把粉專分頁切到最前面…", flush=True)
    t = time.monotonic()
    while not _front_is_facebook():
        if time.monotonic() - t > FRONT_WAIT_S:
            record["not_started"] = "facebook_tab_not_in_front"
            base._write(run_dir / "record.json", record)
            print(f"{FRONT_WAIT_S} 秒內沒看到 Facebook 分頁在最前面，沒有開始。", flush=True)
            return 3
        time.sleep(0.5)
    print("看到了。3 秒後開始，之後請不要碰鍵盤和滑鼠（一碰就停）。", flush=True)
    time.sleep(3)

    def cancel() -> None:
        try:
            from app.agent import cancellation

            cancellation.request_cancel(CONVERSATION)
        except Exception:  # noqa: BLE001
            pass

    stop = {"why": ""}

    def halted(why: str) -> None:
        stop["why"] = stop["why"] or "model_accounting:" + why
        cancel()

    gate = base.SpendGate(base.PINNED_MODEL, base.PRICE_PER_MTOK, limit_usd=BUDGET_USD, max_calls=MAX_MODEL_CALLS,
                          time_limit_s=SESSION_LIMIT_S, on_halt=halted)
    base.install_network_gate(gate, record["events"])

    def owner_moved(what: str) -> None:
        stop["why"] = stop["why"] or "owner_input:" + what
        cancel()

    watch = base.OwnerInputWatch(owner_moved)
    if not watch.start():
        record["not_started"] = "owner_input_watch_unavailable:" + watch.failed
        base._write(run_dir / "record.json", record)
        return 3
    # A turn that stands still for 30 s writes every thread's stack (where it waits), so a
    # hang is named by the run itself (the 14:33 run sat 160 s before its first request).
    import faulthandler

    stacks = open(run_dir / "stacks.txt", "w", encoding="utf-8")
    faulthandler.dump_traceback_later(30, repeat=True, file=stacks)
    t0 = time.monotonic()
    envelope, error = {}, ""
    try:
        with runtime_router.no_picture_model(), runtime_router.keep_window_as_is():
            envelope = router.handle_chat(sentence(page, publish), CONVERSATION) or {}
    except Exception as exc:  # noqa: BLE001 - recorded, never retried
        error = f"{type(exc).__name__}: {exc}"
    finally:
        watch.stop()
    first = envelope
    asked = (envelope.get("confirmation") or {}) if isinstance(envelope.get("confirmation"), dict) else {}
    record["question"] = {"asked": bool(asked), "summary": str(asked.get("summary") or envelope.get("friendly_message") or "")[:600]}
    if publish and asked and not error and not stop["why"]:
        # What 小言 asked in its own reply (it carries the post typed in the box) and the
        # check's summary (who posts, which button).
        shown = str(envelope.get("friendly_message") or "").strip()
        summary = record["question"]["summary"]
        keys_before = _held_keys()
        said = _ask_the_owner(shown if summary in shown else (shown + "\n\n" + summary).strip())
        yes = said in YES_WORDS
        record["owner_answer"] = {"yes": yes, "typed_in_this_window": True}
        answer = "好" if yes else "不用了"
        _wait_until_no_key_is_held(keys_before)
        watch = base.OwnerInputWatch(owner_moved)
        watch.start()
        print("好，交給小言。請不要碰鍵盤和滑鼠。" if yes else "不發。", flush=True)
        try:
            with runtime_router.no_picture_model(), runtime_router.keep_window_as_is():
                envelope = router.handle_chat(answer, CONVERSATION) or {}
        except Exception as exc:  # noqa: BLE001
            error = f"{type(exc).__name__}: {exc}"
        finally:
            watch.stop()
        # A resumed turn's envelope already carries the steps before the question.
        later, earlier = list(envelope.get("steps") or []), list(first.get("steps") or [])
        if later[:len(earlier)] != earlier:
            later = earlier + later
        envelope = {**envelope, "steps": later}
    faulthandler.cancel_dump_traceback_later()
    stacks.close()
    elapsed = round(time.monotonic() - t0, 2)
    steps = [{"tool": s.get("tool"), "success": bool(s.get("success")), "verified": bool(s.get("verified")),
              "error_type": s.get("error_type") or "", "summary": str(s.get("summary") or "")[:300]}
             for s in (envelope.get("steps") or [])]
    known = [c for c in gate.calls if c.get("usage")]
    record.update(elapsed_s=elapsed, status=envelope.get("status"),
                  reply=str(envelope.get("friendly_message") or "")[:1500], steps=steps,
                  model_calls=len(gate.calls), cost_usd=round(gate.spent(), 6),
                  cost_from_responses_usd=round(sum(c["cost_usd"] for c in known), 6),
                  stopped=stop["why"], error=error,
                  pressed=[s["tool"] for s in steps if s["tool"] in ("browser_click", "browser_steps", "browser_press_key")],
                  publish_tool_ran=any(s["tool"] == "browser_commit_action" and s["success"] for s in steps))
    base._write(run_dir / "record.json", record)
    print(f"\n結束（{elapsed} 秒，模型 {len(gate.calls)} 次，約 US${gate.spent():.3f}）", flush=True)
    print("小言的回覆：\n" + record["reply"], flush=True)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["run"])
    ap.add_argument("--page", required=True)
    ap.add_argument("--publish", action="store_true", help="ask the owner, then press 發佈 on a yes")
    ap.add_argument("--dir", default=str(ROOT / "runtime" / ("live_page_loop_" + time.strftime("%Y%m%d_%H%M%S"))))
    a = ap.parse_args()
    return run(a.page, Path(a.dir), publish=a.publish)


if __name__ == "__main__":
    sys.exit(main())
