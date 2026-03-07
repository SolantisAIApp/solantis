from typing import Annotated, Literal, Union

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


# advanced_dataset_exploration tool — operation input schemas

MAX_N = 20  # max values for top_n_values and random_values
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


AnalysisSpec = Union[
    TopNValuesSpec,
    RandomValuesSpec,
    RowContextSpec,
    MarkerCooccurrenceSpec,
    ColumnStatsSpec,
]


# marker classification output — LLM structured output


class MarkerClassificationItem(BaseModel):
    column_name: str
    marker_string: str
    is_missing: bool
    rationale: str


class MarkerClassificationOutput(BaseModel):
    classifications: list[MarkerClassificationItem]
