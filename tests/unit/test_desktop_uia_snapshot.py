"""桌面快照的 UIA 後備:自訂繪製的 App(LINE/Electron)Win32 讀不到 → 改讀 UIA 樹,
聊天列(listitem)/輸入框(edit)/按鈕變成可點元素。測純映射邏輯 _map_uia_elements。"""
from __future__ import annotations

from app.desktop import snapshot as S


def _line_like():
    # 模擬 LINE 的 UIA 樹:視窗/pane 容器 + 聊天列 listitem + 輸入框 edit + 送出 button + 無名雜訊
    return {"full_tree": True, "available": True, "elements": [
        {"ref": "uia:0", "role": "window", "name": "LINE", "bounds": [0, 0, 400, 800], "visible": True},
        {"ref": "uia:1", "role": "pane", "name": "", "bounds": [0, 0, 400, 800], "visible": True},
        {"ref": "uia:2", "role": "listitem", "name": "測試聯絡人", "bounds": [10, 120, 390, 180], "visible": True},
        {"ref": "uia:3", "role": "listitem", "name": "媽媽", "bounds": [10, 180, 390, 240], "visible": True},
        {"ref": "uia:4", "role": "edit", "name": "", "bounds": [20, 720, 340, 760], "visible": True},
        {"ref": "uia:5", "role": "button", "name": "傳送", "bounds": [350, 720, 390, 760], "visible": True},
        {"ref": "uia:6", "role": "text", "name": "", "bounds": [0, 0, 0, 0], "visible": True},   # 退化 bounds → 丟
        {"ref": "uia:7", "role": "listitem", "name": "隱藏的", "bounds": [10, 900, 390, 960], "visible": False},  # 離屏 → 丟
    ]}


def test_line_like_chat_rows_become_clickable():
    out = S._map_uia_elements(_line_like(), max_controls=80)
    names = [c["text"] for c in out]
    assert "測試聯絡人" in names and "媽媽" in names        # 聊天列可點
    assert any(c["class_name"] == "edit" for c in out)    # 輸入框在
    assert "傳送" in names                                 # 送出鍵在
    # 無名 window/pane 容器被丟掉、退化/離屏元素被丟掉
    assert "LINE" not in names
    assert all(S._valid_bounds(c["bounds"]) for c in out)
    assert len(out) == 4


def test_bounds_are_list_for_center_click():
    out = S._map_uia_elements(_line_like(), max_controls=80)
    row = next(c for c in out if c["text"] == "測試聯絡人")
    assert row["bounds"] == [10, 120, 390, 180]           # [l,t,r,b] → _center_of_bounds 直接可用


def test_no_full_tree_returns_none():
    assert S._map_uia_elements({"full_tree": False, "elements": [{"role": "edit", "name": "x"}]}, 80) is None
    assert S._map_uia_elements({"full_tree": True, "elements": []}, 80) is None
    assert S._map_uia_elements(None, 80) is None


def test_max_controls_cap():
    els = [{"role": "listitem", "name": f"聊天{i}", "bounds": [0, i*10, 100, i*10+8], "visible": True}
           for i in range(50)]
    out = S._map_uia_elements({"full_tree": True, "elements": els}, max_controls=10)
    assert len(out) == 10


def test_valid_bounds_helper():
    assert S._valid_bounds([0, 0, 10, 10]) is True
    assert S._valid_bounds([10, 10, 10, 10]) is False     # 零面積
    assert S._valid_bounds([0, 0, 10]) is False
    assert S._valid_bounds(None) is False
