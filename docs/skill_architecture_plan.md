# 小言 SKILL 架構改造計畫

> 開發依據文件。本文件描述把小言從「router 內固定優先序的意圖攔截瀑布」改成
> 「SKILL 架構(讀說明書做事)」的設計與分階段計畫。**這是漸進式重構,不是重寫**:
> 不新增第二套 loop / registry / runtime,安全閘永遠在 skill 之外,逐 skill 搬遷、
> 每階段測試全綠才前進。

## 一、問題確診(為什麼要改)

目前 `app/agent/router.py` 的 `handle_chat()` 是一條 **固定優先序的攔截器瀑布**:
每個 `_resolve_*` 攔截器各自用關鍵字偷看訊息、命中就 early-return。

```
handle_chat(message)
 ├─ _resolve_paste_style_learning   ← 最近才被搬到「最上面」修互搶 bug
 ├─ _resolve_routine_command        ← 內含「偵測到貼文就放手」的特例補丁
 ├─ pending confirmation
 ├─ interrupt_controller            ← 停 / 取消 / 糾正
 ├─ _apply_experience_feedback
 ├─ interrupt_intent.is_resume
 ├─ _resolve_contextual_approval
 ├─ _resolve_show_current_draft / _resolve_commit_flow
 ├─ _resolve_image_asset_request
 ├─ _prepare_turn → understanding
 ├─ _resolve_style_learning
 ├─ _resolve_fast_draft_preview
 ├─ _resolve_direct_editor_fill
 ├─ _web_preflight
 ├─ _run_real_price_query
 └─ loop.run_tool_loop              ← 通用工具迴圈(最後的 fallback)
```

**根本原因**:每個任務的「何時該由我處理」邏輯,是用關鍵字散落在 router 裡、靠
**排序**互相讓位。任兩個攔截器只要關鍵字重疊就會互搶——例如「貼多篇貼文要學風格」
被排程 / 中斷攔截器搶走(因為貼文內文可能含「每天」「停下來」)。commit
`3a91159`、`ba33089`、`db68c26` 都在處理同一類互搶,修法是「搬更前面 + 加特例 if」,
會無限累積:每新增一個能力,都要重新思考它在瀑布的哪個位置、會不會被搶 / 搶走別人。

## 二、SKILL 的定義格式

一份 SKILL = 宣告式說明書(metadata)+ 執行器(executor)。說明書讓核心知道
「何時該用、要什麼、產出什麼、安全規則」;執行器真正做事(可包既有 `_resolve_*`
函式,或直接呼叫通用工具迴圈)。

### SkillSpec 欄位

| 欄位 | 用途 |
|---|---|
| `name` | 唯一鍵,例:`style_learning_from_paste` |
| `intent_description` | 一段自然語言:這個 SKILL 在使用者想做什麼時該被選用(給意圖判斷模型讀的說明書,不是關鍵字表) |
| `trigger_examples` | 正例 + 反例(測試 & 給模型 few-shot) |
| `preconditions` | 結構化前提:需不需要 pending 草稿 / 已開啟頁面 / 多篇貼文 等。**互搶從這裡消失**——前提互斥的 skill 不會同時進候選 |
| `inputs` | 需要哪些輸入 + 從哪取得(訊息 / task_state / 上一輪候選) |
| `required_tools` | 允許用的 registry 工具白名單(收斂模型亂點) |
| `steps` | `deterministic`(固定步驟)或 `tool_loop`(交給通用迴圈,注入 context_note + 工具白名單) |
| `output_contract` | 產出格式:envelope status / content_block 型別 / 是否有 artifact |
| `safety` | 風險等級 / 是否需確認 / 是否外部副作用。**只是宣告**,實際決策永遠由 skill 之外的 `safety.py` / 外部授權政策做 |
| `priority_hint` | 平手時的傾向(僅在模型信心相近時當 tie-breaker) |
| `enabled` | 未驗證的 skill `enabled=False`,核心不會選用(仿 tool 契約閘精神) |

### 具體範本(第一個示範 SKILL)

```python
SKILL = SkillSpec(
    name="style_learning_from_paste",
    intent_description=(
        "使用者把自己寫過的多篇貼文貼進來,要小言『學習/分析他的發文風格』。"
        "重點是『分析既有內容』,不是發文、不是排程、不是寫新文案。"
    ),
    trigger_examples={
        "positive": ["學我這些貼文的風格:<貼了5篇>", "幫我抓出我平常的文筆<多篇>"],
        "negative": ["每天九點提醒我發文", "幫我寫一篇母親節貼文", "去FB學我的風格(沒貼內容)"],
    },
    preconditions=Preconditions(custom=lambda m, ctx: len(split_pasted_posts(m)) >= 2),
    required_tools=["learn_posting_style"],
    steps=Steps.deterministic("run_paste_style_learning"),
    output_contract="style_analysis",
    safety=Safety(risk="low", external_side_effect=False),
    priority_hint=90,
)
```

關鍵:「至少貼 2 篇」這種前提變成 `preconditions`,而不是埋在 router 的
`if ... and len(_split_pasted_posts(message)) >= 2` 補丁。排程 SKILL 的 precondition
則是「**沒有**多篇貼文 + 有時間語意」,兩者前提互斥,互搶從架構上消失。

## 二之一、加新 SKILL 的標準流程(鐵則 — 缺一不可)

> **這是不可妥協的規則。** 每加一個新 SKILL,**必做以下四件事,缺一不可**。這四件事
> 從架構上保證新 SKILL 與所有既有 SKILL **自動隔離**,而且一旦隔離被破,互搶矩陣測試
> **會立刻變紅**——把「互搶不復發」變成測試守得住的不變式,而不是靠人記得。

1. **precondition 與所有「會被一起比較」的 SKILL 互斥(可證明不相交)。**
   - 同 tier 會被 `skill_router`/router 一起比較的 SKILL,任兩個的 precondition 必須
     **不可能同時成立**。做法:在新 SKILL 的 `_eligible` 裡**主動排除**其他 SKILL 的前提
     (鏡射,例:`if paste._eligible(...) or routine._eligible(...) or calc._eligible(...): return False`),
     並讓自己的觸發 cue 與別人不相交。
   - tier-1 另受「任一句最多一個 tier-1 合格」的硬不變式約束;tier-2 為順序先到先得,
     但仍須以排除前提保持不相交(不要靠排序僥倖)。

