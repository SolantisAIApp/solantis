"""Fixed values the API and the worker share, never overwritten by env."""

PARQUET_MAGIC_BYTE = b'PAR1'

# 24 hours — for Celery result expiry, checkpoint TTL, paused-run markers and
# the links of filtered downloads
TTL_SECONDS = 86400

# currently accepted target and source input file extensions
TARGET_EXTENSIONS = frozenset({'.csv', '.parquet'})
SOURCE_EXTENSIONS = frozenset({'.csv', '.parquet'})
