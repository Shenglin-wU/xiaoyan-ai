"""Unit tests for the generic Form Interaction decision layer (§8). No browser."""

from app.browser import form_interaction as fi


def test_select_maps_to_select_option():
    assert fi.decide_action(tag="select")["action"] == fi.SELECT_OPTION
    assert fi.decide_action(role="combobox")["action"] == fi.SELECT_OPTION


def test_text_inputs_map_to_fill():
    assert fi.decide_action(tag="input", type_attr="text")["action"] == fi.FILL
    assert fi.decide_action(tag="input", type_attr="search")["action"] == fi.FILL
    assert fi.decide_action(tag="textarea")["action"] == fi.FILL
    assert fi.decide_action(editable=True)["action"] == fi.FILL


def test_checkbox_radio_button_file():
    assert fi.decide_action(tag="input", type_attr="checkbox", desired=True)["action"] == fi.CHECK
    assert fi.decide_action(tag="input", type_attr="checkbox", desired="off")["action"] == fi.UNCHECK
    assert fi.decide_action(tag="input", type_attr="radio")["action"] == fi.CHECK
    assert fi.decide_action(tag="input", type_attr="file")["action"] == fi.SET_FILES
    assert fi.decide_action(tag="button")["action"] == fi.CLICK
    assert fi.decide_action(tag="input", type_attr="submit")["action"] == fi.CLICK


def test_date_input_is_fill():
    assert fi.decide_action(tag="input", type_attr="date")["action"] == fi.FILL


def test_unsupported_element():
    plan = fi.decide_action(tag="div", role="generic")
    assert plan["action"] == fi.UNSUPPORTED and plan["supported"] is False


def test_is_fillable():
    assert fi.is_fillable(tag="input", type_attr="text") is True
    assert fi.is_fillable(tag="select") is False
    assert fi.is_fillable(tag="input", type_attr="checkbox") is False


def test_wrong_for_fill_recommends_correct_tool():
    # the core bug: fill() on a <select> must be rejected with a recommendation
    err = fi.wrong_for_fill(tag="select")
    assert err and err["error_type"] == "wrong_interaction_type"
    assert err["recommended_tool"] == "browser_select_option"
    # checkbox → set_field
    err2 = fi.wrong_for_fill(tag="input", type_attr="checkbox")
    assert err2["recommended_tool"] == "browser_set_field"
    # a real text box → no error
    assert fi.wrong_for_fill(tag="input", type_attr="text") is None
