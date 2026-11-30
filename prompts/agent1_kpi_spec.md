# Agent 1, step 2: choose the KPIs

Owner: Neil. You do NOT calculate anything. You only choose which measurements the code will run.

GOAL: {{goal}}

The dataset "{{name}}" has {{n_rows}} rows and these columns:
{{columns}}

First rows (for the format of the values):
{{sample}}

Choose 4 to 8 KPIs that serve the goal. Allowed operations (use these exact names):

- "row_count": total number of rows. No other fields needed.
- "top_categories": the most common values of a text column, as a share of rows. Fields: "column", "n" (1 to 5).
- "share_of_value": share of rows where a column equals one value. Fields: "column", "value".
- "numeric_stat": one statistic of a numeric column. Fields: "column", "agg" (mean, median, min, max or sum).
- "group_stat": which group has the highest value of a statistic. Fields: "group_by" (text column), "column" (numeric column), "agg" (mean, median or sum).

Rules:
- Use column names EXACTLY as listed above.
- Pick KPIs a startup founder would find useful and honest. Do not choose KPIs that need columns that are not there.
- At least one "top_categories" so the report can draw a chart.

Reply with ONLY this JSON object and nothing else:

{
  "kpis": [
    {"name": "short label", "op": "top_categories", "column": "exact column name", "n": 5, "group_by": null, "value": null, "agg": null}
  ]
}
