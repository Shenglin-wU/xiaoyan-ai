"""Local data-analysis tool (開發指令 §6, §11).

Lets the agent compute statistics on collected numbers IN LOCAL PYTHON instead
of hand-calculating in the model. Parses messy values (units, separators),
drops invalids, and returns count/mean/median/min/max — optionally per group so
different transaction types (e.g. 每坪單價 vs 總價) are never mixed.
"""

from __future__ import annotations

from app.agent import data_analysis as da
from app.tools import results
from app.tools.contracts import STABLE, ToolSpec
from app.tools.registry import register
from app.tools.results import ToolResult


def _available() -> bool:
    return True


def _as_values(raw) -> list:
    """A column of values, however it arrived.

    A model sometimes sends one string where the schema asks for a list:
    groups={"每坪單價": "35.2萬, 42萬"}. Iterating a string reads it character by
    character - 3, 5, 2, 4, 2 - and returned 「count 5, mean 3.2」 as verified. A string
    is a list of numbers written out, so it is read as one."""
    if raw is None:
        return []
    if isinstance(raw, str):
        return da.extract_numbers(raw)
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return [raw]
    if isinstance(raw, dict):
        return []
    try:
        return list(raw)
    except TypeError:
        return []


def _fmt(n: float) -> str:
    return f"{int(n):,}" if float(n).is_integer() else f"{n:,.6f}".rstrip("0").rstrip(".")


def _expressions(raw) -> ToolResult:
    items = [raw] if isinstance(raw, str) else list(raw or [])
    answers, failed = [], []
    for item in items[:20]:
        value = da.evaluate_expression(item)
        if value is None:
            failed.append(str(item))
        else:
            answers.append({"expression": str(item), "value": value})
    if not answers:
        return ToolResult(success=False, summary="這些算式我算不出來（只支援加減乘除、次方、括號與百分比）。",
                          executed=True, verified=False, error_type="not_arithmetic",
                          data={"failed": failed})
    summary = "；".join(f"{a['expression']} = {_fmt(a['value'])}" for a in answers)
    if failed:
        summary += f"。有 {len(failed)} 條不是算式，沒有計算：{'、'.join(failed)}"
    return results.ok(summary, {"expressions": answers, "failed": failed}, executed=True,
                      verified=True, verification_evidence=["computed_locally"])


