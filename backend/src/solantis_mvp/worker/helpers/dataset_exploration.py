"""Utilities for exploring raw datasets."""

import json
from typing import Annotated, Literal, Union

import polars as pl
from langchain_core.tools import InjectedToolArg, tool
from pydantic import BaseModel, Field

from solantis_mvp.worker.helpers.sanitize import (
    as_normalized_str_series,
    cast_polars_scalar_to_float,
)
from solantis_mvp.worker.schemas.null_reports import MarkerNullReport

# advanced_dataset_exploration tool — operation input schemas

MAX_N = 20  # max values for top_n_values and n_random_values
MAX_CONTEXT_ROWS = 10  # max surrounding rows for row_context


class TopNValuesSpec(BaseModel):
    op: Literal['top_n_values']
    column: str
    marker: str
    n: Annotated[int, Field(gt=0, le=MAX_N)]


class RandomValuesSpec(BaseModel):
    op: Literal['n_random_values']
    column: str
    marker: str
    n: Annotated[int, Field(gt=0, le=MAX_N)]


class RowContextSpec(BaseModel):
    op: Literal['row_context']
    column: str
    marker: str
    n: Annotated[int, Field(gt=0, le=MAX_CONTEXT_ROWS)]


class MarkerCooccurrenceSpec(BaseModel):
    op: Literal['marker_cooccurrence']
    marker: str


class ColumnStatsSpec(BaseModel):
    op: Literal['column_stats']
    column: str


AnalysisSpec = Annotated[
    Union[
        TopNValuesSpec,
        RandomValuesSpec,
        RowContextSpec,
        MarkerCooccurrenceSpec,
        ColumnStatsSpec,
    ],
    Field(discriminator='op'),
]


@tool
def advanced_dataset_exploration(
    spec: str,  # only arg the LLM must pass
    df: Annotated[pl.DataFrame, InjectedToolArg],  # injected by node
    marker_null_report: Annotated[MarkerNullReport, InjectedToolArg],
) -> str:
    """Return targeted dataset analysis for one exploration request.

    Use this tool only for ambiguous (column, marker) pairs when
    null_candidate_profiles does not provide enough evidence to decide
    whether the marker is a genuine null indicator.

    Input: JSON with an "op" field that selects the operation, plus
    the required arguments for that operation. All fields required:
    - {"op": "top_n_values",        "column": ..., "marker": ..., "n": ...}
    - {"op": "n_random_values",     "column": ..., "marker": ..., "n": ...}
    - {"op": "row_context",         "column": ..., "marker": ..., "n": ...}
    - {"op": "marker_cooccurrence", "marker": ...}
    - {"op": "column_stats",        "column": ...}
    """
    return _run_advanced_dataset_exploration(spec, df, marker_null_report)


def _run_advanced_dataset_exploration(
    spec: str,
    df: pl.DataFrame,
    marker_null_report: MarkerNullReport,
) -> str:
    """Dispatch an analysis request to the correct operation and return
    the result as a JSON string."""
    parsed_spec: AnalysisSpec = _parse_spec(spec)

    if isinstance(parsed_spec, TopNValuesSpec):
        return _top_n_values(parsed_spec, df)
    if isinstance(parsed_spec, RandomValuesSpec):
        return _n_random_values(parsed_spec, df)
    if isinstance(parsed_spec, RowContextSpec):
        return _row_context(parsed_spec, df, marker_null_report)
    if isinstance(parsed_spec, MarkerCooccurrenceSpec):
        return _marker_cooccurrence(parsed_spec, marker_null_report)
    # all remaining ops are ColumnStatsSpec, due to the discriminator
    return _column_stats(parsed_spec, df)


def _parse_spec(spec: str) -> AnalysisSpec:
    """Parse the raw JSON spec string the LLM passed into the correct typed spec
    model.

    Uses the op field as discriminator to select the right model.
    Raises ValueError for unknown ops or malformed input.
    """
    # LLMs occasionally pass a parsed dict instead of a JSON string
    if isinstance(spec, dict):
        raw = spec
    else:
        try:
            raw = json.loads(spec)
        except json.JSONDecodeError as exc:
            raise ValueError(f'spec must be valid JSON: {exc}') from exc

    op = raw.get('op')
    op_to_model = {
        'top_n_values': TopNValuesSpec,
        'n_random_values': RandomValuesSpec,
        'row_context': RowContextSpec,
        'marker_cooccurrence': MarkerCooccurrenceSpec,
        'column_stats': ColumnStatsSpec,
    }
    if op not in op_to_model:
        raise ValueError(f'Unknown op {op!r}. Allowed: {list(op_to_model)}')
    return op_to_model[op](**raw)


