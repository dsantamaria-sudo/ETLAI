import pandas as pd

from pipeline.validators import is_greater_than, is_integer, load_expected


def _kept_rows(result: dict, header_row: int) -> set[int]:
    return set(range(header_row + 1, result["data_end_row"] + 1)) - set(result["excluded_rows"])


def _describe(df: pd.DataFrame, rows: list[int]) -> str:
    """Rows with their content ({column index: value}), so whoever fixes the code can see what they are."""
    return "; ".join(
        f"row {i} {({c: str(v)[:25] for c, v in df.iloc[i].items() if pd.notna(v)})}" for i in rows[:5]
    ) + (f"; and {len(rows) - 5} more" if len(rows) > 5 else "")


def _check_expected(output: dict, expected: dict, state: dict) -> tuple[bool, str]:
    """Compare which rows survive, not the literal answer: trimming data_end_row or excluding the last row
    are equivalent, and fully blank rows don't matter."""
    header_row = state.get("header_row", 0)
    want, got = _kept_rows(expected, header_row), _kept_rows(output, header_row)
    if want == got:
        return True, ""
    df = pd.read_excel(state["excel_path"], header=None)
    filled = {i for i in want ^ got if i < len(df) and df.iloc[i].notna().any()}
    removed, kept = sorted((want - got) & filled), sorted((got - want) & filled)
    if removed or kept:
        problems = []
        if removed:
            problems.append(f"wrongly removed (they are records): {_describe(df, removed)}")
        if kept:
            problems.append(f"wrongly kept (they are not records): {_describe(df, kept)}")
        records = [i for i in sorted(want) if i < len(df) and df.iloc[i].notna().any()]
        return False, f"{'. '.join(problems)}. For reference, a normal record: {_describe(df, records[:1])}"
    return True, ""


def check(output: dict, state: dict) -> tuple[bool, str]:
    data_end_row = output.get("data_end_row")
    ok, msg = is_integer(data_end_row)
    if not ok:
        return False, f"data_end_row: {msg}"
    ok, msg = is_greater_than(data_end_row, state.get("header_row", 0), "header_row")
    if not ok:
        return False, f"data_end_row: {msg}"

    excluded_rows = output.get("excluded_rows")
    if not isinstance(excluded_rows, list):
        return False, f"excluded_rows: Expected list, got {type(excluded_rows).__name__}"
    for i, row in enumerate(excluded_rows):
        if not isinstance(row, int):
            return False, f"excluded_rows[{i}]: Expected int, got {type(row).__name__}"

    expected = load_expected(state)
    if "excluded_rows" in expected and "data_end_row" in expected:
        return _check_expected(output, expected, state)
    return True, ""
