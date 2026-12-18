# 外加的防護（P0d 獨立評估，2026-12-01）

`sitecustomize.py` 是那一次評估執行時放在專案**外面**、透過 `PYTHONPATH` 讓 Python 在啟動時先載入的檔案。
這裡是它的副本，只為了留下紀錄。它只有在設定了環境變數 `XIAOYAN_P0D_GUARD_LOG` 時才有作用；
放在這個資料夾裡不會被任何程式載入。

它的記錄在 `docs/Xiaoyan_Browser_P0d_Heldout_Guard_Log_20261201.jsonl`。
