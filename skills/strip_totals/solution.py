import json
import re
import unicodedata
from collections import Counter
from datetime import date, time

import pandas as pd

df = pd.read_excel(excel_path, header=None)

header_row = state["header_row"]
data_start = header_row + 1
data_stop = min(state["data_end_row"] + 1, len(df))
all_columns = set(range(df.shape[1]))
configured_columns = state.get("valid_columns")
configured = (
    set(configured_columns) & all_columns
    if configured_columns is not None
    else set()
)
valid_columns = configured or all_columns

total_term = (
    r"(?:grand[\s-]*totals?|sub[\s-]*totals?|"
    r"(?:overall|net|section|group)\s+totals?|"
    r"totals?(?:\s+(?:general|ventas))?)"
)
explicit_label = re.compile(
    rf"(?:{total_term}|sum|suma|aggregate|summary|resumen|average|promedio)"
    r"(?:\s+(?:of|for|by|de|por)\s+.+|\s*[:–—]\s*\S.*)?"
)
contextual_label = re.compile(rf"(?:{total_term}\s+.+|.+\s+{total_term})")
sales_label = re.compile(r"\b(?:sales|ventas)\b")
numeric_text = re.compile(
    r"[+-]?(?:\d+(?:[.,]\d*)?|[.,]\d+)(?:e[+-]?\d+)?", re.I
)
date_text = re.compile(
    r"\d{1,4}[-/]\d{1,2}[-/]\d{1,4}(?:[ T]\d{1,2}:\d{2}.*)?"
)
note_text = re.compile(
    r"^(?:reviewed by\b|provisional data\b|revisad[oa] por\b|"
    r"datos provisionales\b|(?:notes?|notas?|comments?|remarks?)\s*:)"
)
note_header = re.compile(
    r"\b(?:notes?|notas?|comments?|comentarios?|remarks?|annotations?|"
    r"observaciones?|reviewer)\b"
)


def normalize(value):
    text = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(text.split()).strip(" :.;–—-")


def value_kind(value):
    if isinstance(value, (date, time)):
        return "date"
    if pd.api.types.is_bool(value):
        return "boolean"
    if pd.api.types.is_number(value):
        return "number"
    if isinstance(value, str):
        text = value.strip()
        if numeric_text.fullmatch(text):
            return "number"
        if date_text.fullmatch(text):
            return "date"
        return "text"
    return "other"


rows = {}
widths = {}
strong_labels = set()
total_candidates = {}
sales_candidates = {}

for idx in range(data_start, data_stop):
    cells = [
        (col, value, value_kind(value))
        for col, value in enumerate(df.iloc[idx])
        if pd.notna(value) and (not isinstance(value, str) or value.strip())
    ]
    rows[idx] = cells
    widths[idx] = sum(col in valid_columns for col, _, _ in cells)
    total_candidates[idx] = []
    sales_candidates[idx] = []

    for position, (col, value, kind) in enumerate(cells):
        if kind != "text":
            continue
        text = normalize(value)
        if explicit_label.fullmatch(text):
            strong_labels.add(idx)
        elif contextual_label.fullmatch(text):
            total_candidates[idx].append((position, col))
        elif sales_label.search(text):
            sales_candidates[idx].append((col, text))

reference_widths = sorted(
    width for idx, width in widths.items() if width and idx not in strong_labels
)
typical_count = (
    reference_widths[(len(reference_widths) - 1) * 9 // 10]
    if reference_widths
    else 0
)

profiles = {}
reference_count = 0
for idx, cells in rows.items():
    if idx in strong_labels or not widths[idx] or widths[idx] < typical_count:
        continue
    reference_count += 1
    for col, _, kind in cells:
        if col in valid_columns:
            profiles.setdefault(col, Counter())[kind] += 1

leading_record_column = None
if reference_count >= 3:
    regular_columns = sorted(
        col for col, profile in profiles.items()
        if sum(profile.values()) * 5 >= reference_count * 4
    )
    if regular_columns:
        col = regular_columns[0]
        if profiles[col]["number"] * 5 <= sum(profiles[col].values()):
            leading_record_column = col

note_columns = set()
if 0 <= header_row < len(df):
    note_columns = {
        col
        for col, value in enumerate(df.iloc[header_row])
        if isinstance(value, str) and note_header.search(normalize(value))
    }

first_profiled = min(profiles) if profiles else None
last_profiled = max(profiles) if profiles else None


def text_does_not_fit(col, value):
    if col not in valid_columns:
        return True
    if col in note_columns:
        return False
    if (
        not configured
        and first_profiled is not None
        and not first_profiled <= col <= last_profiled
    ):
        return True
    profile = profiles.get(col)
    if profile and not profile["text"] and (profile["number"] or profile["date"]):
        return True
    return bool(note_text.match(normalize(value)))


# A sales label that also appears in regular records can be a category.
sales_record_values = {
    (col, text)
    for idx, candidates in sales_candidates.items()
    if idx not in strong_labels and widths[idx] >= typical_count
    and any(kind == "text" for col, _, kind in rows[idx]
            if all(col != candidate_col for candidate_col, _ in candidates))
    for col, text in candidates
}

excluded_rows = []
data_end_row = data_start - 1

for idx, cells in rows.items():
    if not cells or idx in strong_labels:
        excluded_rows.append(idx)
        continue

    numeric_count = sum(kind == "number" for _, _, kind in cells)
    text_count = sum(kind == "text" for _, _, kind in cells)
    sparse = len(cells) * 2 < typical_count
    missing_record_column = (
        leading_record_column is not None
        and all(col != leading_record_column for col, _, _ in cells)
    )
    partial = widths[idx] < typical_count or missing_record_column

    if numeric_count and any(
        (position == 0 or col not in valid_columns or missing_record_column)
        and (text_count == 1 or (partial and text_count <= 2))
        for position, col in total_candidates[idx]
    ):
        excluded_rows.append(idx)
        continue

    # Treat ambiguous sales wording as a label when it accompanies a
    # sparse numeric payload, not when it is part of a normal record.
    if (
        sparse
        and numeric_count
        and numeric_count == len(cells) - 1
        and any(
            (col, text) not in sales_record_values
            for col, text in sales_candidates[idx]
        )
    ):
        excluded_rows.append(idx)
        continue

    if sparse and (
        numeric_count == len(cells)
        or any(
            kind == "text" and text_does_not_fit(col, value)
            for col, value, kind in cells
        )
    ):
        excluded_rows.append(idx)
        continue

    data_end_row = idx

print(json.dumps({"data_end_row": data_end_row, "excluded_rows": excluded_rows}))