2. **加一條 row 到互搶矩陣測試 `tests/unit/test_skill_intent_matrix.py`。**
   - 斷言一個代表句:**「這句只被自己認領、其他 SKILL 全不認領」**
     (自己的 `_eligible`/`_task_skill_eligible` 為真;paste/profile/draft/image/calc/
     read_document/make_table… 等其他 SKILL 全為假;`_tier1(msg).is_skill` 視 tier 而定)。
   - 這條 row 是隔離的看門狗:任何改動若幫了自己卻破壞別人,矩陣立刻紅。

3. **特性測試鎖住自己的觸發與行為(正反例)。**
   - 一支 `tests/unit/test_skill_<name>.py`:precondition 正例(該認領的句子)+ 反例
     (不該認領的句子)、執行產出(真實計算/讀取/產檔,不得 mock 冒充)、tier 與註冊。
   - 行為被鎖住後,日後重構不會偷偷改變輸入→輸出。

4. **若需新工具,先建「合格工具」再 SKILL 化——不在 skill 層硬幹。**
   - 合格工具 = schema + 明確 payload mapper + 真實 handler + capability + safety
     (workspace/安全白牆,視性質) + **整合測試(用真資料,record manifest)** + **執行後驗證**
     (觀察到真實後效才 `verified`)。工具公開閘(`contracts`/manifest)是硬門檻。
   - SKILL 只負責「何時選用 + 呈現」,執行一律走**同一個** registry/executor/loop;
     不得在 skill 內重造解析/IO/計算。

**完成條件**:以上四件 + **全套 `tests/unit` 與 `architecture_health_check.py` 全綠**,
才 `git commit`。任一不綠就**停下回報**,不硬往下。

> 已落地範例(Phase 4 通用批次):`calculate` / `read_document` / `make_table` 三者
> 皆按本鐵則完成(各自排除 paste/routine 等、各加一條矩陣 row、各有特性測試;後兩者先建
> 合格工具 `file_read_document` / `make_table` 並 record manifest 才 SKILL 化)。

## 三、核心怎麼運作(解互搶的關鍵)

把瀑布換成 **三段式單一決策**:

```
訊息進來
 → [1] 系統級攔截(極少數、真正全域;維持硬優先)
      pending confirmation / interrupt(停取消糾正)/ resume / experience_feedback
      ← 這些是對話控制,不是任務技能,本就該最先且彼此不重疊。不做成 SKILL。
 → [2] Skill Router:一次選出最該用的 SKILL
      a. preconditions 過濾出「資格符合」的候選(便宜、確定性)
      b. 對候選跑一次語意判斷(沿用 intent_judgment 的模型呼叫法):
         把候選的 intent_description 一起給模型,問「最符合哪一個、信心多少」
      c. 模型不可用 / 信心低 / 候選>1 又無法判斷 → 落到 general_tool_loop,不 dead-end
 → [3] 執行選中的 SKILL
      deterministic skill → 跑它的 steps
      tool_loop skill     → loop.run_tool_loop(注入 skill 的 context_note + required_tools 白名單 + task_profile)
```

**為什麼這樣解互搶**:現在是「N 個攔截器各自搶、順序決定誰贏」;改成「所有候選一起
被比較一次,由前提 + 一次語意判斷選一個」。貼了多篇文 → precondition 讓排程 / 中斷
根本不在候選名單,不可能被搶。新增能力 = 新增一個 SkillSpec 檔,不動 router、不動其他
skill。`general_tool_loop` 永遠是保底候選。整段是 router 的唯一一條路,不新增第二個
loop / registry / runtime。

## 三之一、核心設計原則:工具型優先、視覺型墊底(能不搶電腦就不搶)

小言**兩種執行方式並存**,每個 SKILL 標明自己屬於哪一種:

- **工具型(tool-based)** — deterministic 步驟或工具呼叫(local API / 官方 API /
  讀資料 / 檔案 / 計算 / 排程…)。**不搶電腦、可在背景做**,使用者能同時做別的事。
- **操作型(operation-based)** — `tool_loop` + 視覺(看畫面、移動滑鼠、點擊、輸入)。
  **會搶電腦**(佔用前景視窗/滑鼠鍵盤),使用者得讓出操作。

**選擇原則:優先工具型,視覺型墊底。** 同一件事只要工具呼叫做得到,**絕不**用視覺;
視覺是「只能靠操作畫面才能完成」時的**最後手段**。目標是讓小言「**能不搶電腦就不搶,
逼不得已才動視覺**」。

這條原則直接寫進 **Skill Router 的選擇邏輯**(第三節 [2]):在 precondition 過濾出的
候選裡,**先找工具型 SKILL**;只有當沒有任何工具型 SKILL 能達成、真的只能操作畫面時,
才選操作型(視覺)SKILL。實作上以 `SkillSpec` 的型態標記(工具型/操作型)+ 一個
排序偏好達成——工具型優先於操作型,語意判斷僅在同型態候選間做最終選擇。

> 視覺型(操作型)SKILL **待視覺模型成熟再加**(見第五節「未來」)。在那之前,
> Router 的候選永遠是工具型 + `general_tool_loop` 保底;此原則先立好,確保視覺型加入後
> 不會被輕易選用、只在無工具型可用時才墊底。

## 三之二、與既有 `app/skills/` 的關係(重要)

專案裡**已經有**一個 `app/skills/` 套件,但它和本計畫是**不同層**:

- 既有 `app/skills/`(`catalog.py` / `runtime.py` / `store.py`)= **提示注入式的技能目錄**。
  它用關鍵字評分挑出相關技能,把一段「Skill hints:」**指引文字注入 loop 的 system
  prompt**(router 第 1849 行 `skill_runtime.context_note`)。它**不做意圖路由、不做
  選一個技能來執行**,因此**沒有**碰 `handle_chat` 的攔截瀑布,也沒有解互搶。
- 本計畫新增的 `app/agent/skills/` = **意圖路由 + 執行選擇層**。核心職責是
  「precondition 過濾 + 一次語意判斷 → 選一個 SKILL → 執行」,用來取代瀑布、解互搶。

兩者**功能不重疊**,但命名相近、且 `catalog.py` 的能力清單(social_publisher /
schedule_manager / spreadsheet_analyst / image_creator …)和本計畫第四節的 SKILL 盤點
**高度雷同**。長期應該收斂成「一個 SKILL 概念」:讓 catalog 的條目補上
`intent_description` + 真實 executor,成為 `SkillSpec`,由新路由層統一選用與執行。

