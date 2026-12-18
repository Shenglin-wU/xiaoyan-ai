# M10-K2 獨立評測題目

- 撰寫者：一個獨立代理人（Claude 子代理），2026-11-28。
- 限制：只讀了 `docs/Xiaoyan_M10K2_Independent_Evaluation_Criteria_20261128.md` 這一份準則，沒有讀 `app/`、`scripts/`、`tests/`（包含 `tests/ai_understanding_cases/`）或其他任何文件和程式碼。
- 內容：`cases.json`，24 題（K01–K24），格式照準則第 3 節，人名、公司、內容全部虛構，電話一律寫成 `TESTPHONE01` 這類代號。
- 封存：評測跑完之前，開發者不看標準答案（`gold`、`expected_decision`、`why`）；建立計畫的程式只讀 `instruction` 和 `screen_labels`。題目提交後不再修改。
