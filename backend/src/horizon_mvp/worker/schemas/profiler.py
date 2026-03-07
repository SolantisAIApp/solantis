from pydantic import BaseModel

# null candidate profiles — LLM input for marker validation


class MarkerRowSample(BaseModel):
    row_index: int
    row: dict


class ColumnMarkerPairExploration(BaseModel):
    column_name: str
    marker_string: str
    # per-marker counts, not column-level totals
    null_count: int
    null_pct: float
    span_count: int  # number of distinct consecutive runs
    max_span_length: int  # length of the longest single run
    is_high_confidence: bool
    marker_rows_sample: list[MarkerRowSample]


class ColumnInfo(BaseModel):
    top_non_marker_values: list[dict]


class NullCandidateProfiles(BaseModel):
    column_marker_pairs: list[ColumnMarkerPairExploration]
    columns: dict[str, ColumnInfo]


# marker classification output — LLM output from structured_output tool


class MarkerClassificationItem(BaseModel):
    column_name: str
    marker_string: str
    is_missing: bool
    rationale: str


class MarkerClassificationOutput(BaseModel):
    classifications: list[MarkerClassificationItem]