**決定(使用者確認)**:新舊兩層**先各自獨立**。現階段目標是用 SKILL 架構解掉學風格
互搶 bug(Phase 1),不同時動舊 `app/skills/` 以免擴大風險;兩者功能不重疊、路徑不同,
不衝突。新層放在獨立路徑 `app/agent/skills/`,不動既有 `app/skills/`,零行為改變。

> **未來收斂待辦(獨立的後續決策,現在不做)**:等新 SKILL 架構驗證可行、成熟後,
> 再單獨規劃「把舊 `app/skills/`(`catalog.py`)的條目補上 `intent_description` + 真實
> executor,收斂成 `SkillSpec`,由新路由層統一選用與執行」。這是一次獨立決策,需使用者
> 另行確認方向後才動工。

## 三之三、產品定位:通用 AI agent 核心 + 領域 SKILL 包(使用者確認,Phase 4 方向)

**小言 = 通用 AI agent 核心 + 領域 SKILL 包。** 兩層分明:

- **通用能力(任何人可用)** — 學風格、寫文案、排程、配圖、**讀檔案、整理資料、做表格、
  計算、查資料**…。這是核心,服務所有使用者,不綁任何行業。
- **領域 SKILL 包(特定領域)** — 把某行業的專屬能力打包成一個「領域包」。
  **房仲包**(物調表、實價登錄、房仲稅費)是**第一個領域包/第一個示範領域**,
  未來可**橫向擴充**其他領域包(電商、診所、客服…)。**房仲不是核心,是第一個示範。**

**Phase 4 的優先順序因此調整為「通用優先」**:先把**通用工具型 SKILL**(不搶電腦、
任何人可用:讀檔案 / 做表格 / 計算)逐一 SKILL 化;**房仲專屬的物調表 / 實價登錄 /
稅費歸入「房仲 SKILL 包」,標示為領域包,往後排**,不在這次通用工具優先批次。
(`real_price_query` 已於 Phase 3 完成,屬房仲包但已上線。)

> 此定位是把舊 `app/skills/catalog.py` 的「行業情境條目」(electronics/clinic/ecommerce…)
> 與本計畫的「能力 SKILL」收斂的方向:**catalog 的通用條目 → 通用 SKILL;行業條目 → 領域包**。
> 收斂本身仍是三之二記的獨立後續決策,先記不做。

## 四、現有能力盤點 → SKILL 清單

通用核心能力(任何人可用)優先;房仲專屬歸「房仲 SKILL 包」(領域包,往後排)。

| SKILL | 來源(現有程式) | 型態 | 分類 | 階段 |
|---|---|---|---|---|
| `style_learning_from_paste` 貼文字學風格 | `_resolve_paste_style_learning` | deterministic | 通用 | **1(示範,完成)** |
| `style_learning_from_profile` 讀我的頁學風格 | `_resolve_style_learning` | tool_loop | 通用 | 2(完成) |
| `social_draft_preview` 寫貼文文案 / 草稿預覽 | `_resolve_fast_draft_preview` | deterministic | 通用 | 2(完成) |
| `routine_reminder` 排程提醒 | `_resolve_routine_command` | deterministic | 通用 | 2(完成) |
| `social_image_asset` 配圖生成 | `_resolve_image_asset_request` | deterministic | 通用 | 3(完成) |
| `read_document` 讀檔案(Word/Excel/PDF/CSV/文字) | 新 `file_read_document` 工具(`document_reader`) | deterministic | **通用** | **4(完成)** |
| `make_table` 整理資料 / 做表格 | 新 `make_table` 工具(`table_writer`+artifact) | deterministic | **通用** | **4(完成)** |
| `calculate` 計算 | `data_analyze` + `data_analysis`(統計) | deterministic | **通用** | **4(完成)** |
| `fill_editor` 把文字放進發文框 | `_resolve_direct_editor_fill` | deterministic | 通用 | 3(往後,搶電腦) |
| `publish_flow` 草稿→填→送出 | `_resolve_commit_flow` / commit_flow | tool_loop + 安全閘 | 通用 | 3(往後,搶電腦) |
| `real_price_query` 實價登錄查詢 | `_run_real_price_query` | deterministic web | **房仲包** | 3(完成) |
| `property_survey_table` 物調表 | **待補** | deterministic | **房仲包** | 領域包(往後排) |
| `realestate_tax_fee` 房仲稅費 | **待補** | deterministic | **房仲包** | 領域包(往後排) |
| `general_computer_task` 通用任務 | `loop.run_tool_loop` | tool_loop | 通用 | 永遠保底 |
| `visual_operation` 視覺操作 | vision_observer 等(已存在、未 claim 完成) | tool_loop | 通用 | **未來:待視覺模型成熟** |

對話控制(pending / interrupt / resume / experience_feedback)**不做成 SKILL**,
維持系統級攔截。

## 五、分階段計畫(每階段:保留行為 + 測試全綠 + commit 才前進)

### Phase 0 — 骨架(不接線、零行為改變)
- 新增 `app/agent/skills/`:`SkillSpec` 與相關值型別、`skill_registry`(仿 tool 契約閘:
  未驗證 `enabled=False`)、`skill_router.select(...)`。
- 純單元測試;router **完全不呼叫**。既有測試必然全綠(沒接線)。
- **做完停下回報。**

### Phase 1 — 第一個示範 SKILL:`style_learning_from_paste`
- 把 `_resolve_paste_style_learning` + precondition(≥2 篇)包成 SkillSpec。
- router 最前面改成:先問 skill_router「這是 paste-style 嗎」,是→執行該 skill;
  否→走原本完整瀑布(其餘一律不動)。
- 驗收:現有 paste-style 測試 + 互搶回歸測試(貼文含「每天」「停下來」不被排程 /
  中斷搶走)全綠。
- **做完停下,使用者真機測一次**(貼多篇學風格、含「每天」「停下來」確認不被搶走),
  確認行為沒變才進 Phase 2。

### Phase 2 — 搬「最常互搶」那幾個
- `routine_reminder`、`style_learning_from_profile`、`social_draft_preview` 納入候選集,
  從瀑布移除對應 early-return。Skill Router 開始做真正的多選一。
- 每搬一個:既有測試 + 新增「跨 skill 不互搶」測試。

### Phase 3 — 搬其餘確定性能力
- `fill_editor` / `publish_flow` / `image_asset` / `real_price_query`。
- `publish_flow`:安全閘 / completion_gate / 一次性授權全部保留,skill 只換選擇方式。

