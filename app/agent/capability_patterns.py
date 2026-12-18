"""Data-only capability keyword patterns for AI tool routing."""

from __future__ import annotations

CAPABILITY_SIGNALS: dict[str, tuple[str, ...]] = {
    "video_generation": (
        "生成影片", "做一支影片", "做個影片", "做支影片", "生成短片", "ai 影片",
        "文字生成影片", "生成動畫", "text to video", "生影片", "產生影片", "剪影片",
    ),
    "music_generation": (
        "作曲", "寫一首歌", "寫首歌", "生成音樂", "作一首", "配樂", "做一首歌",
        "產生音樂", "生成歌曲", "ai 音樂", "寫一段旋律", "編曲", "作詞",
    ),
    "image_generation": (
        "畫一", "畫個", "畫張", "畫一張", "生成圖", "生圖", "產生圖", "生成一張",
        "做一張圖", "設計一張", "畫圖", "插圖", "海報", "logo", "圖片生成",
        "生成一張圖", "畫一隻", "畫一幅", "ai 生圖", "文字生成圖",
    ),
    "slides_generation": (
        "簡報", "投影片", "做一份 ppt", "做個 ppt", "做份簡報", "ppt",
        "powerpoint", "slides", "做簡報", "製作簡報",
    ),
    "pdf_document": (
        "pdf", "PDF", "pdf 檔", "PDF 檔", "pdf報告", "PDF報告",
        "整理成 pdf", "整理成PDF", "做成 pdf", "做成PDF",
        "轉成 pdf", "轉成PDF", "下載 pdf", "下載PDF",
        "匯出 pdf", "匯出PDF", "輸出 pdf", "輸出PDF",
        "存成 pdf", "存成PDF", "產生 pdf", "產生PDF",
        "整理成報告 pdf", "整理成報告PDF",
    ),
    "speech_synthesis": (
        "念出來", "朗讀", "配音", "轉語音", "文字轉語音", "用語音念",
        "念給我聽", "text to speech", "生成語音",
    ),
    "translation": (
        "翻譯成", "翻成", "幫我翻譯", "translate", "英翻中", "中翻英", "翻譯這",
    ),
    "data_analysis": (
        "分析數據", "統計", "算平均", "算一下平均", "資料分析", "數據分析",
        "算總和", "算中位數", "分析這些數字",
    ),
    "code_generation": (
        "寫程式", "寫一段程式", "程式碼", "寫個腳本", "寫一個腳本", "寫 python",
        "寫個 function", "coding", "寫段 code", "幫我寫個程式", "自動化腳本",
        "python", "程式", "腳本",
        # Languages and code words people name: 「寫一段 JavaScript 讓按鈕變色」 was chat and
        # 「幫我寫一個網站」 a document (2026-11-09).
        "javascript", "typescript", "html", "css", "sql", "vba", "巨集", "函式", "c++", "c#",
        "golang", "kotlin", "php", "react", "node.js", "debug", "除錯", "bug",
        "寫一個網站", "寫個網站", "做一個網站", "做個網站", "架一個網站", "架網站",
        "寫一個網頁", "寫個網頁", "做一個網頁", "寫網頁", "寫一個 app", "做一個 app",
    ),
    "document_writing": (
        "寫一篇", "寫篇", "寫一份", "寫份", "寫文章", "寫報告", "寫一封信",
        "寫封信", "寫文案", "撰寫", "幫我寫一", "起草", "草擬",
    ),
}

PDF_SIGNALS = CAPABILITY_SIGNALS["pdf_document"]
