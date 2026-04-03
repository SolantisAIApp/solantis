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
    top_non_marker_values: list


class NullCandidateProfiles(BaseModel):
    column_marker_pairs: list[ColumnMarkerPairExploration]
    columns: dict[str, ColumnInfo]


# semantic source handle generation — LLM structured output


class SourceSemanticHandle(BaseModel):
    # matches SourceMetadata.source_handle for lookup
    original_handle: str
    semantic_handle: str  # snake_case, e.g. verified_rent_measurements


class SourceSemanticHandles(BaseModel):
    sources: list[SourceSemanticHandle]


# marker classification output — LLM structured output


class MarkerClassificationItem(BaseModel):
    column_name: str
    marker_string: str
    is_missing: bool
    rationale: str


class MarkerClassificationOutput(BaseModel):
    classifications: list[MarkerClassificationItem]
