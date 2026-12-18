"""Ask Codex to review a commit range against this project's own rules.

Why a script: the review has been invoked by hand, so its prompt changed every
time and the checklist in `docs/COLLAB.md` §4 was applied from memory. A reviewer
whose brief drifts is a reviewer whose misses cannot be explained.

Codex stays READ-ONLY here. `docs/COLLAB.md` rule 0 forbids two agents editing the
same uncommitted tree, and the value seen so far comes precisely from independence:
the reviewer reports, the author fixes, and responsibility stays with one of them.

Run:
    python scripts/codex_review.py                     # review HEAD
    python scripts/codex_review.py --range HEAD~3..HEAD
    python scripts/codex_review.py --verify reports/codex-review.md
"""

from __future__ import annotations

import argparse
import datetime as dt
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT = ROOT / "reports" / "codex-review.md"

# docs/COLLAB.md §4. Kept here as the literal brief handed to the reviewer so the
# same ground is covered every time.
CHECKLIST = """\
1. 沒有第二套核心（PlanRunner／第二套 agent loop／tool registry／browser runtime）。
2. 沒有固定流程或單站特例（YouTube 專用流程、name.replace 動作猜測、per-site selector）。
3. 沒有靜默 fallback；公開工具不得回 unknown_action／handler_missing／staged_not_wired。
4. 沒有假成功：executed／verified 必須反映真實後效，沒觀察到變化就是 verified=False。
5. 安全在本地：風險判定走 app/agent/safety.py，不可由模型決定 allow/confirm/block。
6. 工具公開門檻齊全：schema＋mapper＋handler＋capability＋safety＋integration test＋manifest。
7. 路徑動態計算，無寫死絕對路徑，不依賴舊 xiaoyan 專案。
8. 測試真的有跑且誠實，新功能有對應測試，不用 mock 冒充真機。
9. 沒有重複核心或死碼；新模組從正式進入點可達。
10. UI 未被擅自重設計；技術資訊只進「查看執行過程」，一般回覆是自然繁體中文。
"""

REVIEW_PROMPT = """\
唯讀審查 git range {range} 的變更。先看 `git log` 與 `git diff {range}`。

依本專案鐵律逐項檢查：
{checklist}
另外特別注意這次改動是否引入新的安全風險、資料外洩面、或與既有行為矛盾之處。

輸出要求：
- 只回報你能指出具體 file:line 與證據的問題，依嚴重度標 [P1]/[P2]。
- 每個問題要說明「會怎麼壞」，不要只說「建議改善」。
- 若某項你無法驗證，明說無法驗證，不要猜。
- 全部通過就只回 PASS。
"""

VERIFY_PROMPT = """\
唯讀確認：先前的審查提出了以下問題。請看 `git diff {range}` 與目前程式碼，
逐條判斷每個問題「已修正／未修正／無法驗證」，並給出證據 file:line。
不要提出新問題，只判斷這些是否真的被解決了。

先前的審查結果：
---
{findings}
---
"""


def _run(cmd: list[str], timeout: int = 1800) -> tuple[int, str]:
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                          timeout=timeout, encoding="utf-8", errors="replace")
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _codex(prompt: str) -> tuple[int, str]:
    # On Windows the CLI is codex.cmd, which CreateProcess will not find by bare name.
    exe = shutil.which("codex")
    if not exe:
        return 1, "找不到 codex CLI。安裝：npm i -g @openai/codex"
    code, out = _run([exe, "exec", "-s", "read-only", prompt])
    if "requires a newer version of Codex" in out or "not supported when using" in out:
        return 1, out + "\n\n[hint] Codex CLI 版本或模型不可用：npm i -g @openai/codex"
    return code, out


def _emit(text: str) -> None:
    """Print without letting the console codepage kill the run."""
    try:
        print(text)
    except UnicodeEncodeError:
        encoding = sys.stdout.encoding or "utf-8"
        print(text.encode(encoding, errors="replace").decode(encoding, errors="replace"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--range", default="HEAD~1..HEAD",
                        help="git range to review (default: the last commit)")
    parser.add_argument("--verify", metavar="FINDINGS_FILE",
                        help="re-check a previous review's findings instead of reviewing afresh")
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args()

    if args.verify:
        findings_path = Path(args.verify)
        if not findings_path.is_absolute():
            findings_path = ROOT / findings_path
        try:
            findings = findings_path.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"cannot read findings: {exc}")
            return 2
        prompt = VERIFY_PROMPT.format(range=args.range, findings=findings.strip())
    else:
        prompt = REVIEW_PROMPT.format(range=args.range, checklist=CHECKLIST)

    code, out = _codex(prompt)
    body = out.strip()

    out_path = Path(args.output)
    if not out_path.is_absolute():
        out_path = ROOT / out_path
    out_path.parent.mkdir(parents=True, exist_ok=True)
    header = (f"# Codex review — {args.range}\n\n"
              f"- generated_at: {dt.datetime.now().isoformat(timespec='seconds')}\n"
              f"- mode: {'verify' if args.verify else 'review'}\n\n")
    out_path.write_text(header + body + "\n", encoding="utf-8")

    # The review is Traditional Chinese and can carry characters outside the console
    # codepage; printing it raised UnicodeEncodeError under cp950 and took down the
    # whole script AFTER a successful review had already been saved. The findings
    # were fine — reading them was what failed.
    _emit(body[-4000:] if body else "(no output)")
    print(f"\n[saved] {out_path}")
    if code != 0:
        print("[warn] Codex 沒有正常結束——上面的內容不是有效審查結果。")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
