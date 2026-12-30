from pipeline.validators import is_greater_than, is_integer, load_expected


def check(output: dict, state: dict) -> tuple[bool, str]:
    data_end_row = output.get("data_end_row")
    expected = load_expected(state)
    if "data_end_row" in expected:
        if data_end_row != expected["data_end_row"]:
            return False, f"data_end_row: expected {expected['data_end_row']}, got {data_end_row}"
        return True, ""

    ok, msg = is_integer(data_end_row)
    if not ok:
        return False, f"data_end_row: {msg}"
    ok, msg = is_greater_than(data_end_row, state.get("header_row", 0), "header_row")
    if not ok:
        return False, f"data_end_row: {msg}"
    return True, ""
