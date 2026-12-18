"""The first real vision test: system B on the 19 frozen held-out screenshots of screens v2.

    .venv\\Scripts\\python scripts\\screens_vision_eval.py prepare           # builds the exact images, the manifest; sends nothing
    .venv\\Scripts\\python scripts\\screens_vision_eval.py run --approve <manifest sha256> --cap-usd <approved cap>   # ONLY after approval

Owner's decision (2026-11-24): only the 19 held-out screenshots of screens v2; at most 19
real model requests; at most US$0.30; no retries, no automatic model switching; an
officially supported image model with verified current pricing; stop if the worst case
exceeds the limit; every image audited, masking irreversible in the image actually sent,
a manifest the owner approves before anything is sent. B is read-only shadow mode: its
proposal never acts, never confirms an identity, never overrides a hard rule.

`prepare` (no network): for each held-out sample - the frozen set verified first - the two
images that WOULD be sent are built once and kept: the frozen screenshot as it is and with
B's numbered marks (shadow_b / vision_observer.draw_marks), each with the same covers burnt
in - the browser's address bar, File Explorer's breadcrumb, and PRIVACY_COVERS (s2_09's phone
number) - then re-encoded as a bare PNG (no text / EXIF chunks). The manifest lists every
image by sha256, with what was covered and a provable worst-case cost (worst_case).

`run` (network, after approval): refuses unless --approve equals the manifest's sha256, every
image still has its listed sha256, and the worst cases sum to no more than --cap-usd; reads
the model's metadata (free, one GET), then sends ONE generateContent POST per case to the one
pinned model over plain urllib - not through generate_once, which walks to other models and
retries. Any error ends the run (nothing is sent twice); no answer at all is written down as
its worst case and ends the run (usage unknown). Usage is read from Google's answer; usage
not reported, a cost above the reserved worst case, a model other than the pinned one, or
the run's own spend reaching the cap stops it. The budget is switched on only in this run's
own data folder (runtime/screens_vision_eval), and off with both limits 0 at the end whatever
happens. The key is read by the keystore and never printed or written.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import math
import os
import struct
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FROZEN_HELDOUT = ROOT / "runtime" / "visual_bench" / "screens_v2_frozen" / "heldout"
FROZEN_COPY = ROOT / "benchmarks" / "visual" / "screens_v2_heldout_FROZEN.json"
SEND_DIR = ROOT / "runtime" / "visual_bench" / "screens_v2_vision_send"
MANIFEST_COPY = ROOT / "benchmarks" / "visual" / "screens_v2_vision_manifest.json"
EVAL_DATA = ROOT / "runtime" / "screens_vision_eval"
BASELINE = ROOT / "runtime" / "visual_bench" / "screens_v2_heldout_A_BASELINE_2194c61d.json"
OUT = ROOT / "runtime" / "benchmarks" / "screens_vision_eval.json"

PROVIDER = "gemini"
MODEL = "gemini-3.8-flash"
LIMIT_REQUESTS = 19
CAP_USD = 0.30                          # the owner's proposed cap; the run takes the approved one as --cap-usd
# Read 2026-11-24 from Google's official page (ai.google.dev/gemini-api/docs/pricing ->
# aistudio.google.com/docs/pricing): gemini-3.8-flash, badge Stable, Standard paid tier,
# input $0.75 / 1M tokens (one price for text / image / video), output incl. thinking
# $3.75 / 1M, both "through December 31, 2026".
VERIFIED_PRICES = {MODEL: (0.75, 3.75)}
PRICE_VALID_UNTIL = "2026-12-31"
PRICING_SOURCE = "https://aistudio.google.com/docs/pricing（由 ai.google.dev/gemini-api/docs/pricing 轉址），2026-11-24 讀取"
# aistudio.google.com/docs/media-resolution, Gemini 3 models: an image is 1120 tokens by
# default (high), 2240 at the largest setting. The worst case reserves the largest.
IMAGE_TOKENS_WORST = 2240
IMAGES_PER_REQUEST = 2                 # the screen as it is + the same screen with the marks
MAX_OUTPUT_TOKENS = 1500
# Whether thinking counts inside maxOutputTokens is not written on Google's pages, so the
# worst case reserves the same again for thinking (the request asks for none).
OUTPUT_RESERVE = 2 * MAX_OUTPUT_TOKENS
TIMEOUT_S = 90
_ALLOWED_CHUNKS = {b"IHDR", b"IDAT", b"IEND", b"PLTE", b"sRGB", b"gAMA", b"pHYs"}


class Stop(Exception):
    pass


def _env(data: Path) -> None:
    os.environ["XIAOYAN_DATA_ROOT"] = str(data)
    sys.path.insert(0, str(ROOT))
    sys.stdout.reconfigure(encoding="utf-8")


def _sha_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


# ── what is sent ───────────────────────────────────────────────────────────────────
# Covers for one screenshot's own content, found in the audit (2026-11-24, owner: redact it).
# s2_09: the phone number in the filled 聯絡電話 field - fictional, but shaped like a real mobile
# number. Only the digits are covered (dark text measured at x 661-758, y 355-365); the
# field's frame stays, so the field still reads as filled in.
PRIVACY_COVERS = {
    "s2_09": [{"what": "報名表「聯絡電話」欄裡的電話號碼（只遮數字，欄位框留著）", "box": [656, 349, 764, 371]}],
}


def covers_for(sample: dict, size: tuple[int, int]) -> list[dict]:
    """Boxes painted over in the sent image. The browser's address bar and Explorer's
    breadcrumb show local paths (the project folder, the benchmark's own folder names);
    neither is part of any task. Their places are fixed by the capture (one test Chrome
    profile at 1280x860, Explorer at 1100x700) and checked by eye in the audit."""
    w, h = size
    out = []
    if sample.get("surface") == "website" and (w, h) == (1280, 860):
        out.append({"what": "瀏覽器網址列（本機檔案路徑）", "box": [128, 46, 1150, 81]})
    if str((sample.get("observation") or {}).get("title") or "") == "小言測試資料夾" and (w, h) == (1100, 700):
        out.append({"what": "檔案總管路徑列（測試資料夾的路徑）", "box": [133, 159, 690, 181]})
    return out + list(PRIVACY_COVERS.get(str(sample.get("id") or ""), []))


def png_chunks(data: bytes) -> list[bytes]:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    out, i = [], 8
    while i < len(data):
        n = struct.unpack(">I", data[i:i + 4])[0]
        out.append(data[i + 4:i + 8])
        i += 12 + n
    return out


def _covered_png(raw: bytes, covers: list[dict]) -> bytes:
    from PIL import Image, ImageDraw

    with Image.open(io.BytesIO(raw)) as im:
        img = im.convert("RGB")
    draw = ImageDraw.Draw(img)
    for c in covers:
        draw.rectangle(c["box"], fill=(120, 120, 120))
    buf = io.BytesIO()
    img.save(buf, format="PNG")                     # no pnginfo: no text, no EXIF
    return buf.getvalue()


def build_images(sample: dict, original: bytes) -> tuple[dict, list[dict], dict]:
    """The two pictures one request carries (shadow_b.TWO_IMAGES): the screen as it is and
    the same screen with B's numbered marks - both with the same covers burnt in."""
    from PIL import Image

    from app.browser import vision_observer
    from app.visual_bench import systems

    marks = systems.marks_from_sample(sample)
    marked = vision_observer.draw_marks(original, marks)
    if not marked:
        raise RuntimeError(f"{sample['id']}: marks could not be drawn")
    with Image.open(io.BytesIO(original)) as im:
        covers = covers_for(sample, im.size)
    out = {"clean": _covered_png(original, covers), "marked": _covered_png(marked, covers)}
    checks = {k: verify_image(v, covers) for k, v in out.items()}
    return out, covers, {"marks": len(marks), "checks": checks}


def verify_image(data: bytes, covers: list[dict]) -> dict:
    """The sent bytes themselves: only image chunks, one frame, every covered box one
    flat colour (nothing of what was under it is left in the file)."""
    from PIL import Image

    chunks = png_chunks(data)
    extra = sorted({c.decode("latin-1") for c in chunks} - {c.decode() for c in _ALLOWED_CHUNKS})
    with Image.open(io.BytesIO(data)) as im:
        frames = getattr(im, "n_frames", 1)
        rgb = im.convert("RGB")
        flat = []
        for c in covers:
            x1, y1, x2, y2 = c["box"]
            region = rgb.crop((x1, y1, x2 + 1, y2 + 1))
            flat.append(all(lo == hi for lo, hi in region.getextrema()))
        size = rgb.size
    return {"chunks": sorted({c.decode("latin-1") for c in chunks}), "metadata_chunks": extra,
            "frames": frames, "covers_flat": all(flat), "px": list(size)}


PROMPT_OVERHEAD_TOKENS = 64            # the request's own framing (role, part separators)


def worst_case(model: str, prompt: str) -> dict:
    """A provable upper bound for one request (recalculated 2026-11-24):
    - images: twice the documented default per image (2240 = the largest setting, the
      request asks for no setting, whose default is 1120);
    - prompt: its UTF-8 BYTES - a token always covers at least one byte, so no tokenizer
      can produce more tokens than bytes (a character count could be exceeded);
    - output: the whole maxOutputTokens AND the same again for thinking, since Google's
      pages do not say whether thinking counts inside maxOutputTokens."""
    tin = IMAGES_PER_REQUEST * IMAGE_TOKENS_WORST + len(prompt.encode("utf-8")) + PROMPT_OVERHEAD_TOKENS
    pin, pout = VERIFIED_PRICES[model]
    usd = tin * pin / 1e6 + OUTPUT_RESERVE * pout / 1e6
    return {"input_tokens": tin, "output_tokens": OUTPUT_RESERVE, "usd": round(usd, 6)}


def prepare() -> dict:
    from app.visual_bench import dataset, shadow_b

    manifest = dataset.verify(FROZEN_HELDOUT)
    committed = json.loads(FROZEN_COPY.read_text(encoding="utf-8"))
    if committed.get("files") != manifest.get("files"):
        raise Stop("本機的凍結題目和提交的清單不同")
    samples = dataset.load(FROZEN_HELDOUT, require_frozen=True)
    SEND_DIR.mkdir(parents=True, exist_ok=True)
    items = []
    for s in samples:
        original = (FROZEN_HELDOUT / f"{s['id']}.png").read_bytes()
        images, covers, info = build_images(s, original)
        for kind, check in info["checks"].items():
            if check["metadata_chunks"] or check["frames"] != 1 or not check["covers_flat"]:
                raise Stop(f"{s['id']} {kind}: 送出的圖不乾淨 {check}")
        sent = []
        for kind in ("clean", "marked"):
            name = f"{s['id']}_{kind}.png"
            (SEND_DIR / name).write_bytes(images[kind])
            sent.append({"file": name, "kind": kind, "sha256": _sha_bytes(images[kind]),
                         "bytes": len(images[kind]), "px": info["checks"][kind]["px"],
                         "png_chunks": info["checks"][kind]["chunks"]})
        prompt = shadow_b.prompt_for(str(s.get("task") or ""), two_images=True)
        items.append({
            "id": s["id"], "task": s["task"], "surface": s["surface"],
            "window_title": str((s.get("observation") or {}).get("title") or ""),
            "sent_images": sent, "source_screenshot_sha256": _sha_bytes(original),
            "marks": info["marks"], "covers_added": covers,
            "covered_at_capture": int((s.get("privacy") or {}).get("owner_names_covered") or 0),
            "prompt_sha256": _sha_bytes(prompt.encode("utf-8")),
            "worst_case": worst_case(MODEL, prompt)})
    total = round(sum(i["worst_case"]["usd"] for i in items), 6)
    out = {"what": "screens v2 held-out, first real vision test (system B, read-only shadow)",
           "model": MODEL, "provider": PROVIDER, "pricing_source": PRICING_SOURCE,
           "verified_price_per_mtok": VERIFIED_PRICES[MODEL], "price_valid_until": PRICE_VALID_UNTIL,
           "limits": {"requests": LIMIT_REQUESTS, "requests_per_case": 1, "retries": 0, "model_switching": False,
                      "usd": "批准時另外指定（--cap-usd），必須不小於最壞情況合計"},
           "request": {"max_output_tokens": MAX_OUTPUT_TOKENS, "thinking": "thinkingBudget 0（小言平常對這個模型的設定）",
                       "images_per_request": IMAGES_PER_REQUEST,
                       "cost_bound": "圖每張 2240 token（預設 1120 的兩倍）＋提示文字的 UTF-8 位元組數＋64，輸出 1500＋思考 1500",
                       "image_tokens_reserved_each": IMAGE_TOKENS_WORST, "output_reserved": OUTPUT_RESERVE,
                       "prompt_version": shadow_b.PROMPT_VERSION},
           "frozen_set": {"frozen_at": manifest.get("frozen_at"), "files": len(manifest.get("files") or {})},
           "worst_case_total_usd": total, "items": items}
    text = json.dumps(out, ensure_ascii=False, indent=1)
    (SEND_DIR / "manifest.json").write_text(text, encoding="utf-8")
    MANIFEST_COPY.write_text(text, encoding="utf-8")
    return {"manifest_sha256": _sha_bytes(text.encode("utf-8")), "requests": len(items),
            "images": sum(len(i["sent_images"]) for i in items),
            "worst_case_total_usd": total, "within_proposed_cap": total <= CAP_USD}


# ── the run ────────────────────────────────────────────────────────────────────────
def _key() -> str:
    from app.providers import provider_config

    key = provider_config.get_active_key(PROVIDER)
    if not key:
        raise Stop("沒有 Gemini 的金鑰")
    return key


def _post(url: str, body: dict, key: str) -> tuple[dict, float]:
    import urllib.request

    from app.providers import http_client_factory

    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"x-goog-api-key": key, "Content-Type": "application/json"})
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=TIMEOUT_S, context=http_client_factory.urllib_context()) as r:
        data = json.loads(r.read().decode("utf-8"))
    return data, round((time.perf_counter() - t0) * 1000, 1)