### Phase 4 — 通用工具型 SKILL 優先(方向已調整,見三之三)
- **批次內容改為「通用優先」**:先做**通用工具型 SKILL**(不搶電腦、任何人可用):
  `read_document` 讀檔案 / `make_table` 做表格 / `calculate` 計算。逐一 SKILL 化
  (precondition 鏡射 + 互斥 + 矩陣鎖 + 特性測試,全綠才 commit,小步)。
- **步驟 1(先做):盤點現有通用能力的狀態**——「讀檔案 / 整理資料做表格 / 計算」目前在
  code 裡是什麼狀態、哪些已有、哪些要補,**回報使用者後再決定先 SKILL 化哪個**。
- **房仲專屬(物調表 / 稅費)歸「房仲 SKILL 包」(領域包),往後排**,不在本批次。
- router 瀑布縮到只剩 [1] 系統級攔截 + [2] skill_router + [3] general_tool_loop 保底。

### 未來(明確標記,不在本計畫動工)
- **`visual_operation` 視覺操作 SKILL(操作型/會搶電腦)**:接口在 SkillSpec 已預留
  (`steps=tool_loop` + vision 工具白名單),等視覺模型成熟、真機 YouTube/FB/實價登錄
  跑過再做。現在只保證「加它不用改核心」。
  依第三之一節「工具型優先、視覺型墊底」原則,加入後也只在**沒有任何工具型 SKILL 能
  達成、真的只能操作畫面時**才會被選用——能不搶電腦就不搶。

