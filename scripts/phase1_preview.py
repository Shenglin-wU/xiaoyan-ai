"""Phase 1-2 preview: standing social-media assignments on local mock platforms.

Starts 小言's server on 127.0.0.1:8820 with a data folder of its own
(runtime/phase1_preview), so the 小言 the owner uses every day (port 8800, its own data)
is never touched. In this mode the scheduler runs ONLY the standing assignments: no
routine, reminder, security scan or memory digest of the real 小言 runs here, nothing is
posted to a real platform, and drafts are written by the simulated AI (Phase 2): real AI
stays off and its budget at zero unless the owner switches it on in the page, which asks
first and needs a daily and a monthly limit.

  .venv\\Scripts\\python scripts\\phase1_preview.py
Then open http://127.0.0.1:8820/assignments. Close the window (Ctrl+C) to stop; the data
stays in runtime/phase1_preview, so opening it again is the restart test.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PORT = int(os.environ.get("PHASE1_PORT", "8820"))

os.environ["XIAOYAN_DATA_ROOT"] = str(ROOT / "runtime" / "phase1_preview")
os.environ["XIAOYAN_ASSIGNMENT_PREVIEW"] = "1"
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8")

def _demo_material() -> Path:
    """A folder of sample photos and a sample fact sheet, so media choice and sourced
    facts can be tried without pointing the preview at the owner's own files."""
    folder = ROOT / "runtime" / "phase1_preview" / "示範素材"
    photos, facts = folder / "照片", folder / "資料"
    if not photos.exists():
        from PIL import Image, ImageDraw

        photos.mkdir(parents=True, exist_ok=True)
        facts.mkdir(parents=True, exist_ok=True)
        for i, name in enumerate(("看屋小技巧_玄關", "社區生活_公園", "社區生活_市場", "週末散步_河堤", "買房流程_簽約")):
            img = Image.new("RGB", (480, 480), (70 + i * 35, 130 + i * 10, 190 - i * 25))
            ImageDraw.Draw(img).rectangle((40, 360, 440, 440), fill=(255, 255, 255))
            img.save(photos / f"{name}.jpg")
        (facts / "社區公告.txt").write_text(
            "社區公園整修完成後，週末早上八點有小農市集。\n河堤步道全長 3.2 公里，晚上有路燈。\n"
            "社區圖書室週二到週日開放，早上九點到晚上九點。\n", encoding="utf-8")
    return folder


if __name__ == "__main__":
    import uvicorn

    if os.environ.get("XIAOYAN_REAL_OBSERVATION") == "1" and os.environ.get("XIAOYAN_OBSERVATION_LEVEL") not in (
            "look", "look_and_open_composer", "fill_draft", "fill_and_continue"):
        # Real observation is started for ONE approved level (2026-12-10): without it an old
        # link could bring any level in.
        print("真實觀察要指定這次核准的等級：scripts\observe_real_page.ps1 -Level look / look_and_open_composer / fill_draft / fill_and_continue")
        sys.exit(2)

    demo = _demo_material()
    print(f"小言長期任務預覽：http://127.0.0.1:{PORT}/assignments （關掉這個視窗就停止）")
    print(f"示範素材：照片 {demo / '照片'}　資料 {demo / '資料'}")
    uvicorn.run("app.main:app", host="127.0.0.1", port=PORT, log_level="warning")