def _top_n_values(spec: TopNValuesSpec, df: pl.DataFrame) -> str:
    """Return the top n non-marker values by frequency for a column."""
    # Lowercase, then collapse runs of whitespace to a single space (same
    # normalization as the null report’s marker keys).
    marker_norm = ' '.join(spec.marker.lower().split())
    # Cells must be compared as normalized strings for comparison with string
    # markers.
    normalized = as_normalized_str_series(df[spec.column])
    top_values = (
        # filter to values without the marker
        df.filter(~normalized.is_in([marker_norm]))
        .select(pl.col(spec.column).drop_nulls())[spec.column]
        .value_counts(sort=True)
        # return the top n values by frequency
        .head(spec.n)
        # get just the values, not the counts for requested column
        .get_column(spec.column)
        .to_list()
    )
    return json.dumps({'top_n_values': top_values})


def _n_random_values(spec: RandomValuesSpec, df: pl.DataFrame) -> str:
    """Return n random non-marker values from a column."""
    # Same as _top_n_values: lowercase + collapse whitespace.
    marker_norm = ' '.join(spec.marker.lower().split())
    normalized = as_normalized_str_series(df[spec.column])
    non_marker_series = df.filter(~normalized.is_in([marker_norm])).select(
        pl.col(spec.column).drop_nulls()
    )[spec.column]
    # cap n at the actual number of available values
    sample_size = min(spec.n, len(non_marker_series))
    random_values = non_marker_series.sample(sample_size, seed=42).to_list()
    return json.dumps({'n_random_values': random_values})


def _row_context(
    spec: RowContextSpec,
    df: pl.DataFrame,
    marker_null_report: MarkerNullReport,
) -> str:
    """Return n rows before and after the first marker occurrence."""
    spans = marker_null_report.columns[spec.column].rle_by_marker[spec.marker]
    # use the first row of the first span as the anchor marker row
    marker_row_index = spans[0][0]
    # start at n rows before the marker row
    context_start = max(0, marker_row_index - spec.n)
    # end n rows after the marker row
    context_end = min(len(df), marker_row_index + spec.n + 1)
    # return the rows as a list of dicts
    context_rows = df[context_start:context_end].to_dicts()
    return json.dumps(
        {
            'marker_row_index': marker_row_index,
            'context_rows': context_rows,
        },
        # convert all types that can't be serialized to JSON to strings
        default=str,
    )


def _marker_cooccurrence(
    spec: MarkerCooccurrenceSpec,
    marker_null_report: MarkerNullReport,
) -> str:
    """Return all columns containing this marker and their null counts."""
    cooccurrence = {}
    # loop through all columns in the marker null report
    for col, col_report in marker_null_report.columns.items():
        # get the spans for the marker in this column
        spans = col_report.rle_by_marker.get(spec.marker)
        if spans is None:
            continue
        # each span is (start, end) inclusive, so length = end - start + 1
        # sum the lengths of all spans to get the total null count for column
        cooccurrence[col] = sum(end - start + 1 for start, end in spans)
    return json.dumps({'marker_cooccurrence': cooccurrence})


def _column_stats(spec: ColumnStatsSpec, df: pl.DataFrame) -> str:
    """Return statistical properties of a column.

    typed_null_count: Polars-typed nulls
    unique_value_count: number of distinct values
    numeric_parseable_ratio: fraction of non-null values that cast to
        Float64 — indicates how numeric-like the column is
    date_parseable_ratio: fraction of non-null values that cast to Date
        — indicates how date-like the column is
    avg_string_length: mean character length of non-null values
    """
    column_series = df[spec.column]
    # drop nulls from the column series, not NaNs
    non_null_series = column_series.drop_nulls()
    non_null_count = len(non_null_series)

    typed_null_count = int(column_series.null_count())
    unique_value_count = int(column_series.n_unique())

    # return early if there are no non-null values in the column
    if non_null_count == 0:
        return json.dumps(
            {
                'typed_null_count': typed_null_count,
                'unique_value_count': unique_value_count,
                'numeric_parseable_ratio': 0.0,
                'date_parseable_ratio': 0.0,
                'avg_string_length': 0.0,
            }
        )

    # strict=False returns null for unparseable values instead of raising
    # this lets us count successes without try/except
    numeric_parseable_count = int(
        non_null_series.cast(pl.Float64, strict=False).drop_nulls().len()
    )
    numeric_parseable_ratio = numeric_parseable_count / non_null_count

    date_parseable_count = int(
        non_null_series.cast(pl.Date, strict=False).drop_nulls().len()
    )
    date_parseable_ratio = date_parseable_count / non_null_count

    # cast to String before measuring lengths to handle non-string columns
    _mean = non_null_series.cast(pl.String).str.len_chars().mean()
    avg_string_length = cast_polars_scalar_to_float(_mean, default=0.0)

    return json.dumps(
        {
            'typed_null_count': typed_null_count,
            'unique_value_count': unique_value_count,
            'numeric_parseable_ratio': round(numeric_parseable_ratio, 4),
            'date_parseable_ratio': round(date_parseable_ratio, 4),
            'avg_string_length': round(avg_string_length, 2),
        }
    )