def _analyze(payload: dict) -> ToolResult:
    if payload.get("expressions"):
        expr = _expressions(payload["expressions"])
        if not (payload.get("values") or payload.get("groups") or payload.get("ratio")):
            return expr
        # Both in one call: the statistics are not silently dropped for the sums.
        stats = _analyze({k: v for k, v in payload.items() if k != "expressions"})
        if not expr.success:
            return stats
        if not stats.success:
            return expr
        data = {**(stats.data or {}), **(expr.data or {})}
        return results.ok(expr.summary + "。" + stats.summary, data, executed=True, verified=True,
                          verification_evidence=["computed_locally"])
    values = _as_values(payload.get("values"))
    groups = payload.get("groups") or {}
    if isinstance(groups, dict):
        groups = {k: _as_values(v) for k, v in groups.items()}
    ratio = payload.get("ratio") or {}
    if isinstance(ratio, dict) and ratio:
        ratio = {**ratio, "numerator": _as_values(ratio.get("numerator")),
                 "denominator": _as_values(ratio.get("denominator"))}
    drop_zero = bool(payload.get("drop_zero", False))
    if not values and not groups and not ratio:
        return results.fail("no_values", "沒有可分析的數值。請提供 values、groups 或 ratio。")
    data: dict = {}
    if isinstance(ratio, dict) and ratio.get("numerator") and ratio.get("denominator"):
        # A derived column — 每坪單價 is 總價 ÷ 坪數. Without this the model had to reach
        # for run_python, which needs confirmation, so a task stopped mid-chain asking
        # permission to do arithmetic.
        derived = da.ratio_series(ratio["numerator"], ratio["denominator"])
        data["ratio"] = {"label": str(ratio.get("label") or "比值"), **derived}
    if values:
        data["overall"] = da.analyze(values, drop_zero=drop_zero)
    if isinstance(groups, dict) and groups:
        data["groups"] = {str(k): da.analyze(v, drop_zero=drop_zero) for k, v in groups.items()}
    total = data.get("overall", {}).get("count")
    if total is None and "groups" in data:
        total = sum(g["count"] for g in data["groups"].values())
    if total is None and "ratio" in data:
        total = data["ratio"]["count"]
    if not total:
        return ToolResult(success=False, summary="這些資料裡沒有有效的數值可以計算。",
                          executed=True, verified=False, error_type="no_valid_numbers",
                          data=data)
    derived = data.get("ratio")
    if derived and derived["count"]:
        head = (f"{derived['label']}共 {derived['pairs']} 筆，平均 {derived['mean']}，"
                f"中位數 {derived['median']}（範圍 {derived['min']}–{derived['max']}）。")
        if derived["dropped"]:
            head += f" 有 {derived['dropped']} 筆因資料不成對或除數為 0 未列入。"
        return results.ok(head, data, executed=True, verified=True,
                          verification_evidence=["computed_locally"])
    overall = data.get("overall")
    if overall and overall["count"]:
        summary = (f"共 {overall['count']} 筆有效數值，總和 {overall['sum']}，平均 {overall['mean']}，"
                   f"中位數 {overall['median']}（範圍 {overall['min']}–{overall['max']}）。")
    else:
        summary = f"已依分組計算，共 {total} 筆有效數值。"
    return results.ok(summary, data, executed=True, verified=True,
                      verification_evidence=["computed_locally"])


def _map(args: dict) -> dict:
    return {"expressions": args.get("expressions") or [],
            "values": args.get("values") or [], "groups": args.get("groups") or {},
            "ratio": args.get("ratio") or {},
            "drop_zero": bool(args.get("drop_zero", False))}


_SPECS = [
    ToolSpec(
        name="data_analyze",
        description="在本機計算：expressions 算單一算式（加減乘除、次方、括號、百分比，"
                    "例如打 85 折 1200*0.85、月付 30000*12、分期 (1+0.02)**12）；"
                    "或計算一組數值的統計（筆數、平均、中位數、最小、最大）。"
                    "可處理含千分位、單位（萬/億/坪/元/%）與全形數字的雜亂文字；"
                    "可用 groups 依類型分組計算（例如每坪單價與總價分開）。"
                    "需要兩組數值相除（例如每坪單價＝總價÷坪數）時用 ratio，不要改用程式執行。"
                    "取得資料後請用此工具計算，不要自己心算。",
        parameters_schema={"type": "object", "properties": {
            "expressions": {"type": "array", "items": {"type": "string"},
                            "description": "要計算的算式，每條一個，例如 [\"1200*0.85\", \"(350+420)/2\"]"},
            "values": {"type": "array", "items": {"type": "string"},
                       "description": "要計算的數值清單（可為含單位的文字）"},
            "groups": {"type": "object",
                       "description": "分組計算：{類型: [數值,...]}，例如 {\"每坪單價\":[...],\"總價\":[...]}"},
            "ratio": {"type": "object",
                      "description": "兩組數值逐筆相除並統計，例如 "
                                     "{\"label\":\"每坪單價\",\"numerator\":[總價...],"
                                     "\"denominator\":[坪數...]}",
                      "properties": {
                          "label": {"type": "string"},
                          "numerator": {"type": "array", "items": {"type": "string"}},
                          "denominator": {"type": "array", "items": {"type": "string"}}}},
            "drop_zero": {"type": "boolean", "description": "是否排除 0 值"}}},
        handler=_analyze, capability=_available, payload_mapper=_map,
        risk_level="low", state=STABLE, has_integration_test=True, domain="analysis",
    ),
]

for _spec in _SPECS:
    register(_spec)
