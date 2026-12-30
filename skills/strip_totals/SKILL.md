## Instructions

The dataset goes from header_row+1 to data_end_row.
Exclude rows that fall into any of these scenarios:

1. **Labeled totals**: rows that contain a text label like "total", "subtotal", "grand total", "sales", or similar summary keywords explicitly in one of their cells.

2. **Sparse numeric aggregates**: rows that contain only numeric values AND have significantly fewer filled cells than a typical data row (e.g. only 2-3 columns filled out of 15+). These are likely column-level aggregate summaries inserted between or around the data. Do NOT exclude rows that are fully or mostly populated with numeric values — those are real data rows.

3. **Stray notes**: rows that are not records but loose text, such as comments or annotations ("reviewed by...", "provisional data"). Exclude a row only if BOTH conditions hold: it has far fewer filled cells than a typical data row, AND its content does not fit the columns (e.g. free text where dates or quantities go, or text in a side column outside the table). Do NOT exclude a sparse row whose values do fit their columns — it is an incomplete record.

Return ONLY a JSON object:
{"data_end_row": <int>, "excluded_rows": [<int>, ...]}