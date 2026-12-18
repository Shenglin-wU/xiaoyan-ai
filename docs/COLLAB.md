# 多代理協作守則（Claude Code ＋ Codex）

本專案由**兩個各自獨立的編碼代理**共同開發：

| 代理 | 規則檔 | 角色 |
|------|--------|------|
| **Claude Code**（Anthropic CLI） | `CLAUDE.md`（權威來源） | 主實作 / 主審 |
| **Codex**（OpenAI CLI） | `AGENTS.md`（由腳本生成） | 主實作 / 主審 |

兩者**沒有內建互聯**。所謂「連動」＝**共用規則 ＋ git 隔離 ＋ 明確分工**。git 是它們之間唯一的溝通匯流排：每個代理的產出 = 一個 commit／一條 branch，另一個代理透過 git 看到並接手或審查。

---

## 0. 鐵律（凌駕一切）

1. **永遠不要讓兩個代理同時改同一份「未提交」的工作目錄。** 會互相覆蓋、製造衝突、毀掉彼此的進度。要嘛**接力**（一個 commit 完另一個才動），要嘛**各自的 worktree／branch**。
2. **CLAUDE.md 是唯一權威來源。** 改完規則後一定跑 `python scripts/sync_agents_md.py` 重生 `AGENTS.md`。**禁止手改 AGENTS.md**（它是生成檔）。CI／提交前可用 `--check` 擋住漂移。
3. **誠實回報凌駕一切**（兩份規則檔皆已載明）：不得 mock 冒充真機成功、不得假造 log／截圖／`verified`、未跑的測試要標明。

---

## 1. 單一來源：規則同步

```bash
# 改完 CLAUDE.md 後：
python scripts/sync_agents_md.py          # 重生 AGENTS.md
python scripts/sync_agents_md.py --check  # 驗證是否同步（漂移則 exit 1）
```

`CLAUDE.md` 內出現的「Claude」有兩義，腳本會正確區分：
- **「Claude Code」這個工具** → 在 AGENTS.md 改稱 Codex
- **「Claude」這個 LLM 供應商**（小言產品支援 Claude / OpenAI / OpenRouter / Gemini 當大腦）→ **保留不動**

---

## 2. 三種協作模式

### 模式 A — 一個寫、一個審（**預設、最推薦**）

小言最大的風險不是「寫得慢」，而是「偷偷違反那一大堆鐵律」——而**這正是另一個代理最容易抓到的盲點**。

```
代理甲：實作一個 slice → 跑測試 → git commit
代理乙：git log / git show 該 commit → 對照 §4 審查清單獨立審查
        → 通過則接著做下一個 slice；不通過則回報具體違規行+證據
```

兩者輪流當對方的紅隊。審查者**不改對方的 commit**，而是回報問題讓原作者修，保持責任清楚。

### 模式 B — 並行分支（兩條獨立功能線）

用 git worktree 讓兩個代理在**不同資料夾、不同 branch**，完全不撞檔：

```bash
# 主目錄留給 Claude Code（branch: master 或 feature/claude-*）
# 另開一個給 Codex：
git worktree add ../newxiaoyan-codex -b codex/work
```

Codex 在 `..\newxiaoyan-codex` 跑它的 branch，各自 commit，最後合併。
**注意**：兩條 branch 若都動到同一核心檔（loop/router/registry），合併時要人工審衝突——所以分支前先約好各自負責的模組。

### 模式 C — 接力（你當調度）

兩個終端各開一個代理，甲做完 commit、乙 `git pull`／`git rebase` 接著做。最簡單，但要你盯交棒點。

---

## 3. 交棒協定（commit 即介面）

代理之間靠 commit message 交接，必須讓對方光看 `git log` 就能無縫接手。沿用本專案現有風格（type(scope): 中文摘要 + 量化結果）：

