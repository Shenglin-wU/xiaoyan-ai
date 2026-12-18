from app.agent import capability_overview


def test_capability_overview_names_stable_staged_missing():
    ov = capability_overview.overview()
    assert ov["product_goal"]
    assert isinstance(ov["stable"], list)
    assert isinstance(ov["staged"], list)
    assert isinstance(ov["missing"], list)
    keys = {i["key"] for i in ov["missing"] + ov["staged"] + ov["stable"]}
    assert "image_generation" in keys
    assert "skill_marketplace" in keys
    assert "vision_click" in keys
    assert "personal_environment" in keys
    assert "line_official_connector" in keys
    assert "不能假裝完成" in ov["principle"]
    assert "台灣版 J.A.R.V.I.S." in ov["product_goal"]
    assert "語音輸入" in ov["summary"]
