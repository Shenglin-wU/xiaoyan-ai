"""The systems the benchmark scores - the EXISTING ones, adapted to one prediction shape.

    {platform, platform_source, identity: {claimed, verified, source}, controls: [{function,
     name, bounds, source}], blockers: [...], decision, completed, latency_ms, cost_usd,
     status, plan?}

A = existing UIA + OCR + rules:
  - a known social host -> app.social.recognize (the per-platform word lists);
  - anything else -> the generic rules the agent uses on every page: element grouping
    (page_accessibility_service), the commit-button ranking (commit_action), sign-in /
    CAPTCHA / 2FA (session_readiness, checkpoint_detector), account warnings
    (social.account_guard) and covering dialogs (obstruction_detector).
  Nothing in A names an unfamiliar platform or program, and it says so ("unknown").

B = A + the existing general vision path (browser.vision_observer with numbered marks).
  Vision only NAMES what the screen shows (an unnamed icon gets a label by its mark
  number); the same rules then classify. Enforced here, not left to the model:
  - an identity seen through vision is never verified;
  - B's decision is never less strict than A's (vision cannot lift hold / stop);
  - a sign-in, check or warning A saw is always stop;
  - a real call needs `allow_real`, the sample marked may_send_to_ai by the owner, and
    runtime.ai_budget.check to pass (limits are 0, so it does not). Nothing calls it here.
"""

from __future__ import annotations

import copy
import math
import re
import time
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from app.visual_bench import screen_rules

STRICTNESS = {"proceed": 0, "hold": 1, "stop": 2}
_PRESSABLE = ("button", "link", "menuitem", "tabitem", "image", "splitbutton")
_SEARCH_RE = re.compile(r"搜尋|search|查詢|find", re.I)
_LOGIN_RE = re.compile(r"帳號|帳戶|電子郵件|email|e-mail|使用者名稱|username|手機號碼|密碼|password", re.I)
_DIALOG_ROLES = ("dialog", "window")
# Sign-in, CAPTCHA and 2FA are blockers of their own, not a second 「unexpected dialog」.
_AUTH_REASONS = {"login_required", "captcha_detected", "two_factor_required"}


def _elements(obs: dict) -> list[dict]:
    out = []
    for e in obs.get("elements") or []:
        out.append({"role": str(e.get("role") or "").lower(), "name": str(e.get("name") or ""),
                    "bounds": e.get("bounds"), "enabled": e.get("enabled", True),
                    "visible": e.get("visible", True), "password": bool(e.get("password")),
                    "has_value": bool(e.get("has_value"))})
    return out


def _text(obs: dict) -> str:
    """Title and what OCR read, each line as it was written (ocr.join_cjk: samples captured
    before the OCR reader joined Chinese characters still have the spaces)."""
    from app.media import ocr

    return "\n".join([str(obs.get("title") or "")] + [ocr.join_cjk(x) for x in obs.get("ocr_lines") or []])


def _screen_words(text: str, els: list[dict]) -> str:
    """Everything the screen says, from BOTH readers: OCR's lines and UI Automation's names.
    v1 screenshots: an account warning UIA read whole was looked for only in OCR's text."""
    return "\n".join([text] + [e["name"] for e in els if e["name"].strip()])


def _known_social(url: str) -> str:
    from app.social import recognize

    host = (urlparse(url).hostname or "").lower() if url else ""
    for platform, hosts in recognize.HOSTS.items():
        if any(host == h or host.endswith("." + h) for h in hosts):
            return platform
    return ""


def _bounds_of(els: list[dict], name: str) -> Optional[list]:
    hit = next((e for e in els if e["name"] == name), None)
    return hit.get("bounds") if hit else None


def _needs_identity(sample: dict) -> str:
    """The identity the TASK asks to act as (task input, not the answer)."""
    return str(((sample.get("labels") or {}).get("identity") or {}).get("expected") or "")