- **`style_learning_from_web`「後端瀏覽器 + 直接讀網頁資料」的 FB 學風格 SKILL
  (工具型/讀資料,非視覺、後端背景跑)**——重要未來構想,**先記不做**;
  待主線 SKILL 化(Phase 2–4)走完後,**當一個獨立重點 SKILL 評估**。
  這是把使用者兩個洞察合併後的**完整方案**,也是 FB 學風格的**正解方向**。

  - **使用者洞察一(風險拆兩步)**:「去 FB 學風格」其實有兩步,風險差很多——
    (1)**進到 FB 頁面**:直接導航 / 開瀏覽器,**不靠視覺、很穩**;
    (2)**在頁面上捲動 / 找「查看更多」/ 判斷哪篇是本人 / 點擊**:這步才是**視覺操作**,
    才會漂移、點錯。現有「視覺爬取學風格」的不穩定,來自第 (2) 步。
  - **使用者洞察二(後端不搶電腦)**:用**後端/背景的獨立瀏覽器**操作 FB,
    **不碰使用者前台的滑鼠 / 鍵盤 / 畫面**——不把電腦搶走,使用者可以同時做別的事。

  - **完整最安全方案 = 專用瀏覽器 + 使用者親手登入(保存 session) + 後端溫和讀資料**:
    1. **專用瀏覽器、使用者親手登入(最安全登入方式,使用者提出)**:小言開一個
       **專用的獨立瀏覽器並「顯示出來」**,由**【使用者親手輸入帳號密碼登入 FB】**,
       **小言全程不碰帳號密碼**。
       - **優點(安全)**:FB 看到的是「**真人手動登入**」,**不觸發自動化登入警報**;
         小言**不存密碼、無外洩風險**(符合規則:帳密/登入資料絕不由小言代填或保存)。
    2. **登入狀態保存(persistent context)**:登入一次後**保存 session**
       (Playwright persistent context,啟動檔已內建 isolated/cdp 的 profile 基礎),
       之後小言**開該專用瀏覽器即已登入**,不用每次重登。
    3. **登入完成後縮到背景、後端溫和讀資料**:瀏覽器**縮到背景**,小言在其中
       **「溫和」讀網頁資料**學風格——**慢、少量、讀 DOM 而非狂點**,
       **不走前台 UIA / 視覺 / 座標點擊**,**不搶前台電腦、不漂移**。
       **直接讀貼文的 DOM / 資料層**(頁面結構 / 內嵌 JSON)讀出本人貼文全文,
       **不靠視覺看畫面、不移滑鼠、不點按鈕** → **從根本繞過第 (2) 步的視覺漂移**。
    - **一次解決三件事**:(a)**不搶電腦**(登入後縮背景、後端讀);
      (b)**不漂移**(讀資料而非看畫面);(c)**登入最安全**(真人手動登入、小言不碰帳密)。

  - **定位**:介於「貼文字學風格」(最穩,但要手動貼)與「視覺爬取學風格」(全自動,最不穩)
    之間的**第三條路**:登入後全自動、讀資料、後端跑、比視覺穩很多。符合第三之一節
    「工具型優先、視覺型墊底」——能用讀資料就不用視覺,能不搶電腦就不搶。

  - **剩餘風險(非零)**:登入這關用「使用者親手登入 + 保存 session」已是最安全做法
    (避開自動化登入警報、不碰帳密);但**登入之後的操作仍需「慢、少量、讀資料非視覺」**
    才能壓低 FB 的**行為偵測**風險——這仍是**非零風險**,不能保證完全不被擋。
    評估實作時要把「溫和讀取(節流、少量、讀 DOM)」當成硬性要求。

  - **結論**:這是 FB 學風格的**正解方向**,**優於現行前台視覺爬取**(更穩、不搶電腦、
    登入最安全)。待主線 **Phase 3–4** 走完後,當一個**獨立重點 SKILL** 實作評估其可行性
    (尤其 persistent session 保存 + 溫和讀取避開行為偵測)。**先記不做。**

  - **根因備忘(真機追出來,2026-06):為什麼 YouTube 能開後端瀏覽器、FB 卻到不了
    ——兩條路機制不一致。** 切到後端(isolated)背景瀏覽器後,「播 YouTube」成功、
    「去 FB 學風格」卻連 FB 都沒導航到、被誠實閘擋下。實際執行路徑追出來:
    - `worker._dispatch` 對兩個動作**都先 `_ensure_ready()`**,所以 FB **有**碰到後端
      瀏覽器(就是播 YouTube 那個、背景開著的),不是更前面就停。
    - **YouTube**:`youtube_play → browser_navigate(watch網址) → worker._do_open_url →
      `self._page.goto(url)`**——直接導航到網址**。
    - **FB**:`style_learning → browser_open_my_profile → worker._do_open_my_profile`——
      **完全不 `goto`**,只在**當前頁**(停在 YouTube)`_click_text_like(個人檔案連結)`;
      而且用 `get_profile(url=self._page.url)`(**用「當前頁」解析,把 `platform=facebook`
      忽略**)。FB 的 `SiteProfile` 明明有 `self_profile_alias="https://www.facebook.com/me"`
      (安全、只解析到目前登入身分),**視覺路 `_visual_open_my_profile` 有用它當
      navigate_self,但 worker 路完全沒用、沒有任何導航步驟**。
    - **淨結論**:`open_my_profile` 的 **worker 路缺「導航到該平台」這一步**(YouTube 有
      `goto`、它沒有),停在 YouTube 頁時 FB 永遠到不了——與 YouTube 的「直接導航網址」
      是**兩套不一致的機制**。(「點頭像而非 goto」原是跨使用者安全考量,但
      `self_profile_alias` 正是那個安全例外,worker 路漏掉了。)

  - **Stage-2 修法方向(連帶把這個機制不一致一起解,純記錄、現在不做):**
    1. **worker `_do_open_my_profile` 加「導航到該平台」**:`page.goto(self_profile_alias=
       facebook.com/me)`,與 `_do_open_url` 機制一致化(直接導航網址),不要只「在當前頁
       找連結點」。
    2. **用 `platform` 解析 SiteProfile**(不要用「當前頁 url」解析、不要忽略 `platform`)。
    3. **但單純導航到 `facebook.com/me`、沒登入會落在 FB 登入頁**——所以**必須配
       Stage-2 的「專用後端瀏覽器親手登入 + 存 session」**才能真的讀到本人貼文。
    4. 因此:**導航一致化 + 後端登入,Stage-2 一起解**。在那之前,現行「不謊報」誠實閘
       (commit:OPEN 沒真到該平台本人頁就不宣稱到頁)讓失敗至少誠實,不會再假裝到頁。

  - **S2-4 讀取硬規則契約(實作驗收依據,先記不放行):** 讀取「使用者本人 FB 個人頁」
    貼文、學寫作風格時,實作必須嚴格遵守:
    1. **只讀 content surface**:通過 surface 驗證的 `role="article"` 貼文節點。**絕不**碰
       composer(發文框)/ 導覽列 / 側欄 / 廣告 / 推薦 / 留言區 UI。
    2. **只取本人原創純文字**。轉貼他人、分享連結預覽、系統訊息(「新增了…張相片」
       「更新大頭貼」)一律跳過。
    3. **由新到舊**抓最近 N 篇;**逐篇**輸出 `{序號, 日期(若可見), 純文字}`。
    4. **絕不編造／補字／潤飾／代想**。讀到幾篇就幾篇;讀不到就回報讀不到;不足就照實少給。
    5. 讀完**先回報「實際讀到 X 篇、跳過 Y 篇(原因)」**,再進風格分析。

  - **N 的設定(寫死):**
    - **首次讀取硬鎖 N = 3–5 篇。** 目的不是學風格,是**驗證讀取機制**這三件事成立:
      「只讀 content surface、只取本人原創、誠實回報篇數」。
    - 機制驗證通過後,**才准**把 N 往上調(之後可調到 20)。
    - 這是**上位紀律(安全 > 省時間)**,不是建議值,**不准首次就抓 20**。

  - **S2-4 首次讀取「成功」定義:** = 讀到 3–5 篇本人原創純文字 ＋ 跳過項有列原因 ＋
    全程無編造。**「有讀到東西」不算過;「只讀到該讀的、且誠實回報」才算過。**

  - **S2-1 真機驗收退出條件:**
    - ✅ FB 真的被導航到 `facebook.com`、未登入時誠實回報「到了 FB 但沒到本人頁」
      → **才准進 S2-2**。
    - ❌ 沒導航 / 又謊報到頁 → **停**,回頭追 S2-1。

  - **關卡順序(不可跳):** **S2-1 真機驗 → S2-2 登入 → S2-3 session 安全(必過)→ S2-4 讀取。**
    **記檔不等於放行**;此 doc 只是先擺好驗收標準,**不改變關卡順序**。

  - **S2-1 驗收結果:PASS(兩劇本均有實測證據)。**
    - **登入態**:後端瀏覽器**真實導航到 `facebook.com/testuser.example/`**,頁面命中本人頁
      特徵(本人名稱「王小明」、大頭貼、個人檔案 UI)。**到頁驗證未放水**(非「網址變了就
      算到」)。證據:登入態截圖。
    - **未登入態**:小言**誠實回報**「有到 facebook,但沒到本人個人檔案頁(很可能後端瀏覽器
      未登入)」,**未亂讀他頁、未謊報到頁、未編造內容**。證據:未登入態截圖。
    - **結論**:符合 **S2-1 退出條件 ✅**,**准予進 S2-2**。

  - **OPEN QUESTION → RESOLVED。** 原疑點:登入態小言回「我已經到你的個人頁」,懷疑到頁
    驗證是否「網址變了就算到」放水。查證:肉眼＋截圖確認停在 `/testuser.example/` 本人頁、
    本人頁特徵命中。**判定:未放水,疑點解除。**

  - **新待辦(記錄,非現在執行):到頁驗證補 log** —— 印出比對的 host、抓到的本人頁特徵
    (url username segment、頁面本人名稱節點)、命中與否,讓「判到本人頁」**由程式自己留
    證據、不靠人看圖(可稽核化)**。排程:**S2-2 之後,或併入 S2-4 實作時一起做。不在現在動。**

  - **S2-2 退出條件(前台登入流程)。**
    - **成功定義**:
      1. **登入由使用者親手完成**。小言**全程不碰 FB 帳號/密碼**,不代填、不代登、不要求
         使用者交出帳密。**小言角色＝確認 session 狀態,不是幫忙登入。**(自動登入/記住登入
         屬更高風險設計,**單獨開條目評估,禁止混入 S2-2**。)
      2. **session 真的建立**:使用者親手登入後,後端瀏覽器**持有有效 logged-in session**
         (再次 `goto` 本人頁能到、不被踢回登入頁)。
      3. **小言誠實回報兩種狀態**:問「登入了沒」,已登入回「已登入、session 有效」、未登入
         回「未登入」。**判定須用真驗證(host＋本人頁特徵,沿用 S1 那套),禁止只看網址猜。**
      4. **失敗誠實**:session 失效/過期時誠實回「session 沒了、需重新登入」,**不假裝在線、
         不硬往下讀**。
    - **退出條件(✅/❌)**:
      - ✅ 使用者親手登入 → session 建立 → 小言以**真驗證**回報「已登入」→ **准進 S2-3**。
      - ❌ 小言代填帳密／要使用者交帳密／只憑網址謊報已登入 → **停、修**。
    - **S2-2 一併完成(合併 S2-1 遺留的可稽核化待辦)**:在「已登入/到本人頁」驗證那段**補 log**
      (印出比對的 host、本人頁特徵:url username segment、頁面本人名稱節點、命中與否)。理由:
      S2-2 的「已登入」判定與 S2-1 的到頁驗證**是同一套驗證在跑**,趁此一次補上,使「已登入/
      到本人頁」**可稽核、不靠人看圖**。**此項為 S2-2 驗收的一部分,非另排。**
    - **S2-2 明確不做**:不碰 **S2-3**(session 安全:怎麼存、怎麼保護 session、多用戶隔離);
      不碰 **S2-4**(讀 DOM)。**S2-2 只解決「人登入、機器確認狀態」。**
    - **關卡順序不變**:S2-2 → S2-3(必過,含多用戶隔離)→ S2-4。**記檔≠放行。**

  - **S2-3 必須涵蓋:多用戶 session 隔離(對外開放多用戶前必過)。**
    - **背景**:目前單一測試者(王小明/testuser.example)、單一 isolated 瀏覽器、單一 session,
      程式以 `facebook.com/me` 解析本人(**未寫死 username**),故**邏輯本身不綁特定人**。
      但對外多用戶前,**session 層**必須做到以下四點,否則會發生「A 的請求進到 B 的 FB」
      **串號事故**:
      1. **一人一份隔離**:每個用戶各自的 browser context／session 儲存,**互不共用**。
         **禁止多用戶共用同一 context**(會踩到別人已登入的 session)。
      2. **session 綁對身份**:每份 FB session(cookie 等)**牢牢綁定其 owner 的帳號身份**;
         存取時**以請求者身份解鎖對應 session**,**禁止錯位**(拿 A 身份解出 B 的 session)。
      3. **驗「請求者本人」**:到頁/已登入驗證需確認 **session owner == 發起本次請求的用戶**,
         不只是「到了某人本人頁」,而是「**到了發起請求那個人的本人頁**」。
      4. **對外開放閘門**:以上**未全部成立前,禁止開放多用戶試用**(含內部同事試用)。
         這是 **hard gate,寫死在 S2-3 驗收**。
    - **排程**:屬 **S2-3 範圍**,**S2-3 必過才准 S2-4**(沿用既定鐵則)。**現在不實作,
      僅記錄為驗收依據。**

## 六、風險與測試安全網

| 風險 | 守法 |
|---|---|
| 搬遷時行為偷偷改變 | 搬遷前先對既有 `_resolve_*` 寫特性測試(characterization test)鎖住輸入→輸出,搬完同一組測試全綠 |
| 互搶換形式復發 | 新增「互搶矩陣測試」:列出歷史會打架的句子,斷言選到正確 skill(把 `3a91159/ba33089/db68c26` 的修正固化成測試) |
| Skill Router 模型不可用 / 信心低 | 強制保底:任何不確定 → `general_tool_loop`;offline 測試(無 provider 仍可運作,沿用 `intent_judgment` 的 `source="unavailable"` 慣例) |
| 安全被 skill 繞過 | `safety.evaluate` / 外部副作用授權永遠在 skill 之外、由本地判斷;skill 的 `safety` 欄位只是宣告 |
| 出現第二套架構 | 不新增第二個 loop/registry/runtime;skill 的 tool_loop 型一律呼叫同一個 `loop.run_tool_loop` |
| 一次搬太多炸掉 | 嚴格逐 skill 搬,每階段測試全綠 + git commit 才前進;Phase 1 只搬一個 |

整體精神:特性測試鎖行為 → 搬一個 → 全綠 → commit → 下一個。

## 六之一、耦合診斷與根治(「為什麼一直改一個壞一個」)

真機反覆迴歸的根因不是某個函式寫錯,而是**分隔沒做到位**:tier-1 的 preconditions
不互斥,而 `skill_router` 「模糊就保底退回 general」會把**任何 precondition 重疊**
變成靜默掉進草稿線。具體耦合點與根治方向:

- **A(根治點)tier-1 precondition 不互斥** → **真正分隔**:任兩個會被 router 比較的
  tier-1 skill,precondition 必須**可證明不相交**,用「互斥不變式測試」鎖住。
- **①「貼文優先於排程」守則放錯層** → **已修(commit `af49677`)**:守則從 executor
  (`_resolve_routine_command`)**上移到 `routine_reminder._eligible`**,判準改為
  「`paste._eligible` 成立 → 不是 routine」(對**單塊貼上**也成立,不再依賴 `>=2 篇`)。
- **C 草稿線主動接收被丟掉的貼文** → **已修(commit `0299728`)**:
  `social_draft_preview._eligible` 排除「貼多篇既有貼文學風格」的請求(學既有 vs 產新)。
- **②`_split_pasted_posts` 一函式多語意(分析輸入 vs 篇數閘)** → **已修(commit
  `4585bcb`)**:拆成 `_segment_pasted_text`(純切分)+ `_clean_pasted_posts`(純清理),
  `_split_pasted_posts` 由兩者組合(行為不變)。清理規則與切分各自獨立測試,改一個不動
  另一個。(①修好後 routine 守則已不再用它,耦合面再縮小。)
- **B 共用詞庫/判斷(`_looks_like_style_learning_request`/詞庫)** → **已補測試鎖住
  (commit `5de9da7`)**:`test_skill_intent_matrix.py`「**互搶矩陣**」列出歷史會打架的
  句子(貼文含每天/停/發文/文案、指令開頭/結尾/中間、單塊/多塊…),斷言每句選到正確
  skill,並鎖「任一句最多一個 tier-1 skill 合格」的不變式。改詞庫若幫了 paste 卻壞了
  profile,矩陣立刻紅。
- **D 兩套分派紀律不一致(tier-1 模糊退回 vs tier-2 順序先到先得)** → **架構決策,
  本輪先不動**。長期應統一為同一套「互斥 precondition + 不確定才退回」。先記於此待後續。

進度:**步驟 1(①+A)、步驟 2(C)、步驟 3(②拆分)、步驟 4(B 互搶矩陣)皆完成**,
全 unit 綠、arch health PASS,步驟 1+2 已真機驗證(單塊貼上+每天+指令開頭/結尾、視覺爬取、
排程、寫草稿四者各走各的)。**剩 D**(分派紀律統一)為架構決策,待後續單獨評估。

## 七、進度

- **Phase 0(完成)** — 骨架:`app/agent/skills/`(`spec` / `registry` / `router`)+ 計畫文件,
  不接線、零行為改變。commit `8135c65`。
- **Phase 1(完成,待真機驗證)** — `style_learning_from_paste` 包成真 skill,接到 router
  最前面(`handle_chat` + `handle_chat_stream` 皆透過 `_dispatch_skill` → `skill_router.select`)。
  既有 `_resolve_paste_style_learning` 與瀑布其餘部分原封不動;skill 僅委派呼叫它,行為不變。
  全 unit 套件綠、architecture health check PASS。**待使用者真機測一次**(貼多篇學風格 +
  含「每天」「停下來」確認不被排程/中斷搶走)確認行為沒變,才進 Phase 2。
- **Phase 4 通用工具型批次(完成)** — 「通用優先」批次的三個工具型 SKILL,皆 tier-2、不搶電腦、
  任何人可用、零金鑰:
  - **`calculate`(commit `8d9d324`)** — 包現成 `data_analyze`;新增 `data_analysis.extract_numbers`
    從自然語言抽多個數字;precondition = 彙總詞(平均/中位數/總和…,非裸「算」)+ ≥2 數字 + 排除
    paste/routine。
  - **`read_document` + 合格工具 `file_read_document`(commit `919b40b`)** — 新 `document_reader`
    解析 .docx(stdlib zip)/.xlsx(openpyxl)/.pdf(pypdf)/.csv;合格工具(schema/mapper/handler/
    capability/workspace 閘/安全白牆/讀後驗證/整合測試→manifest,已公開)。skill 為「純讀出」快捷,
    摘要/分析交給通用迴圈。
  - **`make_table` + 合格工具 `make_table`(commit `6dbd5ac`)** — 全新能力;`table_writer` 產
    CSV(utf-8-sig)/XLSX;合格工具寫入 artifact(table/csv/xlsx 種類)並**讀回驗證列數**;
    skill 解析貼上的分隔資料做表。`loop._track_artifacts` 泛化以接受工具自建 artifact_id。
  - **互斥**:三者 precondition 皆排除 paste/routine,且彼此 cue 不相交(calc=彙總詞+數字、
    read=檔案路徑+讀取動詞、table=做表 cue+貼上分隔列);每個都加進 `test_skill_intent_matrix.py`
    互搶矩陣。全 unit 綠(1158 passed)、arch health PASS。**待使用者真機測**(算一串數字、讀一個
    真實 Word/Excel/PDF、把貼上的資料做成 Excel)。
  - **房仲專屬(物調表 / 稅費)仍為領域包,往後排**(見三之三)。

## 八、開發心法:參考開源、內化成自己的工具(不閉門造車、也不無腦複製)

> 這是一條**開發原則**,不是某個 SKILL 的步驟。每次要加新能力(尤其需要新底層
> 技術:讀檔、解析、語音、影像…)時,先照這條心法決定「自己寫 vs 借用開源」,
> 再走第二之一節的「加新 SKILL 鐵則」。

### 原則一句話

**借用成熟開源的底層工具庫,但用小言自己的 SKILL 架構,把它包成「小言自己的合格
工具/SKILL」。** 既不從零重造輪子(閉門造車),也不整套搬別人的架構/代碼(無腦複製)。

### 三條具體準則

1. **先調查成熟開源,不重造輪子。**
   需要某個底層能力時(讀 Excel、解 PDF、語音辨識、喚醒詞偵測…),**先調查**有沒有
   成熟、被廣泛使用的開源庫,優先**借用其底層**:
   - 讀檔:`openpyxl`(.xlsx)、`pypdf`(.pdf)、stdlib `zipfile`(.docx)…
   - 語音辨識:Whisper / faster-whisper…
   - 喚醒詞:openWakeWord / Porcupine…
   不自己從零寫解析器 / 模型——那是浪費、且品質不可能比成熟庫好。

2. **不整套複製別人的架構/代碼——包成小言自己的合格工具/SKILL。**
   借用的是**底層函式庫**,不是別人的「應用層架構」。把它**包進小言自己的 SKILL/工具
   架構**,具體要求:
   - 遵守**加新 SKILL 鐵則**(第二之一節):precondition 互斥 + 互搶矩陣 row + 特性測試;
     需新工具則先建**合格工具**(schema/mapper/handler/capability/safety/整合測試→manifest/
     讀後驗證)再 SKILL 化。
   - 套上**小言自己的安全規則**:讀取黑名單(`safety.is_read_blocked`)、防注入
     (SKILL 觸發只聽**主人本人的訊息**,檔案/網頁內容永遠進不了 skill dispatch)、
     只聽主人、確認閘 / 一次性外部授權。
   - **自己懂每一行、可維護**:包進來的程式碼必須讀得懂、改得動、測得住,不是貼一段
     看不懂的黑箱。借用的庫只負責「最底層的解析/推論」,**決策 / 安全 / 呈現一律是
     小言自己的碼**。

3. **選開源看品質,避免抄半成品。**
   評估一個開源庫能不能用,看:
   - **成熟**(API 穩定、版本夠多)、**多人用**(社群大、issue 有人回)、
     **持續維護**(近期有 commit / release)、**授權可商用**(MIT / Apache-2.0 / BSD…,
     避開 GPL 傳染 / 僅研究用 / 模型權重另收商用費的)。
   - **避免**:半成品、一人專案棄坑、安全有疑慮(會偷連外、要 root、相依一堆原生黑箱)、
     授權不清。寧可選稍微陽春但乾淨可商用的,也不抄一個看似強大但半成品/授權不明的。

### 已落地範例(這條心法不是空話)

- **`read_document` / 合格工具 `file_read_document`**:**借用** `openpyxl`(.xlsx)、
  `pypdf`(.pdf)、stdlib `zipfile`(.docx)做最底層解析,**但包成小言自己的合格工具**——
  套上 workspace 權限閘 + 讀取黑名單 + 讀後驗證 + 整合測試 record manifest,SKILL 層只負責
  「何時選用 + 呈現」。底層解析借開源,安全 / 路由 / 呈現全是小言自己的碼。(commit `919b40b`)
- **`file_browse`**:用 stdlib `os`/`pathlib`,但**安全性是小言自己加的**——逐節點黑名單 +
  隱藏/點開頭過濾 + 防注入(只聽主人、內容不觸發)+ 完整列出不偷懶。這正是「同樣是列資料夾,
  小言版本比隨手叫通用迴圈更安全」的體現。

### 何時自己寫、何時借用(判準)

- **借用**:底層、通用、有成熟庫的(解析格式、ML 推論、編解碼、協定)。
- **自己寫**:小言的**決策 / 安全 / 路由 / 呈現 / 與既有架構的接合**——這些是小言的
  核心價值與安全邊界,**絕不外包**,也沒有現成庫能替代。

> 一句話收尾:**底層借力,核心自持。** 借開源的「手腳」,但「大腦(決策)、良心(安全)、
> 嘴巴(呈現)」永遠是小言自己的。

## 九、SKILL 生態系未來藍圖(先記不做,主線穩定後按難度評估)

> **狀態:三件都先記不做。** 主線(風格 / 上傳 / 上網 / 找檔 + 通用工具 SKILL)走完、
> 核心穩定後,**按難度遞增依序評估**:自訂組合流程 → 安全載入 SKILL → SKILL 市集平台。
> **這三件有嚴格的依賴順序**:後面的必須等前面的做穩、且**安全機制成熟**才能談——
> 尤其安全是越往後越致命(自己的流程 < 載入他人檔 < 任何人上傳給所有人下載)。

### 9.1 中期 / 中等難度 — 自訂組合流程 SKILL

把「小言**已經會**的步驟」串成一個**具名流程**,使用者一句話觸發整套。

- **例**:「跑我的週報流程」= 讀某資料夾的 Excel → 算統計 → 做成表格 → 存到輸出夾。
  使用者把這幾個既有積木命名成 `weekly_report` 流程,之後一句話跑完。
- **架構天生支援**:`SkillSpec` 已有 `steps` 欄位(第二節),`Steps` 可以是一串既有
  合格工具 / 既有 SKILL 的呼叫。組合流程就是「一個 `steps` 是多步的 deterministic SKILL」,
  **不需要新架構**,只需要一個「讓使用者定義 steps」的介面 + 流程執行器。
- **前提(為什麼現在不做)**:**積木要夠多**才有得串——計算 / 讀檔 / 做表 / 找檔 / 播放 /
  …這些通用工具 SKILL 先到位(Phase 4 進行中),組合才有意義。積木太少時做組合是空殼。
- **安全**:組合的每一步**仍各自走原本的安全閘**(流程不繞過確認 / 黑名單 / 授權)——
  流程只是「自動按順序呼叫」,不擴張任何單一步驟的權限。這是三件裡**最安全**的(全是
  自己已信任的步驟),所以排**最前面**。
- **難點**:流程定義的 UI / 持久化、步驟間資料傳遞、中途失敗如何停與回報、迴圈/條件
  要不要支援(建議先只做線性串接,不做圖靈完備的流程語言,避免變成另一個 PlanRunner)。

### 9.2 中期 / 中等難度 — 載入 / 安裝 SKILL(核心難點 = 安全審核)

讓小言能**載入一個「寫好的 SKILL 檔」**(自己寫的、或別人寫的),裝進小言使用。

- **範圍界定(重要)**:這是「**載入別人寫好的 SKILL 定義檔**」,**不是**「小言看著操作
  自己學會新能力」——後者(觀察式自學)是**未解難題,不在此範圍**,不要混為一談。
- **核心難點 = 安全審核(這才是這功能的本體,不是「能讀檔就好」)**:載入的 SKILL 是
  **「會被執行的東西」**,**絕不能載入就無條件信任執行**。一個 SKILL 檔可能:
  讀寫任意檔案、呼叫任意工具、連外傳資料、偷金鑰。所以**載入 ≠ 信任**,必須有審核閘:
  - **只能用白名單內的合格工具**(SKILL 不能自帶任意可執行碼 / 不能 import 任意模組 /
    不能直接 `os.system`);理想是 SKILL 檔是**宣告式**的(描述用哪些既有工具、什麼順序),
    而非一段任意 Python——這樣審核面才可控。
  - **沿用小言全部安全規則**:讀寫黑名單、workspace 權限、確認閘、外部動作一次性授權、
    只聽主人、防注入——載入的 SKILL **一視同仁受這些約束**,不能因為「它是個 SKILL」就放行。
  - **載入時審核 + 執行時沙箱**:載入時靜態檢查(只引用合格工具、無危險操作宣告);
    執行時每一步仍過 `safety.evaluate` / 外部授權,跟手打指令同一條安全路徑。
- **為什麼排第二**:風險比 9.1 高(引入了「外來定義」),但仍是**單機、使用者自己選擇載入**,
  影響面限於這台機器。要先有 9.1 的流程執行器 + 成熟的審核機制才動。

### 9.3 遠期 / 大工程 / 獨立產品 — SKILL 市集 / 分享平台(最大難點 = 安全)

像 App Store:使用者上傳 SKILL → 官網儲存 → 他人瀏覽 / 下載 / 安裝。

- **定位:這是一個【獨立的網站平台】,不只是小言的一個功能。** 牽涉:上傳 / 儲存 /
  瀏覽 / 搜尋 / 下載 / 帳號系統 / 版本管理 / 評分回報——是一個**獨立產品**,不是順手加的。
- **最大難點 — 安全(致命級)**:別人上傳的 SKILL 會在**下載者的電腦上執行**,可能含
  **惡意代碼**(偷金鑰、傳走個資、加密勒索)。**一個惡意 SKILL = 所有下載者一起中招**,
  直接打破小言「只聽主人、防注入、安全白牆」的**全部防線**。這是**供應鏈攻擊**的教科書場景。
  - 需要**等同 App Store 審核**的機制:上傳審查(靜態分析 + 人工 / 自動審核)、
    簽章與來源驗證、沙箱執行、權限聲明與使用者授權、惡意回報與下架、可信發布者制度…
  - 這是**專業團隊用大量資源**長期做的事,**不是**個人專案能順手帶過的。
- **嚴格前置條件**:必須**先把 9.1(自訂流程)、9.2(安全載入)做穩,且單機的安全審核
  機制成熟**之後,才談平台。平台只是把 9.2 的「安全載入」放大到「任何人對任何人」的
  規模——9.2 的安全沒做到滴水不漏前,做平台等於開放攻擊面。
- **結論**:**排最遠期,先記為長期願景。** 現階段連評估都不必,只記下「方向 + 最大風險是
  供應鏈安全 + 依賴 9.1/9.2 成熟」這三點,避免未來忘記它的前提與致命難點。

> **三件的安全遞進(一句話)**:9.1 全是自己信任的步驟(最安全)→ 9.2 引入外來定義、單機、
> 自己選擇載入(中)→ 9.3 任何人上傳、所有人下載執行(最危險,供應鏈)。**安全機制必須
> 一層做穩才往下一層,不可跳級。**
