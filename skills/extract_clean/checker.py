from pipeline.validators import is_list_of_lists


def check(output: dict, state: dict) -> tuple[bool, str]:
    rows = output.get("rows")
    ok, msg = is_list_of_lists(rows)
    if not ok:
        return False, f"rows: {msg}"

    # Every row of the data range must be there, except the excluded ones.
    if "header_row" in state and "data_end_row" in state:
        first, last = state["header_row"] + 1, state["data_end_row"]
        excluded = {r for r in state.get("excluded_rows", []) if first <= r <= last}
        expected = max(0, last - first + 1) - len(excluded)
        if len(rows) != expected:
            return False, (
                f"rows: expected {expected} rows (rows {first} to {last}, 0-based, minus {len(excluded)} excluded), "
                f"got {len(rows)}"
            )

    if "col_indices" in state:
        width = len(state["col_indices"])
        for i, row in enumerate(rows):
            if len(row) != width:
                return False, f"rows[{i}]: expected {width} values (one per col_indices), got {len(row)}"
    return True, ""
