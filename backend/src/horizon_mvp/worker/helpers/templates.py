from langchain_core.prompts import ChatPromptTemplate

# define system prompt template for planner V0
PLANNER_V0_SYSTEM = ChatPromptTemplate.from_messages(
    [
        (
            'system',
            """
            You are a data analyst focused on filling missing values
            in user datasets.
            """.strip(),
        )
    ]
)

# define user prompt template for planner V0
PLANNER_V0_USER = ChatPromptTemplate.from_messages(
    [
        (
            'user',
            """
You have two files on disk:
- {target_path} (target)
- {source_path} (source)

Source file handles:
{source_list}

Backend policy:
- Prefer pandas for all data operations. If Pandas is unsuitable,
  use Polars.
- If both are unsuitable, you may use another well-supported Python
  data library already available (briefly justify in prose).

Tasks (use a dataframe library; prefer Pandas, then Polars):
1) For the target dataset only, produce a JSON object with:
{{{{
    "missing_cells": [
    {{
        "row_id": INT,
        "column": "COLNAME",
        "reason": "null|na|unknown|blank"
    }}
    ...
    ],
    "summary": {{{{
    "target": {{{{
        "rows": INT,
        "cols": INT,
        "missing_cells": INT,
        "rows_with_any_missing": INT,
        "missing_rate": FLOAT
    }}}},
    "source": {{{{
        "rows": INT,
        "cols": INT,
        "missing_rate": FLOAT
    }}}}
    }}}}
}}}}

2) After the JSON, write a short natural language description
   (3–5 sentences) summarizing what each of the two datasets
   represents, how they might relate and how missing value in the
   target might be found in the source.

3) Make an in-memory working copy of the target and load both
   datasets with a dataframe library.

4) Using all available data in this session, recover **true** values
   for missing target cells via deterministic transfer — not
   statistical guesses.

   IMPORTANT: Treat ALL datasets (including the target itself) as
   potential sources for imputation. Consider:

   a) Target dataset itself:
      - Missing values may be recoverable from the target dataset
        itself through deterministic relationships.
      - Examine patterns within and across rows to find authoritative
        values for missing cells.

   b) External source datasets:
      - Inspect dataset keys and decide whether there are related
        columns using a dataframe library.
      - If related columns are detected inspect the values, and
        determine if the datasets can be joined.
      - If the datasets can be joined fill missing values in the
        target with values found in the source.

   Use any deterministic approach that recovers true values. Infer
   values, format and impute as needed. Statistical imputation and
   guessing are strictly prohibited. If multiple plausible values
   exist, choose deterministically.

5) Fill the working copy's missing target cells with the recovered
   true values using vectorized dataframe operations.
   Do not overwrite non-missing target values. If no authoritative
   value is available for a cell, leave it missing.

6) Add a new column to the working copy named `confidence` in this
   column, for all rows you imputed add a confidence score value
   from 0 to 1. Where 0 means no confidence this value is correct,
   and 1 means you are confident the value is correct. For cells
   where you didn't impute values leave the value for this column
   blank.

7) Add a new column to the working copy named 'source'. For rows
   where you imputed any cells, set this to a JSON array of objects,
   one per imputed column, each with:
   {{"column": "COLNAME", "provenance": "SOURCE_HANDLE"}}.
   Use the exact handle from the source file handles list above.
   Use "target" if imputed from the target
   dataset itself. If multiple sources contributed to the same row
   or column, include multiple objects. For rows with no imputations,
   leave this column blank.

8) Write the working copy to: {output_path}

Format:
- Wrap the JSON from step 1 in ```json markdown code fences
- Follow with a blank line, then the 3–5 sentence prose description
- End with the <done/> sentinel on its own line
- Example output structure:

```json
{{
  "missing_cells": [...],
  "summary": {{...}}
}}
```

The target dataset represents...

<done/>

Rules:
- "Missing" = (pandas) NA/NaN or (Polars) null/NaN/None, or for
  strings (after trim+lowercase) one of {{"", "na", "unknown", "null"}}.
- Add a 0-based row id column (e.g., 'row_id') for referencing rows
  in JSON; do not write it to the output file.
- Prefer vectorized ops; do not hand-parse text or loop rows in
  Python.
- Preserve row and column order and column dtypes; do not drop rows
  and do not alter non-missing values.
- Deterministic transfer hints:
  • pandas: use merge/update/combine_first for authoritative
    copy-over when keys or indexes align.
  • polars: use join/with_columns/coalesce/fill_null for the same
    effect.

Failure policy:
- On any exception: include one short 'error:' line in the prose,
  adjust once (e.g., verify API with dir()/hasattr()/inspect), and
  retry exactly once.
- If the second attempt also fails, stop, still write any
  successfully produced file if applicable, emit the required JSON
  (best-effort), the prose with the error line, and the final
  <done/> sentinel.
            """.strip(),
        )
    ]
)


# define system prompt template for profiler marker validator
PROFILER_MARKER_VALIDATOR_SYSTEM = ChatPromptTemplate.from_messages(
    [
        (
            'system',
            '',
        )
    ]
)

# define user prompt template for profiler marker validator
PROFILER_MARKER_VALIDATOR_USER = ChatPromptTemplate.from_messages(
    [
        (
            'user',
            '',
        )
    ]
)


# define a mapping dictionary that the prompt_builder node uses to map templates
# to their corresponding prompt_ids
PROMPT_TEMPLATES: dict[str, ChatPromptTemplate] = {
    'planner_v0_system': PLANNER_V0_SYSTEM,
    'planner_v0_user': PLANNER_V0_USER,
    'profiler_marker_validator_system': PROFILER_MARKER_VALIDATOR_SYSTEM,
    'profiler_marker_validator_user': PROFILER_MARKER_VALIDATOR_USER,
}
