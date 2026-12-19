from pathlib import Path
from typing import Literal

import polars as pl

# cap Celery's per-process Redis pools to stay under Redis Cloud free tier's
# 30-connection limit across API + graph worker + notebook worker. May be
# raised per-env later if prod sees many users submitting tasks or polling
# /result at the same time, or if we refactor graphs to fan-out (group/chord).
CELERY_BROKER_POOL_LIMIT = 2
CELERY_REDIS_MAX_CONNECTIONS = 2

# Directory paths
WORKER_DIR = Path(__file__).parent
PROMPTS_DIR = WORKER_DIR / 'prompts'

# Define constants for LangGraph
MAGIC_BYTE = b'PAR1'
# Polars dtype classification
INTEGER_TYPES = frozenset(
    {
        pl.Int8,
        pl.Int16,
        pl.Int32,
        pl.Int64,
        pl.Int128,
        pl.UInt8,
        pl.UInt16,
        pl.UInt32,
        pl.UInt64,
    }
)

FLOAT_TYPES = frozenset({pl.Float32, pl.Float64})

NUMERIC_TYPES = INTEGER_TYPES | FLOAT_TYPES | frozenset({pl.Decimal})

CATEGORY_TYPES = frozenset({pl.Categorical, pl.Enum})

STRING_TYPES = frozenset({pl.Utf8, pl.String})

TEMPORAL_TYPES = (pl.Date, pl.Datetime, pl.Time)

# Sampler thresholds
SAMPLING_CELL_THRESHOLD = 25_000  # rows * cols
COL_COUNT_SAMPLING_THRESHOLD = 40

# Dataset dimension classification
WIDE_DATASET_COL_THRESHOLD = 40
TEXT_HEAVY_STRING_COL_RATIO = 0.25
TEXT_HEAVY_AVG_STR_LENGTH = 80

# minimum acceptable average confidence across all filled cells
MIN_RECOVERY_CONFIDENCE = 0.4

# provenance handles that name no uploaded source file
TARGET_INTERNAL_HANDLE = 'target_internal'
PUBLIC_WEB_HANDLE = 'public_web'
SOURCELESS_HANDLES = frozenset({TARGET_INTERNAL_HANDLE, PUBLIC_WEB_HANDLE})

# reason for missing values the plan neither fills nor explains
NO_LEFT_EMPTY_REASON = 'No reason was given for these values.'

# why a recovered value was dropped instead of committed to the output
UncommittedReason = Literal[
    'wrong_dtype',
    'unknown_source',
    'value_not_in_source',
    'no_source_annotation',
    'source_lookup_failed',
    'cell_not_missing',
]

# user-facing phrasing per reason, rendered after a value count:
# "10 not found in the annotated source"
UNCOMMITTED_REASON_LABELS: dict[str, str] = {
    'wrong_dtype': 'did not match the column data type',
    'unknown_source': 'annotated with an unknown source',
    'value_not_in_source': 'not found in the annotated source',
    'no_source_annotation': 'recorded without a source to check them against',
    'source_lookup_failed': 'could not be looked up in their source',
    'cell_not_missing': 'written to cells that were not missing',
}

DatasetSizeCategory = Literal['text_heavy', 'wide', 'narrow_medium']

# JSON sample row counts per dataset size category
JSON_SAMPLE_ROWS: dict[DatasetSizeCategory, int] = {
    'text_heavy': 8,
    'wide': 20,
    'narrow_medium': 40,
}
# token budget for the serialized JSON sample passed to the planner prompt
JSON_SAMPLE_MAX_TOKENS = 12_000
# string values longer than this are truncated before token counting
JSON_SAMPLE_STRING_TRUNCATE_LENGTH = 200

# a column whose runs of missing rows are 3 rows long or shorter on average
# counts as "scattered", with longer runs on average it counts as
# "multi_block"
NULL_SCATTERED_AVG_SPAN_THRESHOLD = 3.0

# a run's planning or filling stops after 15 minutes, far above what a working
# run needs; the hard limit kills a task that ignores the stop
GRAPH_TASK_SOFT_TIME_LIMIT_SECONDS = 900
GRAPH_TASK_TIME_LIMIT_SECONDS = 960
# a Slack alert goes out when a run costs more than the $2 ceiling, or when
# planning or filling takes longer than 6 minutes, 1.5 times the slowest
# planning of the saved runs
ALERT_MAX_COST_USD = 2.0
ALERT_MAX_PART_SECONDS = 360
