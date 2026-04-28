from pathlib import Path
from typing import Literal, Set

import polars as pl

TTL_SECONDS = 86400  # 24 hours — for Celery result expiry and checkpoint TTL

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
MISSING_VALUE_MARKERS: list[str] = [
    '',
    'null',
    'nan',
    '?',
    'na',
    'n/a',
    '-',
    '--',
    '0',
    'unknown',
    'missing',
    'tbd',
    'nd',
    'n.d.',
    '999',
    '9999',
    'inf',
    '-inf',
    'none',
    '\\n',
    '<null>',
    '<na>',
    '(null)',
    'nat',
    'nil',
    'not applicable',
    '#n/a',
    'tbc',
    'tbd',
    '#value!',
    '#div/0!',
]
# Define subsets of missing values that belong in safe nulls and maybe nulls
HIGH_CONFIDENCE_NULL_MARKERS: Set[str] = {'', '\\n', '<null>', '<na>', '(null)'}
AMBIGUOUS_NULL_MARKERS: Set[str] = {
    'na',
    'n/a',
    '-',
    '--',
    '0',
    'unknown',
    'missing',
    'tbd',
    'nd',
    'n.d.',
    '999',
    '9999',
    'inf',
    '-inf',
    'none',
    'null',
    'nan',
    '?',
    'nat',
    'nil',
    'not applicable',
    '#n/a',
    'tbc',
    'tbd',
    '#value!',
    '#div/0!',
}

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

# Defined as marker type x number of columns, if this is large the sample
# size needs to be reduced to avoid LLM rate limit issues
PROFILER_MARKER_SAMPLE_COMPRESS_THRESHOLD = 80_000
PROFILER_MARKER_ROWS_HIGH_CONF = 5
PROFILER_MARKER_ROWS_AMBIGUOUS = 10
PROFILER_MARKER_ROWS_COMPRESSED = 2

# Sampler thresholds
SAMPLING_CELL_THRESHOLD = 25_000  # rows * cols
COL_COUNT_SAMPLING_THRESHOLD = 40

# Dataset dimension classification
WIDE_DATASET_COL_THRESHOLD = 40
TEXT_HEAVY_STRING_COL_RATIO = 0.25
TEXT_HEAVY_AVG_STR_LENGTH = 80

# minimum acceptable average confidence across all imputed cells
MIN_IMPUTATION_CONFIDENCE = 0.4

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

# AlignedNullReport: avg span length at or below this threshold classifies
# missingness as "scattered" (mostly single-rows); above it is "multi_block"
ALIGNED_NULL_SCATTERED_AVG_SPAN_THRESHOLD = 3.0

# node name → type classification for logging
NODE_TYPES: dict[str, str] = {
    'load_null_profiler': 'preprocessing',
    'profiler': 'preprocessing',
    'sampler': 'preprocessing',
    'planner': 'core',
    'confidence_scorer': 'postprocessing',
    'graph_output_handler': 'postprocessing',
    'executor': 'core',
}