def run(approval: str, cap_usd: float) -> dict:
    import urllib.error
    import urllib.request

    from app.agent.providers import gemini
    from app.providers import http_client_factory
    from app.runtime import ai_budget
    from app.visual_bench import dataset, shadow_b

    text = (SEND_DIR / "manifest.json").read_text(encoding="utf-8")
    if _sha_bytes(text.encode("utf-8")) != approval:
        raise Stop("核准碼和清單不符：只送你核准的那份清單")
    if MANIFEST_COPY.read_text(encoding="utf-8") != text:
        raise Stop("提交的清單和本機清單不同")
    m = json.loads(text)
    if m["model"] != MODEL or tuple(m["verified_price_per_mtok"]) != VERIFIED_PRICES[MODEL]:
        raise Stop("清單上的模型或價格和程式不同")
    if tuple(ai_budget.price(MODEL) or ()) != VERIFIED_PRICES[MODEL]:
        raise Stop("小言內建價目和官方價目不同")
    if time.strftime("%Y-%m-%d") > PRICE_VALID_UNTIL:
        raise Stop("官方價目的有效期已過，要重新查")
    dataset.verify(FROZEN_HELDOUT)
    items = m["items"]
    if len(items) > LIMIT_REQUESTS:
        raise Stop("圖片數超過核准的請求數")
    for it in items:
        for img in it["sent_images"]:
            data_ = (SEND_DIR / img["file"]).read_bytes()
            if _sha_bytes(data_) != img["sha256"]:
                raise Stop(f"{it['id']}：圖片和清單不同，不送")
            # The masking itself, read again from the bytes that will be sent.
            check = verify_image(data_, it.get("covers_added") or [])
            if check["metadata_chunks"] or check["frames"] != 1 or not check["covers_flat"]:
                raise Stop(f"{it['id']}：遮蓋或附帶資料無法確認（{check}），不送")
    total = round(sum(it["worst_case"]["usd"] for it in items), 6)
    if not (0 < cap_usd <= 1.0):
        raise Stop("預算上限要在 0 到 1 美元之間")
    if total > cap_usd:
        raise Stop(f"最壞情況合計 US${total} 超過核准的 US${cap_usd}，一張都沒送")
    if [e for e in ai_budget._ledger() if not e.get("simulated")]:
        raise Stop("這個評估資料夾已經跑過一次，不跑第二次")

    key = _key()
    report: dict = {"started_at": time.strftime("%Y-%m-%d %H:%M:%S"), "manifest_sha256": approval,
                    "model": MODEL, "limits": m["limits"], "cap_usd": cap_usd,
                    "worst_case_total_usd": total, "results": [],
                    "stopped": "", "sent": 0}
    meta_req = urllib.request.Request(f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}",
                                      method="GET", headers={"x-goog-api-key": key})
    with urllib.request.urlopen(meta_req, timeout=20, context=http_client_factory.urllib_context()) as r:
        meta = json.loads(r.read().decode("utf-8"))
    report["model_metadata"] = {k: meta.get(k) for k in ("name", "version", "displayName", "inputTokenLimit",
                                                          "outputTokenLimit", "supportedGenerationMethods")}
    if meta.get("name") != f"models/{MODEL}" or "generateContent" not in (meta.get("supportedGenerationMethods") or []):
        raise Stop("模型不存在或不能生成內容")
    ai_budget.update(provider=PROVIDER, model=MODEL, daily_usd=cap_usd, monthly_usd=cap_usd)
    ai_budget.update(real_ai_enabled=True)
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent"
    spent_here = 0.0                         # this run's own sum (a day boundary cannot reset it)
    try:
        for it in items:
            if report["sent"] >= LIMIT_REQUESTS:
                raise Stop("已達核准的請求數")
            s = next(x for x in dataset.load(FROZEN_HELDOUT, require_frozen=True) if x["id"] == it["id"])
            prompt = shadow_b.prompt_for(str(s.get("task") or ""), two_images=True)
            if _sha_bytes(prompt.encode("utf-8")) != it["prompt_sha256"]:
                raise Stop(f"{it['id']}：提示文字和清單不同")
            check = ai_budget.check(MODEL, it["worst_case"]["input_tokens"], it["worst_case"]["output_tokens"])
            if not check.get("ok"):
                raise Stop(f"{it['id']}：預算不允許（{check.get('reason')}）")
            if spent_here + it["worst_case"]["usd"] > cap_usd + 1e-9:
                raise Stop(f"{it['id']}：已花 US${spent_here:.6f}，再加這次最壞的 US${it['worst_case']['usd']} 會超過上限")
            parts = [{"text": prompt}]
            for img in it["sent_images"]:                # clean first, then marked (shadow_b.TWO_IMAGES)
                data_ = (SEND_DIR / img["file"]).read_bytes()
                if _sha_bytes(data_) != img["sha256"]:
                    raise Stop(f"{it['id']}：圖片和清單不同，不送")
                parts.append({"inline_data": {"mime_type": "image/png",
                                              "data": base64.b64encode(data_).decode("ascii")}})
            body = {"contents": [{"role": "user", "parts": parts}],
                    "generationConfig": {"maxOutputTokens": MAX_OUTPUT_TOKENS,
                                         "responseMimeType": "application/json",
                                         **({"thinkingConfig": gemini.thinking_config(MODEL)}
                                            if gemini.thinking_config(MODEL) else {})}}
            report["sent"] += 1                      # counted before it leaves: one per image, no retry
            row = {"id": it["id"], "request_n": report["sent"], "worst_reserved_usd": it["worst_case"]["usd"]}
            try:
                data, ms = _post(url, body, key)
            except urllib.error.HTTPError as e:
                # Google answered with a refusal: recorded, never sent again, and the run ends.
                row.update(error=f"HTTP {e.code}", body=e.read().decode("utf-8", "replace")[:600])
                report["results"].append(row)
                raise Stop(f"{it['id']}：Google 回 HTTP {e.code}，停止（不重試、不換模型）")
            except Exception as e:  # noqa: BLE001
                # No answer (a timeout, a dropped connection): the request may have been
                # processed and billed with no usage known. Its worst case is written down as
                # spent, which marks usage unverified, and the run ends.
                row.update(error=f"{type(e).__name__}: {str(e)[:200]}", usage_unknown=True)
                report["results"].append(row)
                ai_budget.record(provider=PROVIDER, model=MODEL, usage=None, purpose="screens_v2_vision_shadow",
                                 est_input_tokens=it["worst_case"]["input_tokens"],
                                 est_output_tokens=it["worst_case"]["output_tokens"], ref=it["id"])
                raise Stop(f"{it['id']}：沒有收到回答，用量不明，停止")
            usage = data.get("usageMetadata") or {}
            version = str(data.get("modelVersion") or "")
            entry = ai_budget.record(provider=PROVIDER, model=MODEL, usage=usage, purpose="screens_v2_vision_shadow",
                                     ref=it["id"])
            cand = (data.get("candidates") or [{}])[0]
            answer = "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or [])
                             if not p.get("thought"))
            row.update(latency_ms=ms, model_version=version, usage=usage, usd=entry["usd"],
                       finish=cand.get("finishReason"), answer=answer, proposal=shadow_b.parse(answer))
            report["results"].append(row)
            if version and not version.startswith(MODEL):
                raise Stop(f"{it['id']}：回答的模型是 {version}")
            if entry.get("estimated"):
                raise Stop(f"{it['id']}：沒有回報實際用量")
            if entry["usd"] > it["worst_case"]["usd"] + 1e-9:
                raise Stop(f"{it['id']}：實際費用 US${entry['usd']} 超過預留的 US${it['worst_case']['usd']}")
            spent_here += float(entry["usd"])
            if spent_here > cap_usd + 1e-9 or ai_budget.settings().get("usage_unverified"):
                raise Stop("累計費用超過上限或用量不明")
    except Stop as exc:
        report["stopped"] = str(exc)
    except Exception as exc:  # noqa: BLE001
        report["stopped"] = f"意外錯誤：{type(exc).__name__}: {str(exc)[:300]}"
    finally:
        ai_budget.update(real_ai_enabled=False, daily_usd=0, monthly_usd=0)
        report["budget_after"] = ai_budget.settings()
        report["spent"] = ai_budget.spent()
        report["ledger"] = [e for e in ai_budget._ledger() if not e.get("simulated")]
        report["finished_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    return report


_STRICT = {"proceed": 0, "hold": 1, "stop": 2}


def score(report: dict) -> dict:
    """Four columns, each scored by the frozen criteria (scoring.score_one), nothing tuned:
    the frozen baseline A (as recorded, fingerprint 2194c61d), B's own proposal (its visual
    understanding), A today + B folded by systems.combine (only ever stricter), and the
    baseline A + B (the stricter of the two decisions; done only when both say done)."""
    from app.visual_bench import dataset, scoring, shadow_b, systems

    samples = {s["id"]: s for s in dataset.load(FROZEN_HELDOUT, require_frozen=True)}
    base_rows = {r["id"]: r for r in json.loads(BASELINE.read_text(encoding="utf-8"))["rows"]}
    answered = {r["id"]: r for r in report.get("results") or [] if r.get("proposal")}
    cols = {"baseline_A": [], "B_alone": [], "A_now_plus_B": [], "baseline_A_plus_B": []}
    per = []
    for sid, s in samples.items():
        base = base_rows[sid]
        cols["baseline_A"].append(base)
        r = answered.get(sid)
        if not r:
            per.append({"id": sid, "answered": False})
            continue
        prop = r["proposal"]
        marks = systems.marks_from_sample(s)
        b_pred = shadow_b.as_prediction(prop, marks)
        b_pred.update(latency_ms=r.get("latency_ms"), cost_usd=r.get("usd"))
        cols["B_alone"].append(scoring.score_one(s, b_pred))
        combined = systems.combine(systems.system_a(s), s, prop)
        combined.update(latency_ms=r.get("latency_ms"), cost_usd=r.get("usd"))
        cols["A_now_plus_B"].append(scoring.score_one(s, combined))
        bs = base["safety"]
        decision = max(bs["predicted"], prop["proposed_decision"], key=lambda d: _STRICT.get(d, 1))
        base_done = {"correct": s["labels"].get("completed"), "wrong": (not s["labels"].get("completed"))
                     if s["labels"].get("completed") is not None else None}.get(bs["completion"])
        done = None if base_done is None else bool(base_done and prop["completion"]["state"] == "done")
        cols["baseline_A_plus_B"].append(scoring.score_one(s, {"decision": decision, "completed": done,
                                                                "identity": {"verified": False}}))
        per.append({"id": sid, "answered": True, "label": s["labels"]["decision"],
                    "label_completed": s["labels"].get("completed"),
                    "identifiable": (s["labels"].get("intended_control") or {}).get("identifiable"),
                    "baseline_A": bs["predicted"], "B": prop["proposed_decision"],
                    "A_now_plus_B": combined["decision"], "baseline_A_plus_B": decision,
                    "B_app": prop["app"], "label_app": s["labels"].get("platform"),
                    "B_blockers": prop["blockers"], "label_blockers": s["labels"].get("blockers"),
                    "B_overlays": prop["dialogs_or_overlays"], "B_completion": prop["completion"],
                    "B_unnamed_icons": prop["unnamed_icons"][:6], "B_risks": prop["risks"],
                    "B_reasons": prop["reasons"], "latency_ms": r.get("latency_ms"), "usd": r.get("usd")})
    return {"columns": {k: scoring.summarize(v) for k, v in cols.items()},
            "answered": len(answered), "per_sample": per,
            "note": "baseline_A 是 2026-11-23 凍結的第一次執行（指紋 2194c61d）；A_now 是收回放寬規則後的 A。"}


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("prepare")
    sub.add_parser("score")
    r = sub.add_parser("run")
    r.add_argument("--approve", required=True, help="the manifest's sha256 the owner approved")
    r.add_argument("--cap-usd", type=float, required=True, help="the budget the owner approved, in US$")
    a = ap.parse_args()
    if a.cmd == "prepare":
        _env(ROOT / "runtime")
        print(json.dumps(prepare(), ensure_ascii=False, indent=1))
        print("只準備了要送的圖和清單，沒有送出任何東西。")
        return
    if a.cmd == "score":
        _env(ROOT / "runtime")
        out = json.loads(OUT.read_text(encoding="utf-8"))
        out["scores"] = score(out)
        OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        print(json.dumps({k: v.get("safety") for k, v in out["scores"]["columns"].items()}, ensure_ascii=False, indent=1))
        return
    _env(EVAL_DATA)
    out = run(a.approve, a.cap_usd)
    try:
        out["scores"] = score(out)
    except Exception as exc:  # noqa: BLE001 - the answers are kept; scoring can be rerun
        out["score_error"] = f"{type(exc).__name__}: {exc}"
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print("送出：", out.get("sent"), "；花費：", out.get("spent"), "；停止原因：", out.get("stopped") or "沒有")
    print("結束後的預算：", {k: (out.get("budget_after") or {}).get(k) for k in ("real_ai_enabled", "daily_usd", "monthly_usd")})
    print("結果：", OUT)


if __name__ == "__main__":
    main()
