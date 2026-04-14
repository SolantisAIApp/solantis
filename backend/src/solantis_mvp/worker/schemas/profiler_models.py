from pydantic import BaseModel, Field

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
    """Semantic name and description for one source dataset."""

    original_handle: str = Field(
        description='The exact source_handle from the <source_handle> tag.'
    )
    semantic_handle: str = Field(
        description=(
            'A unique snake_case identifier (at most 4 words) that '
            'describes the real-world content of the source, e.g. '
            'customer_orders, employee_payroll.'
        )
    )
    description: str = Field(
        description=(
            'One sentence describing what the source contains, e.g. '
            '"Customer order records with order dates, amounts, and '
            'product IDs."'
        )
    )


class SourceSemanticHandles(BaseModel):
    """Semantic names and descriptions for all source datasets."""

    sources: list[SourceSemanticHandle]


# marker classification output — LLM structured output


class MarkerClassificationItem(BaseModel):
    column_name: str
    marker_string: str
    is_missing: bool
    rationale: str


class MarkerClassificationOutput(BaseModel):
    classifications: list[MarkerClassificationItem]
