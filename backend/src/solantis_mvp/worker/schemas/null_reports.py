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


class SampleMissingValueReport(MissingValueReport):
    """MissingValueReport built on the sampled frame. Spans index the
    sample, so they are not comparable with the full dataset's report."""
