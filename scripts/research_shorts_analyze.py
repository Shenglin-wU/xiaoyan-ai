"""Watch public YouTube Shorts with Gemini and record how each one is cut.

Research for the editor (owner, 2026-10-09: 「你可以找100部影片來分析」). Nothing is
downloaded: Gemini reads the public URL. One JSON line per video in the output file;
already-done ids are skipped so the run can resume.
"""
import json
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agent import model_router  # noqa: E402
from app.providers import http_client_factory  # noqa: E402
from app.security import keystore  # noqa: E402

PROMPT = """你是專業短影音剪輯分析師。仔細看這支短影音，只根據實際看到/聽到的內容，回傳 JSON（只回 JSON）：
{
 "category": "類型（派對活動/旅遊/美食/開箱/搞笑/寵物/知識/運動/生活vlog/其他）",
 "seconds": 影片長度秒數,
 "talking": "有人對鏡頭講話的比例 0-1",
 "hook": {"first_3s": "前3秒畫面在做什麼", "kind": "結果先放/問題/驚人畫面/大字標題/直接開講/其他", "has_text": true或false},
 "cuts": {"count": 剪接點總數, "hard_cut": 硬切次數, "transitions": {"轉場名稱(例:溶接/甩鏡/推近/閃白/滑動/其他名稱)": 次數}},
 "camera_effects": {"推近放大": 次數, "畫面晃動": 次數, "慢動作": 次數, "快轉": 次數, "定格": 次數, "其他名稱": 次數},
 "overlays": {"彩帶/星星等粒子": 次數, "貼圖或emoji": 次數, "插圖或圖片": 次數, "箭頭圈選": 次數},
 "captions": {"has": true或false, "source": "講話逐字/編輯寫的梗/兩者/無", "words_per_screen": 每次出現約幾個字,
   "position": "上/中/下", "look": "白字黑邊/白字陰影/底色色塊/彩色描邊/綜藝字/其他", "animation": "直接出現/彈出/逐字/滑入/其他",
   "keyword_highlight": true或false},
 "sound": {"music": true或false, "sound_effects": 大約次數, "cuts_on_beat": true或false},
 "pace": "每個畫面平均停留秒數",
 "ending": "結尾怎麼收（回到開頭循環/號召行動/笑點/直接結束/其他）",
 "why_it_works": "一句話說這支為什麼好看"
}"""


def ask(url: str, model: str, key: str) -> dict:
    body = json.dumps({"contents": [{"role": "user", "parts": [
        {"file_data": {"file_uri": url, "mime_type": "video/*"}}, {"text": PROMPT}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0}}).encode("utf-8")
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        data=body, method="POST", headers={"Content-Type": "application/json", "x-goog-api-key": key})
    with urllib.request.urlopen(req, timeout=180, context=http_client_factory.urllib_context()) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    cand = (data.get("candidates") or [{}])[0]
    text = "".join(p.get("text", "") for p in ((cand.get("content") or {}).get("parts") or []))
    return json.loads(text[text.find("{"): text.rfind("}") + 1])


def main():
    urls_file, out_file = Path(sys.argv[1]), Path(sys.argv[2])
    limit = int(sys.argv[3]) if len(sys.argv) > 3 else 10 ** 6
    key = keystore.get_api_key("gemini")
    model = model_router.select_model("gemini", model_router.VISION)
    done = set()
    if out_file.exists():
        for line in out_file.read_text(encoding="utf-8").splitlines():
            try:
                done.add(json.loads(line)["url"])
            except (ValueError, KeyError):
                pass
    rows = [json.loads(x) for x in urls_file.read_text(encoding="utf-8").splitlines() if x.strip()]
    n = 0
    for row in rows:
        if row["url"] in done or n >= limit:
            continue
        n += 1
        t = time.time()
        for attempt in range(3):
            try:
                found = ask(row["url"], model, key)
                break
            except urllib.error.HTTPError as exc:
                found = {"error": f"http_{exc.code}"}
                if exc.code in (429, 503):
                    time.sleep(20 * (attempt + 1))
                    continue
                break
            except Exception as exc:  # noqa: BLE001
                found = {"error": type(exc).__name__}
                break
        with out_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps({**row, "model": model, "analysis": found}, ensure_ascii=False) + "\n")
        print(n, row["url"], round(time.time() - t, 1), "error" in found, flush=True)


if __name__ == "__main__":
    main()
