import json
import re
import unicodedata
from collections import Counter

import pandas as pd

df = pd.read_excel(excel_path, header=None)

data_start = state["header_row"] + 1
data_stop = min(state["data_end_row"] + 1, len(df))
all_columns = set(range(df.shape[1]))
configured_columns = state.get("valid_columns")
valid_columns = (
    all_columns
    if configured_columns is None
    else (set(configured_columns) & all_columns) or all_columns
)

total_term = (
    r"(?:grand[\s-]*totals?|sub[\s-]*totals?|"
    r"(?:overall|net|section|group)\s+totals?|"
    r"totals?(?:\s+(?:general|ventas))?)"
)
exact_label = re.compile(rf"(?:{total_term}|sum|aggregate|summary)")
qualified_label = re.compile(
    rf"(?:{total_term}|sum|aggregate|summary|average)"
    r"(?:\s+(?:of|for|by|de)\s+.+|\s*[:–—]\s*\S.*)"
)
label_word = re.compile(
    r"\b(?:totals?|sub[\s-]*totals?|grand|sum|sales|aggregate|summary|"
    r"average|promedio|ventas)\b"
)
total_word = re.compile(r"\b(?:totals?|sub[\s-]*totals?|grand[\s-]*totals?)\b")


def normalize(value):
    text = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(text.split()).strip(" :.;–—-")


def is_numeric(value):
    return pd.api.types.is_number(value) and not pd.api.types.is_bool(value)


rows = {}
widths = {}
strong_labels = set()
label_candidates = {}

for idx in range(data_start, data_stop):
    cells = [
        (col, value)
        for col, value in enumerate(df.iloc[idx])
        if pd.notna(value) and (not isinstance(value, str) or value.strip())
    ]
    rows[idx] = cells
    widths[idx] = sum(col in valid_columns for col, _ in cells)
    candidates = []

    for position, (col, value) in enumerate(cells):
        if not isinstance(value, str):
            continue
        text = normalize(value)
        explicit = bool(exact_label.fullmatch(text) or qualified_label.fullmatch(text))
        if position == 0 and explicit:
            strong_labels.add(idx)
        elif explicit or label_word.search(text):
            candidates.append((position, col, explicit, bool(total_word.search(text))))

    label_candidates[idx] = candidates

reference_widths = sorted(
    width for idx, width in widths.items() if width and idx not in strong_labels
)
# Use the upper end of regular row widths without letting one wide row set
# the sparsity threshold for the entire table.
typical_count = (
    reference_widths[(len(reference_widths) - 1) * 9 // 10]
    if reference_widths
    else 0
)

presence = Counter()
numeric_presence = Counter()
reference_count = 0
for idx, cells in rows.items():
    if idx in strong_labels or not widths[idx] or widths[idx] < typical_count:
        continue
    reference_count += 1
    for col, value in cells:
        if col in valid_columns:
            presence[col] += 1
            if is_numeric(value):
                numeric_presence[col] += 1

leading_record_column = None
if reference_count >= 3:
    regular_columns = sorted(
        col for col in presence if presence[col] * 5 >= reference_count * 4
    )
    if regular_columns:
        col = regular_columns[0]
        if numeric_presence[col] * 5 <= presence[col]:
            leading_record_column = col

excluded_rows = []
data_end_row = data_start - 1

for idx, cells in rows.items():
    if not cells or idx in strong_labels:
        excluded_rows.append(idx)
        continue

    sparse = len(cells) < 5 and widths[idx] * 2 < typical_count
    if sparse:
        excluded_rows.append(idx)
        continue

    text_count = sum(isinstance(value, str) for _, value in cells)
    numeric_count = sum(is_numeric(value) for _, value in cells)
    missing_record_column = (
        leading_record_column is not None
        and all(col != leading_record_column for col, _ in cells)
    )
    partial = widths[idx] < typical_count or missing_record_column

    # A label may be indented, follow a group identifier, or sit outside
    # the configured table columns.
    if any(
        (
            explicit
            and numeric_count
            and (text_count == 1 or (partial and text_count <= 2))
        )
        or (
            numeric_count
            and (position == 0 or col not in valid_columns or missing_record_column)
            and (
                (has_total_word and text_count == 1)
                or (partial and text_count <= 2)
            )
        )
        for position, col, explicit, has_total_word in label_candidates[idx]
    ):
        excluded_rows.append(idx)
        continue

    # Numeric-only rollups can appear consecutively and need not be sparse
    # when the sheet has only a few columns.
    if missing_record_column and numeric_count == len(cells):
        excluded_rows.append(idx)
        continue

    data_end_row = idx

print(json.dumps({"data_end_row": data_end_row, "excluded_rows": excluded_rows}))