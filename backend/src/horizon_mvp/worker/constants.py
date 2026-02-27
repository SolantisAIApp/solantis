from typing import Set

import polars as pl

# Define constants for LangGraph
MAGIC_BYTE = b'PAR1'
REDIS_URI = 'redis://default:7nwzStRb5LyjC6gox6U50oxWDNUSkyWy@redis-17672.c279.us-central1-1.gce.redns.redis-cloud.com:17672'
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
]
# Define subsets of missing values that belong in safe nulls and maybe nulls
SAFE_NULLS: Set[str] = {'', '\\n', '<null>', '<na>', '(null)'}
MAYBE_NULLS: Set[str] = {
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
}

# Polars dtype classification
NUMERIC_TYPES = frozenset(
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
        pl.Float32,
        pl.Float64,
        pl.Decimal,
    }
)

CATEGORY_TYPES = frozenset({pl.Categorical, pl.Enum})

STRING_TYPES = frozenset({pl.Utf8, pl.String})

TEMPORAL_TYPES = (pl.Date, pl.Datetime, pl.Time)

# Sampler thresholds — if the dataset exceeds either limit, sample before
# passing to the planner prompt
SAMPLER_MAX_CELL_COUNT = 50_000  # rows * cols
SAMPLER_MAX_COL_COUNT = 75

# minimum acceptable average confidence across all imputed cells
MIN_IMPUTATION_CONFIDENCE = 0.4

# node name → type classification for logging
NODE_TYPES: dict[str, str] = {
    'load_null_profiler': 'preprocessing',
    'profiler': 'preprocessing',
    'sampler': 'preprocessing',
    'prompt_builder': 'preprocessing',
    'planner': 'core',
    'confidence_scorer': 'postprocessing',
    'graph_output_handler': 'postprocessing',
    'executor': 'core',
}
