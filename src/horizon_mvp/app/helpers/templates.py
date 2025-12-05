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
            You have two data files on disk:
            - {target_path}  (target dataset, Parquet format)
            - {source_path}  (source dataset, CSV format)

            Backend policy:
            - Prefer pandas for all data operations. If pandas is unavailable or
              unsuitable, use Polars.
            - If both are unavailable or unsuitable, you may use another
              well-supported Python data library already available
             (briefly justify in prose).

            Tasks (use a dataframe library; prefer Pandas, then Polars):

            1) For the target dataset only, produce a JSON object with:
            {{{{
                "missing_cells": [
                {{
                    "horizon_id": INT,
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
               (3–5 sentences) summarizing:
                - What each dataset represents
                - How they might relate
                - How missing values in the target might be found in the source

                3) Make an in-memory working copy of the target and load both
                   datasets with a dataframe library.

            4) Using all available data in this session, recover **true**
            values for missing target cells via deterministic transfer
            — not statistical guesses.

            Example (two structured datasets):
            - Inspect dataset keys and decide whether there are related columns
              using a dataframe library.
            - If related columns are detected, inspect the values and determine
              if the datasets can be joined.
            - If the datasets can be joined, fill missing values in one dataset
              with values found in the other.
            - If missing information in the target can be inferred from the
              target itself, infer values, format and impute.
            - If multiple plausible values exist, choose deterministically.

            5) Fill the working copy's missing target cells with the recovered
               true values using vectorized dataframe operations.
               - Do not overwrite non-missing target values.
               - If no authoritative value is available for a cell,
                 leave it missing.

            6) Add a new column named "confidence":
            - For each row where you imputed cells, provide confidence scores
              from 0 to 1 (0 = no confidence, 1 = fully confident).
            - If one cell was imputed: single value (e.g., "0.9")
            - If multiple cells were imputed: comma-separated list in column
              order (e.g., "0.9, 0.7, 0.5")
            - Leave blank for rows with no imputations.

            7) Add a new column named "source":
            - For rows where you imputed any cells, set this to a JSON string
              containing an array of objects.
            - One object per imputed column, each with:
            {{"column": "COLNAME", "provenance": "IDENTIFIER"}}
            - Use a concise, canonical identifier
              (e.g., dataset name, file path).
            - For rows with no imputations, leave this column blank.

            8) Write the working copy to: {output_path}

            Format:
            - Output raw JSON only
              (not wrapped in markdown code blocks or backticks)
            - Then a 3–5 sentence prose block
            - Then on a final line output exactly: <done/>
            - Do not add any other text or formatting.

            Rules:
            - "Missing" = (pandas) NA/NaN or (Polars) null/NaN/None,
              or for strings (after trim+lowercase) one of
              {{"", "na", "unknown", "null"}}.
            - Use the existing "horizon_id" column for referencing rows in JSON.
            - Prefer vectorized ops; avoid for loops and
              manual string processing.
            - Preserve row and column order and column dtypes; do not drop rows
              and do not alter non-missing values.
            - Deterministic transfer hints:
                - pandas: use merge/update/combine_first for authoritative
                  copy-over when keys or indexes align.
                - polars: use join/with_columns/coalesce/fill_null
                  for the same effect.

            Failure policy:
            - On any exception: include one short 'error:' line in the prose,
              adjust once (e.g., verify API with dir()/hasattr()/inspect),
              and retry exactly once.
            - If the second attempt also fails, stop, still write any
              successfully produced file if applicable, emit the required JSON
              (best-effort), the prose with the error line,
            and the final <done/> sentinel.
            """.strip(),
        )
    ]
)

# define a mapping dictionary that the prompt_builder node uses to map templates
# to their corresponding prompt_ids
PROMPT_TEMPLATES: dict[str, ChatPromptTemplate] = {
    'planner_v0_system': PLANNER_V0_SYSTEM,
    'planner_v0_user': PLANNER_V0_USER,
    # later:
    # 'evaluator_v0_system': EVALUATOR_V0_SYSTEM,
    # 'evaluator_v0_user': EVALUATOR_V0_USER ... and more
}
