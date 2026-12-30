from pathlib import Path

import openpyxl

from pipeline.validators import is_valid_path


def _filled(row) -> int:
    return sum(1 for v in row if v is not None and v != "")


def check(output: dict, state: dict) -> tuple[bool, str]:
    path = output.get("output_path")
    ok, msg = is_valid_path(path)
    if not ok:
        return False, f"output_path: {msg}"
    if Path(path).resolve() == Path(state["excel_path"]).resolve():
        return False, "output_path: must be a new file, not the input Excel"
    if "headers" not in state or "rows" not in state:
        return True, ""

    # The file must contain exactly what is in the state. Values are compared by filled cells, not by value,
    # because dates may legitimately be written as text or as dates.
    wb = openpyxl.load_workbook(path, read_only=True)
    try:
        written = [list(r) for r in wb.active.iter_rows(values_only=True)]
    finally:
        wb.close()
    expected = [state["headers"], *state["rows"]]
    for table in (written, expected):
        while table and _filled(table[-1]) == 0:
            table.pop()

    if len(written) != len(expected):
        return False, f"output file: expected {len(expected)} rows including the header, got {len(written)}"
    for i, (got, want) in enumerate(zip(written, expected)):
        if _filled(got) != _filled(want):
            return False, f"output file: row {i + 1} should have {_filled(want)} filled cells, got {_filled(got)}"
    if [str(v) for v in written[0] if v not in (None, "")] != [str(v) for v in expected[0] if v not in (None, "")]:
        return False, "output file: the first row does not match state['headers']"
    return True, ""
