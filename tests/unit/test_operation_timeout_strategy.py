from app.agent import operation_budget


def test_timed_out_channel_is_stable_for_turn_state():
    state = {"timed_out_operation_channels": []}
    channel = operation_budget.tool_channel("browser_navigate")
    if operation_budget.timed_out("action_timeout") and channel not in state[
            "timed_out_operation_channels"]:
        state["timed_out_operation_channels"].append(channel)
    assert state["timed_out_operation_channels"] == ["browser"]
    assert operation_budget.tool_channel("browser_snapshot") in state[
        "timed_out_operation_channels"]
