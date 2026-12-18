"""Vision prompt strings (S2 pure move — verbatim from vision_observer / vision_text_reader).

POST_PROMPT and LOADING_PROMPT contain literal JSON braces and are passed as-is (no
.format). VISION_PROMPT is .format(goal=...)'d by observe(), so its braces are doubled.
No behavior change; the observer modules re-export these under their original names.
"""

from __future__ import annotations

# Page-understanding prompt for observe() — note the doubled braces ({{ }}) because the
# caller does .format(goal=...).
VISION_PROMPT = (
    "你是畫面理解模組。看這張瀏覽器截圖，找出與使用者目標相關、可點擊的目標。"
    "只回傳 JSON，格式：{{\"page_type\":\"...\",\"clickable_targets\":[{{\"id\":\"visual:001\","
    "\"label\":\"...\",\"role\":\"video_result|button|link|input|...\",\"bounds\":[x1,y1,x2,y2],"
    "\"confidence\":0.0,\"is_ad\":false,\"visible\":true}}],\"player_state\":{{\"visible\":false,"
    "\"playing\":false}},\"own_profile\":false}}。bounds 一律用 0 到 1000 的比例座標"
    "（截圖左上角是 0,0、右下角是 1000,1000，x 是橫向、y 是縱向），不要用像素。排除廣告與 Shorts。"
    "若畫面是目前登入者本人的社群個人頁，而且清楚看到『編輯個人檔案、活動紀錄、管理貼文、"
    "Edit profile、Activity log』等只有本人可用的控制項，own_profile 才可回 true；"
    "只看到朋友、追蹤、發送訊息或無法確定時一律回 false。使用者目標：{goal}"
)

# Set-of-Mark (microsoft/SoM idea, MIT): the screenshot carries numbered boxes drawn on
# the controls accessibility found; the model answers with the box's number, and the click
# uses that control's exact box instead of the model's guess at coordinates.
MARKED_PROMPT = (
    "你是畫面理解模組。這張瀏覽器截圖上，有些可操作的元素外面畫了紅框，框的左上角有白底數字編號。"
    "找出與使用者目標相關、可點擊的目標：有編號框的就回它的編號 mark；重要但沒有框的才回 bounds"
    "（0 到 1000 的比例座標，左上 0,0、右下 1000,1000）。只回傳 JSON，格式："
    "{{\"page_type\":\"...\",\"clickable_targets\":[{{\"mark\":3,\"label\":\"...\","
    "\"role\":\"video_result|button|link|input|...\",\"confidence\":0.0,\"is_ad\":false}}],"
    "\"player_state\":{{\"visible\":false,\"playing\":false}},\"own_profile\":false}}。"
    "label 寫你在畫面上看到它是什麼（框裡的字或圖示的意思）。排除廣告與 Shorts。使用者目標：{goal}"
)

# "Is the page still a loading/skeleton screen?" yes/no probe.
LOADING_PROMPT = (
    "這張截圖的『主要內容區』是否仍在載入中（顯示灰色骨架/佔位方塊、實際內容尚未出現）？"
    "只回 JSON：{\"loading\": true} 或 {\"loading\": false}。"
)

# Per-post text extraction prompt (read the user's own visible posts).
POST_PROMPT = (
    "你是畫面文字擷取模組。這是目前登入的使用者本人、已登入的社群頁面截圖。"
    "逐篇讀出畫面上的貼文內文（含 emoji 與 hashtag）。每篇都要判斷三件事：\n"
    "(1) 內文：只回傳貼文『內文』本身；不要包含任何介面文字——導覽列、按鈕、選單、"
    "讚／留言／分享、時間戳、留言內容、廣告。\n"
    "(2) 作者來源 authored_by_user：這是『頁面主人本人的個人頁』。判斷這篇是不是『主人自己寫的"
    "原創貼文』(true)，還是『主人轉貼／分享別人的內容』(false)。判 false 的情形：版面上出現"
    "另一個人的名字當作原作者、把別人的貼文／文章／影片／連結整個包起來轉發、或有明顯的『分享』"
    "巢狀版面。判斷重點是『這段內容是主人自己寫的話，還是別人寫的、主人只是轉發』。"
    "★判 false 要有「看得到的轉貼跡象」（別人的名字當作原作者、嵌套的分享區塊、「分享了…的貼文」字樣）。單純因為看不出來就判 false，會把主人自己的貼文全部排掉，這是錯的；頁面上沒有任何別人的作者痕跡時，就是主人寫的。"
    "轉貼的也要回傳 text，但 authored_by_user=false。\n"
    "(3) 是否截斷 truncated：只要內文後面有『展開全文／看更多』之類可展開控制項、"
    "或內文明顯被切斷（句子未結束、結尾是…），就 truncated=true 並回傳該控制項的"
    "點擊座標 expand:[x,y]（0 到 1000 的比例座標，左上 0,0、右下 1000,1000）；展開控制項的文字本身不要放進內文。"
    "否則 truncated=false、expand=null。\n"
    "只回傳 JSON：{\"posts\":[{\"text\":\"貼文內文\",\"authored_by_user\":true,"
    "\"truncated\":true,\"expand\":[x,y]}]}。讀不到貼文就回 {\"posts\":[]}。"
)
