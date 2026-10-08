from typing import Literal

from pydantic import BaseModel

# (start_row, end_row) spans, both indices inclusive
ColRLE = list[tuple[int, int]]

# same (start_row, end_row) format, named separately for call-site clarity
DatasetRLE = list[tuple[int, int]]


class ColMissingReport(BaseModel):
    """Per-column null summary. Positional indices reference rows in the
    frame the report was built on."""

    name: str
    null_count: int
    null_pct: str  # pre-formatted e.g. "1.9%"
    pattern: Literal['single_block', 'multi_block', 'scattered']
    spans: ColRLE


class MissingValueReport(BaseModel):
    """Missing values in the target dataset — the source of truth for what
    counts as missing.

    A cell is missing when it holds a typed null. Blank and whitespace-only
    strings are converted to null at ingest, so they are included here.
    """

    n_rows: int
    n_cols: int  # excludes solantis_idx
    null_count: int
    null_pct: str  # pre-formatted e.g. "0.24%"
    rows_with_nulls: DatasetRLE
    columns: list[
        ColMissingReport
    ]  # sorted desc by null_count; only cols with nulls


class ColMissingSummary(BaseModel):
    """One column of the missing value summary. It says how much of the
    column is missing and which columns are missing in exactly the same
    rows."""

    name: str
    null_count: int
    null_pct: str  # pre-formatted e.g. "7.9%"
    pattern: Literal['single_block', 'multi_block', 'scattered']
    # columns that are always missing in the same rows as this one
    missing_together_with: list[str]


class MissingValueReportSummary(BaseModel):
    """A short version of MissingValueReport for LLM prompts. It keeps the
    counts per column and drops the row positions, so its size does not
    grow with the data."""

    n_rows: int
    n_cols: int  # the dataset's columns, excludes solantis_idx
    null_count: int  # missing cells in the covered columns
    null_pct: str  # their share of the covered cells, e.g. "26.95%"
    rows_with_nulls_count: int  # rows with at least one missing value
    columns: list[ColMissingSummary]  # sorted desc by null_count


class SampleMissingValueReport(MissingValueReport):
    """MissingValueReport built on the sampled frame. Spans index the
    sample, so they are not comparable with the full dataset's report."""
