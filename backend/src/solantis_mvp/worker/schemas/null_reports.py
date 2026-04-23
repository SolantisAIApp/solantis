from typing import Dict, Literal, Optional

from pydantic import BaseModel, model_validator

# (start_row, end_row) spans, both indices inclusive
ColRLE = list[tuple[int, int]]

# same (start_row, end_row) format, named separately for call-site clarity
DatasetRLE = list[tuple[int, int]]


class TypedColMissingReport(BaseModel):
    """Per-column profile for typed nulls (Polars null and float NaN)."""

    raw_dtype: str
    null_count: int
    null_pct: float
    first_null_row: Optional[int] = None
    last_null_row: Optional[int] = None
    # keys: 'null' (from is_null()), 'nan' (from is_nan() on floats)
    # spans are (start_row, end_row) inclusive
    rle_by_type: Dict[str, ColRLE]


class MarkerColMissingReport(BaseModel):
    """Per-column profile for string marker nulls (e.g. 'N/A', 'unknown')."""

    raw_dtype: str
    null_count: int
    null_pct: float
    first_null_row: Optional[int] = None
    last_null_row: Optional[int] = None
    # keys: marker strings e.g. 'na', 'none', 'unknown'
    # spans are (start_row, end_row) inclusive
    rle_by_marker: Dict[str, ColRLE]


class TypedNullReport(BaseModel):
    """Dataset-level report for typed nulls (Polars null and float NaN)."""

    null_count: int
    null_pct: float
    rows_with_nulls: DatasetRLE
    columns: Dict[str, TypedColMissingReport]


class MarkerNullReport(BaseModel):
    """Dataset-level report for string marker nulls."""

    null_count: int
    null_pct: float
    markers_used: list[str]
    high_confidence_markers: list[str]
    ambiguous_markers: list[str]
    rows_with_nulls: DatasetRLE
    columns: Dict[str, MarkerColMissingReport]

    @model_validator(mode='after')
    def ensure_unique_markers(self) -> 'MarkerNullReport':
        if len(self.markers_used) != len(set(self.markers_used)):
            raise ValueError('markers_used must be unique')
        return self


class MissingValueReport(BaseModel):
    """Dataset missing values profile, split by null type."""

    n_rows: int
    n_cols: int
    typed_null_report: TypedNullReport
    marker_null_report: MarkerNullReport


class ValidatedMarkerNullReport(BaseModel):
    """MarkerNullReport filtered to LLM-confirmed markers only."""

    null_count: int
    null_pct: float
    markers_used: list[str]
    rows_with_nulls: DatasetRLE
    columns: Dict[str, MarkerColMissingReport]


class ValidatedMissingValueReport(BaseModel):
    """MissingValueReport with marker_null_report filtered to confirmed
    markers."""

    n_rows: int
    n_cols: int
    typed_null_report: TypedNullReport
    marker_null_report: ValidatedMarkerNullReport


class AlignedColNullReport(BaseModel):
    """Per-column null summary for the working (aligned + optionally sampled)
    dataset. Positional indices reference rows in aligned_df."""

    name: str
    null_count: int
    null_pct: str  # pre-formatted e.g. "1.9%"
    pattern: Literal['single_block', 'multi_block', 'scattered']
    spans: list[
        tuple[int, int]
    ]  # (start_row, end_row) inclusive, within aligned_df


class AlignedNullReport(BaseModel):
    """Null summary for the working dataset — built after marker nullification
    and dtype alignment (and optional sampling in the sample graph).

    Replaces ValidatedMissingValueReport for the JSON sample and planner
    prompt paths: marker/typed distinction is gone (all markers already
    converted to typed nulls), and indices are always valid for aligned_df.
    """

    n_rows: int
    n_cols: int  # excludes solantis_id
    null_count: int
    null_pct: str  # pre-formatted e.g. "0.24%"
    rows_with_nulls: list[tuple[int, int]]
    columns: list[
        AlignedColNullReport
    ]  # sorted desc by null_count; only cols with nulls