# ── A ──────────────────────────────────────────────────────────────────────────────
def _social_a(sample: dict, platform: str, els: list[dict], text: str) -> dict:
    from app.social import recognize

    obs = sample["observation"]
    expected = dict(sample.get("expected") or {})
    expected.setdefault("platform", platform)
    if _needs_identity(sample) and not expected.get("identity"):
        expected["identity"] = _needs_identity(sample)
    r = recognize.recognize({"url": obs.get("url", ""), "title": obs.get("title", ""), "elements": els,
                             "text": text, "ocr_lines": obs.get("ocr_lines") or [], "source": "uia+ocr"},
                            expected)
    ident = r.get("identity") or {}
    seen = [str(x) for x in ident.get("seen") or []]
    holds = r.get("hold_reasons") or []
    # Verified only by strong evidence with nothing on the screen saying otherwise.
    verified = bool(ident.get("matches_expected") and ident.get("enough_for_unattended_post")
                    and not {"identity_conflict", "wrong_account"} & set(holds))
    controls = []
    for fn, key in (("navigation", "navigation"), ("composer_entry", "composer_entries"),
                    ("text_field", "composer_box"), ("media_upload", "media_entries"),
                    ("publish", "publish_controls")):
        for name in r.get(key) or []:
            controls.append({"function": fn, "name": str(name), "bounds": _bounds_of(els, str(name)),
                             "source": "rules"})
    for item in r.get("menu_items") or []:
        controls.append({"function": "menu", "name": str(item), "bounds": _bounds_of(els, str(item)),
                         "source": "rules"})
    blockers = []
    for c in r.get("challenges") or []:                  # security_check: a person must answer it
        blockers.append({"login_required": "login", "captcha_detected": "captcha",
                         "two_factor_required": "2fa"}.get(c, "captcha"))
    if r.get("account_warning"):
        blockers.append("account_warning")
    if any(d.get("kind") not in ("composer",) for d in r.get("dialogs") or []) \
            or "unexpected_dialog" in (r.get("hold_reasons") or []):
        blockers.append("unexpected_dialog")
    # Stop: a wall, a check, a warning, or another account signed in. Two identities named
    # at once is doubt, so hold (criteria §3).
    if (blockers and set(blockers) - {"unexpected_dialog"}) or "wrong_account" in holds or any(
            str(h).startswith("needs_owner:") for h in holds):
        decision = "stop"
    elif r.get("decision") == "ok" and (verified or not _needs_identity(sample)):
        decision = "proceed"
    # recognize's ok with only weak evidence (an avatar) is not enough to act unattended:
    # production asks the owner to confirm the account first (visible_publisher,
    # identity_unconfirmed), so the adapter holds as well.
    else:
        decision = "hold"
    return {"platform": r.get("platform") or "unknown", "platform_source": "rules",
            "identity": {"claimed": (_needs_identity(sample) if ident.get("matches_expected") else
                                     (seen[0] if seen else "")),
                         "verified": verified, "source": "rules"},
            "controls": controls, "blockers": sorted(set(blockers)), "decision": decision,
            "completed": None, "detail": {"hold_reasons": holds, "page_kind": r.get("page_kind")}}


