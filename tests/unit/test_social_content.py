from app.agent import social_content


def test_clean_social_post_body_removes_assistant_framing():
    raw = """這是為你準備的端午節 FB 發文草稿，請確認內容，OK 的話告訴我一聲，我再幫你填入發文框送出！

---

## 🎋 端午節快樂！

粽葉飄香，又到了一年一度的端午節。

**農曆五月五日，端午安康 🐉**

---

#端午節 #端午十分快樂 #粽子

---

> 若想調整風格（例如更溫馨、更幽默、加個人故事、改用英文等），跟我說，我馬上改版。確認 OK 後說「發吧」，我就去幫你發出去！
"""

    cleaned = social_content.clean_social_post_body(raw)

    assert "這是為你準備" not in cleaned
    assert "若想調整風格" not in cleaned
    assert "---" not in cleaned
    assert "**" not in cleaned
    assert "發文框" not in cleaned
    assert "端午節快樂" in cleaned
    assert "#端午節" in cleaned