```
feat(news): 列清單分層聰明——標題層 LLM 篩選排序（剔離題、主軸前排）

WHO:    Claude Code
WHAT:   <改了哪些檔、為什麼>
TEST:   unit ✅ / integration ✅ / 真機 ⚠️未跑(原因)
RISK:   <尚未完成、已知風險>
NEXT:   <建議下一個代理接手做什麼>
```

`TEST` 與 `RISK` 必須誠實——這是另一個代理決定「能不能接著蓋上去」的依據。

---

## 4. 互審清單（審查者必跑）

審查對方的 commit 時，逐項對照本專案鐵律（出自 CLAUDE.md「Forbidden」與工作規則）：

- [ ] **沒有第二套核心**：沒有新增 PlanRunner、第二套 agent loop、第二套 tool registry、第二套 browser runtime。
- [ ] **沒有固定流程／單站特例**：沒有 YouTube 專用流程、`name.replace("browser_", "")` 動作猜測、per-site selector。
- [ ] **沒有靜默 fallback**：工具失敗不得靜默切回舊架構；公開工具不得回 `unknown_action`／`handler_missing`／`staged_not_wired`／`vision_unavailable`。
- [ ] **沒有假成功**：`ToolResult` 的 `executed`／`verified` 反映真實後效；沒觀察到頁面/檔案/DOM 變化的動作必須 `verified=False`。
- [ ] **安全在本地，不交給 LLM**：風險判定走 `app/agent/safety.py`，不可由模型決定 allow/confirm/block。
- [ ] **工具公開門檻齊全**：新工具要有 schema＋mapper＋handler＋capability＋safety＋integration test＋manifest 證據；未完成則 `staged`／`exposed_to_llm=False`。
- [ ] **路徑動態計算**：無寫死絕對路徑；不依賴舊 `xiaoyan` 專案；`paths.assert_not_legacy()` 不被繞過。
- [ ] **測試真的有跑且誠實**：不是 mock 冒充真機；commit 的 `TEST` 欄與實際相符；新功能有對應測試。
- [ ] **沒有重複核心 / 死碼**：能走 `scripts/architecture_health_check.py`（須 exit 0）；新模組從正式進入點可達，不是 test-only/orphan。
- [ ] **UI 未被擅自重設計**：技術資訊只進「查看執行過程」；一般回覆是自然繁體中文。

任一項不通過 → 不接手，回報具體 `file:line` ＋ 證據給原作者修。

---

## 5. 每次提交前的最低驗證

不論哪個代理、哪種模式，commit 前至少跑：

```bash
.venv\Scripts\python -m pytest tests/unit            # 離線契約/loop/goal
.venv\Scripts\python scripts/architecture_health_check.py   # 須 exit 0
.venv\Scripts\python scripts/sync_agents_md.py --check       # 規則檔同步
```

涉及真機（瀏覽器/桌面/檔案）的 slice，**單元測試不替代真機驗證**——真機未跑就在 `TEST` 欄誠實標 `⚠️未跑`，不得宣稱完成。

---

## 6. 啟動 Codex 在自己的 worktree（模式 B 範例）

```powershell
# 1) 從主 repo 建 Codex 的 worktree + branch（只做一次）
git worktree add ..\newxiaoyan-codex -b codex/work

# 2) worktree 不共用 .venv（git 忽略）——首次需自建環境才能跑測試
cd ..\newxiaoyan-codex
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
.venv\Scripts\python -m playwright install chromium   # 需真機瀏覽器測試時

# 3) 啟動 Codex（它會讀到同一份 AGENTS.md，git 已追蹤）
codex

# 4) 完工後合併回來
cd ..\newxiaoyan
git merge codex/work       # 或開 PR 審查後合併

# 5) 收掉 worktree（.venv 一起刪）
git worktree remove --force ..\newxiaoyan-codex
```

> Codex 的 `~/.codex/config.toml` 已對本專案設 `trust_level = "trusted"`，worktree 屬同一 repo，規則檔 `AGENTS.md` 隨之生效。