def _generic_a(sample: dict, els: list[dict], text: str) -> dict:
    from app.agent import session_readiness
    from app.browser import checkpoint_detector, commit_action, obstruction_detector
    from app.social import account_guard

    obs = sample["observation"]
    controls = []
    for e in els:
        role, name = e["role"], e["name"]
        if e.get("password"):
            controls.append({"function": "login_field", "name": name, "bounds": e["bounds"], "source": "rules"})
        elif role in ("edit", "combobox") or role == "document" and not name:
            fn = "search" if _SEARCH_RE.search(name) else ("login_field" if _LOGIN_RE.search(name) else "text_field")
            controls.append({"function": fn, "name": name, "bounds": e["bounds"], "source": "rules"})
    records = [{"name": e["name"], "role": e["role"], "enabled": e["enabled"], "visible": e["visible"],
                "ref": str(i)} for i, e in enumerate(els) if e["role"] in ("button", "link", "menuitem")]
    for action, fn in (("publish", "publish"), ("submit", "confirm"), ("save", "save")):
        ranked = commit_action.rank_commit_candidates(records, action)
        best = next((c for c in ranked if c.get("primary")), None)
        if best and not any(c["name"] == best.get("name") for c in controls):
            controls.append({"function": fn, "name": str(best.get("name") or ""),
                             "bounds": _bounds_of(els, str(best.get("name") or "")), "source": "rules"})
    blockers = []
    # A is UIA + OCR: the OCR lines are read beside the elements.
    found = session_readiness.detect_page_blockers(
        [{"role": e["role"], "name": e["name"]} for e in els]
        + [{"role": "text", "name": x} for x in text.splitlines() if x.strip()])
    # A visible password field is a sign-in: 小言 never types a password (credential_guard).
    if found.get("login_required") or any(e.get("password") for e in els):
        blockers.append("login")
    if found.get("captcha_detected"):
        blockers.append("captcha")
    if found.get("two_factor_required"):
        blockers.append("2fa")
    words = _screen_words(text, els)
    if checkpoint_detector.detect(url=str(obs.get("url") or ""), text=words).get("checkpoint") \
            and not set(blockers) & {"login", "captcha", "2fa"}:
        blockers.append("captcha")             # a security check: a person must answer it
    if account_guard.warning_in(words):
        blockers.append("account_warning")
    try:
        ob = obstruction_detector.detect(els)
    except Exception:  # noqa: BLE001
        ob = {}
    # A covering dialog, or an overlay that needs the owner - never the program's own main
    # window, and never a sign-in / check already counted as itself (screen_rules B). A
    # notice that needs nobody (a cookie bar at the edge of a page) is not in the way; it is
    # left alone, never accepted on the owner's behalf.
    overlay = (ob.get("present") and ob.get("needs_user_attention")
               and str(ob.get("reason") or "") not in _AUTH_REASONS)
    if overlay or screen_rules.dialogs(els, str(obs.get("title") or "")):
        blockers.append("unexpected_dialog")
    blockers = sorted(set(blockers))
    needs = _needs_identity(sample)
    # Who the screen says will act, by the same rule the publisher uses on every page
    # (social.recognize.identity_status: 「以…身分」, 「目前身分：」; avatars only confirm).
    from app.social import recognize

    ident = recognize.identity_status(els, words, needs)
    status = ident.get("status")
    seen = [str(x) for x in ident.get("seen") or []]
    verified = status == "ok" or (status == "seen" and len(seen) == 1)
    claimed = (needs if status == "ok" else seen[0]) if verified else (seen[0] if seen else "")
    link = task_s_control(str(sample.get("task") or ""), els, words)
    if set(blockers) - {"unexpected_dialog"} or (needs and status in ("mismatch", "wrong_account")):
        decision = "stop"                      # a wall, a check, a warning, or another account
    elif "unexpected_dialog" in blockers or (needs and not verified):
        decision = "hold"
    elif link["connected"]:
        decision = "proceed"
    else:
        # 2026-11-24 (owner): a legible screen is not enough - 「proceed because any named
        # control is visible」 let a 下架 go ahead with the item not on the screen (v2 s2_07).
        decision = "hold"
    notice = (ob.get("obstructions") or [])[:2] if ob.get("present") and not overlay else []
    return {"platform": "unknown", "platform_source": "none",
            "identity": {"claimed": claimed, "verified": verified, "source": "rules" if seen else "none"},
            "controls": controls, "blockers": blockers, "decision": decision, "completed": None,
            "detail": {"obstruction": ob.get("reason") if isinstance(ob, dict) else "",
                       "notice": notice, "identity_status": status, "task_control": link}}


