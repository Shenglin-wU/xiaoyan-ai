import pytest

from app.agent import direct_local_tasks


@pytest.mark.parametrize("text", [
    "現在幾點？", "請告訴我現在時間", "台灣現在幾點", "現在的時間",
])
def test_time_variants_stay_on_deterministic_route(text):
    result = direct_local_tasks.maybe_handle(text)
    assert result is not None
    assert result["meta"]["route_class"] == "deterministic"
    assert result["metrics"]["llm_rounds"] == 0


@pytest.mark.parametrize("text", [
    "今天幾月幾日？", "今天星期幾？", "請告訴我今天日期", "今天是幾號",
])
def test_date_variants_stay_on_deterministic_route(text):
    result = direct_local_tasks.maybe_handle(text)
    assert result is not None
    assert result["meta"]["route_class"] == "deterministic"
    assert result["metrics"]["llm_rounds"] == 0