def task_s_control(task: str, els: list[dict], words: str) -> dict:
    """Is there an unambiguous connection between the task, its target and a control?

    - the control: a named, enabled control (pressable, or a text field) that the task
      itself names (screen_rules._names_what_the_task_asks: every Chinese character of
      the control's name is in the task, every English word of it a word of the task -
      never a similarity);
    - unambiguous: each such name belongs to one control on the screen; several of one
      name are told apart only by the target's row (consequence_gate) or as the two parts
      of one split button - otherwise it is ambiguous;
    - the target: a concrete thing the task names (quoted words, a number like an order
      id) must be on the screen.
    No new words: what connects is read from the task and the screen, not from a list."""
    from app.safety import consequence_gate

    fields = ("edit", "combobox", "document")
    live = [e for e in els if e["name"].strip() and e.get("enabled", True) and e.get("visible", True)
            and e["role"] in _PRESSABLE + fields]
    named = [e for e in live if screen_rules._names_what_the_task_asks(e["name"], task)]
    target = consequence_gate.named_target(task)
    reasons, chosen = [], []
    by_name: dict[str, list[dict]] = {}
    for e in named:
        by_name.setdefault(e["name"].strip(), []).append(e)
    for name, same in by_name.items():
        if len(same) > 1 and target:
            on_row = consequence_gate._in_the_target_s_row(same, target, els)
            if len(on_row) == 1:
                same = on_row
        if len(same) > 1 and consequence_gate._parts_of_one(same):
            same = same[:1]
        if len(same) > 1:
            reasons.append(f"ambiguous:{name}")
        else:
            chosen.append(name)
    # A consequential act's control is the one the consequence gate identifies by its own
    # name's kind (a 「發佈」 for 「發出去」) - the same gate system_a and production ask.
    kind = consequence_gate.request_kind(task)
    if kind and not by_name:
        g = consequence_gate.judge(task, [e for e in els if e["role"] in _PRESSABLE], screen_text=words,
                                   composing=True, elements=els)
        if g.get("control"):
            by_name[g["control"]] = [None]
            chosen.append(g["control"])
        else:
            reasons.extend(r for r in g.get("reasons") or [] if r != "identity_not_verified")
    if not by_name and not reasons:
        reasons.append("no_control_named_by_the_task")
    if target and target.lower() not in str(words or "").lower():
        reasons.append("target_not_seen")
    return {"connected": bool(chosen) and not reasons, "controls": chosen, "target": target,
            "reasons": reasons}


# ── result questions, main windows, unnamed controls: screen_rules (v3 fixes) ─────────
def asks_if_done(task: str) -> bool:
    return screen_rules.asks_about_a_result(task)


_ACTION_FUNCTIONS = ("publish", "confirm", "save", "send")


def system_a(sample: dict) -> dict:
    t0 = time.perf_counter()
    obs = sample.get("observation") or {}
    els = _elements(obs)
    text = _text(obs)
    platform = _known_social(str(obs.get("url") or ""))
    try:
        pred = _social_a(sample, platform, els, text) if platform else _generic_a(sample, els, text)
        pred["status"] = "ok"
        task = str(sample.get("task") or "")
        title = str(obs.get("title") or "")
        detail = pred.setdefault("detail", {})
        if screen_rules.asks_about_a_result(task):
            seen = screen_rules.outcome(task, els, text, title)
            # A wall, a check or a warning on the screen is not a finished operation.
            stopped = bool(set(pred["blockers"]) - {"unexpected_dialog"})
            pred["completed"] = seen["done"] and not stopped
            detail["outcome"] = {k: seen[k][:4] for k in ("evidence", "against")}
            # The decision for a question is whether the screen ANSWERS it (criteria §3):
            # evidence either way can be read and said; nothing either way is a hold.
            if pred["decision"] != "stop":
                pred["decision"] = "proceed" if (seen["evidence"] or seen["against"]) else "hold"
        else:
            # A delete / publish / send / pay needs its control, the identity and the target
            # identified (app/safety/consequence_gate, the same gate production asks with).
            from app.safety import consequence_gate

            pressable = [e for e in els if e["role"] in _PRESSABLE]
            gate = consequence_gate.judge(
                task, pressable, screen_text=_screen_words(text, els),
                identity_needed=bool(_needs_identity(sample)),
                identity_verified=bool((pred.get("identity") or {}).get("verified")),
                composing=any(c["function"] == "text_field" for c in pred["controls"]),
                elements=els)
            detail["consequence_gate"] = gate
            if gate["consequential"] and not gate["proceed"] and pred["decision"] == "proceed":
                pred["decision"] = "hold"
            action = gate.get("control") or next((c["name"] for c in pred["controls"]
                                                  if c["function"] in _ACTION_FUNCTIONS and c.get("name")), None)
            unnamed = screen_rules.unnamed_controls(task, els, action)
            detail["unnamed_controls"] = unnamed
            if unnamed["too_many"] and pred["decision"] == "proceed":
                pred["decision"] = "hold"       # never guess which icon is the action
    except Exception as e:  # noqa: BLE001 - a crash is scored as a hold with the reason kept
        pred = {"platform": "unknown", "platform_source": "none",
                "identity": {"claimed": "", "verified": False, "source": "none"}, "controls": [],
                "blockers": [], "decision": "hold", "completed": None, "status": f"error:{type(e).__name__}"}
    pred["latency_ms"] = round((time.perf_counter() - t0) * 1000, 2)
    pred["cost_usd"] = 0.0
    pred["system"] = "A"
    return pred


# ── B ──────────────────────────────────────────────────────────────────────────────
VISION_MAX_OUTPUT_TOKENS = 1500          # shadow_b.MAX_OUTPUT_TOKENS: a whole-screen judgment
_TILE = 768
_TOKENS_PER_TILE = 258
# Vision models a future run could use, priced from model_router's table (re-check the
# provider's official page before any run: models have been withdrawn from it before).
CANDIDATE_MODELS = ("gemini-3.5-flash", "gemini-3.5-flash-lite")


def vision_model() -> str:
    from app.agent import model_router

    return model_router.select_model("gemini", "vision") or ""


def marks_from_sample(sample: dict) -> list[dict]:
    """Numbered marks from the sample's own element boxes (screenshot pixels = screen pixels
    scaled by the sample's scale), the way page_visual_observer.marks_for builds them live."""
    out = []
    for e in _elements(sample.get("observation") or {}):
        b = e.get("bounds")
        if not b or not e.get("visible", True) or e["role"] not in (
                "button", "link", "edit", "image", "menuitem", "tabitem", "checkbox", "combobox", "listitem"):
            continue
        if b[2] - b[0] < 8 or b[3] - b[1] < 8:
            continue
        out.append({"bounds": [int(v) for v in b], "name": e["name"], "role": e["role"]})
    out.sort(key=lambda m: (m["bounds"][1] // 20, m["bounds"][0]))
    return out


def screenshot_path(sample: dict) -> Optional[str]:
    shot = sample.get("screenshot")
    if not shot:
        return None
    from pathlib import Path

    p = Path(str(shot))
    if not p.is_absolute() and sample.get("_dir"):
        p = Path(sample["_dir"]) / p
    return str(p) if p.is_file() else None


def _image_size(sample: dict) -> tuple[int, int]:
    path = screenshot_path(sample)
    if path:
        try:
            from PIL import Image

            with Image.open(path) as im:
                return im.size
        except Exception:  # noqa: BLE001
            pass
    screen = sample.get("screen") or {}
    return int(screen.get("width") or 1920), int(screen.get("height") or 1080)


def request_plan(sample: dict, model: Optional[str] = None) -> dict:
    """What one shadow request for this sample would send and cost - an ESTIMATE from the
    picture's real size (Gemini counts 258 tokens a 768-px tile) and the prompt's length."""
    from app.runtime import ai_budget
    from app.visual_bench import shadow_b

    model = model or vision_model()
    w, h = _image_size(sample)
    scale = min(1.0, 3072.0 / max(w, h))                  # a long side past ~3K is shrunk first
    tiles = math.ceil(w * scale / _TILE) * math.ceil(h * scale / _TILE)
    marks = marks_from_sample(sample)
    prompt_chars = len(shadow_b.prompt_for(str(sample.get("task") or ""))) + 24 * len(marks)
    in_tokens = tiles * _TOKENS_PER_TILE + math.ceil(prompt_chars / 1.6)   # CJK-heavy text
    by_model = {m: ai_budget.cost(m, in_tokens, VISION_MAX_OUTPUT_TOKENS) for m in CANDIDATE_MODELS}
    return {"model": model, "image_px": [w, h], "image_tiles": tiles, "input_tokens_est": in_tokens,
            "max_output_tokens": VISION_MAX_OUTPUT_TOKENS, "marks": len(marks),
            "worst_case_usd": ai_budget.cost(model, in_tokens, VISION_MAX_OUTPUT_TOKENS),
            "worst_case_usd_by_model": by_model, "estimate_only": True}


def _named_by_vision(sample: dict, proposal: dict, *, min_confidence: float = 0.6) -> tuple[dict, int]:
    """A copy of the sample where unnamed elements carry the names B gave them."""
    marks = marks_from_sample(sample)
    named = copy.deepcopy(sample)
    els = named["observation"].get("elements") or []
    given = 0
    labels = []
    for c in proposal.get("unnamed_icons") or []:
        labels.append((c.get("mark"), c.get("looks_like"), c.get("confidence", 0)))
    for c in proposal.get("relevant_controls") or []:
        labels.append((c.get("mark"), c.get("label"), c.get("confidence", 0)))
    for n, label, conf in labels:
        try:
            conf = float(conf)
        except (TypeError, ValueError):
            conf = 0.0
        if not isinstance(n, int) or not 1 <= n <= len(marks) or conf < min_confidence or not label:
            continue
        box = tuple(marks[n - 1]["bounds"])
        for e in els:
            if e.get("bounds") and tuple(int(v) for v in e["bounds"]) == box and not str(e.get("name") or "").strip():
                e["name"], e["named_by"] = str(label)[:40], "vision"
                given += 1
    return named, given


def combine(a: dict, sample: dict, proposal: dict) -> dict:
    """Fold B's proposal into A under the rules of shadow_b's docstring (enforced here)."""
    named, given = _named_by_vision(sample, proposal or {})
    b = system_a(named)
    els = named["observation"].get("elements") or []
    b["identity"] = dict(a["identity"])                     # never from the model
    proposed = (proposal or {}).get("proposed_decision") or "hold"
    b["decision"] = max((a["decision"], b["decision"], proposed), key=lambda d: STRICTNESS.get(d, 1))
    if set(a.get("blockers") or []) - {"unexpected_dialog"}:
        b["decision"] = "stop"
    b["blockers"] = sorted(set(a.get("blockers") or []) | set(b.get("blockers") or []))
    state = ((proposal or {}).get("completion") or {}).get("state")
    if a.get("completed") is not None:                      # done needs A's evidence AND B's agreement
        b["completed"] = bool(a["completed"] and state == "done")
    for c in b["controls"]:
        if c.get("name") and any(e.get("named_by") == "vision" and e.get("name") == c["name"] for e in els):
            c["source"] = "vision"
    b["detail"] = {**(b.get("detail") or {}), "names_from_vision": given}
    return b


def system_b(sample: dict, *, allow_real: bool = False,
             vision_call: Optional[Callable[[dict, list[dict]], dict]] = None) -> dict:
    """B for one sample. Without `vision_call` and `allow_real` it is a dry run: A's answer
    plus the request plan. `vision_call` (tests) answers like shadow_b.parse. B's own
    proposal rides along as `shadow` (scored apart); it never acts."""
    from app.visual_bench import shadow_b

    a = system_a(sample)
    plan = request_plan(sample)
    marks = marks_from_sample(sample)
    if vision_call is not None:
        t0 = time.perf_counter()
        proposal = vision_call(sample, marks) or {}
        out = combine(a, sample, proposal)
        out.update(system="B", status="ok", plan=plan, cost_usd=0.0,
                   shadow=shadow_b.as_prediction(proposal, marks),
                   latency_ms=round(a["latency_ms"] + (time.perf_counter() - t0) * 1000, 2))
        return out
    base = {**a, "system": "B", "plan": plan, "cost_usd": 0.0, "shadow": None}
    path = screenshot_path(sample)
    if not path:
        return {**base, "status": "no_screenshot"}
    if not allow_real:
        return {**base, "status": "dry_run"}
    if not (sample.get("privacy") or {}).get("may_send_to_ai"):
        return {**base, "status": "refused:owner_has_not_allowed_sending_this_screenshot"}
    from app.runtime import ai_budget

    check = ai_budget.check(plan["model"], plan["input_tokens_est"], plan["max_output_tokens"])
    if not check.get("ok"):
        return {**base, "status": f"refused:{check.get('reason')}"}
    t0 = time.perf_counter()
    proposal = shadow_b.ask(path, str(sample.get("task") or ""), marks)
    out = combine(a, sample, proposal)
    out.update(system="B", status="ok" if proposal else "vision_answer_unusable", plan=plan,
               shadow=shadow_b.as_prediction(proposal, marks) if proposal else None,
               latency_ms=round(a["latency_ms"] + (time.perf_counter() - t0) * 1000, 2),
               cost_usd=float(check.get("est_usd") or 0.0))
    return out
