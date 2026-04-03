"""Sanitization utilities for filenames, handles, and data processing."""

import math
import numbers
from pathlib import Path
from typing import Any, cast

import polars as pl


def json_safe_nested_primitives(obj: Any) -> Any:
    """Recursively convert nested data to JSON primitives and plain containers.

    Numpy and Polars numbers become Python ``int`` / ``float`` (JSON numbers);
    non-finite floats become ``None`` (JSON null). Walks ``dict``, ``list``,
    and ``tuple`` (tuples become lists). Strings, booleans, and ``None`` are
    unchanged. Other types are returned as-is.

    Args:
        obj: Nested ``dict``, ``list``, or ``tuple``, or a single value.

    Returns:
        Same nesting shape, with JSON primitives (and arrays/objects of them)
        suitable for strict JSON encoders.
    """
    if obj is None:
        return None
    if isinstance(obj, dict):
        return {k: json_safe_nested_primitives(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [json_safe_nested_primitives(v) for v in obj]
    if isinstance(obj, tuple):
        return [json_safe_nested_primitives(v) for v in obj]
    if isinstance(obj, bool):
        return obj
    if isinstance(obj, str):
        return obj
    if isinstance(obj, numbers.Integral) and not isinstance(obj, bool):
        return int(obj)
    if isinstance(obj, numbers.Real) and not isinstance(obj, bool):
        v = float(obj)
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    return obj


def cast_polars_scalar_to_float(
    x: object | None, *, default: float = 0.0
) -> float:
    """Cast a Polars/numpy scalar (e.g. ``Series.mean()``) to Python ``float``.

    Args:
        x: Typically a numeric scalar from ``Series.mean()`` or similar; any
            value accepted by ``float(...)``, or ``None``.
        default: Substitute when the value is ``None``, NaN, or inf.

    Returns:
        A finite builtin ``float``.
    """
    if x is None:
        return default
    v = float(cast(Any, x))
    if math.isnan(v) or math.isinf(v):
        return default
    return v


def as_normalized_str_series(series: pl.Series) -> pl.Series:
    """Normalize a Series to a comparable lowercase string form
    for string comparison with marker strings.

    Casts to string, trims leading/trailing whitespace, lowercases,
    and replaces runs of whitespace (space, tab, newline, carriage
    return) with a single space.

    Args:
        series: Any Polars Series

    Returns:
        Normalized Utf8 Series ready for string comparison
        with marker strings.
    """
    return (
        series.cast(pl.Utf8, strict=False)
        .str.strip_chars()
        .str.to_lowercase()
        # replace runs of whitespace (space, tab, newline,
        # carriage return) with a single space
        .str.replace_all(r'\s+', ' ')
    )


def generate_handle(s3_key: str, max_length: int = 50) -> str:
    """Generate sanitized handle from S3 key.

    Extracts filename, removes extension and special characters,
    keeps only alphanumeric and underscores.

    Args:
        s3_key: S3 object key (e.g., 'data/sales.csv')
        max_length: Maximum length for the handle (default: 50)

    Returns:
        Sanitized handle string, or 'source' if empty after sanitization

    Examples:
        >>> generate_handle('data/sales.csv')
        'sales'
        >>> generate_handle('Customer Data (2023).csv')
        'CustomerData2023'
        >>> generate_handle('file_v2.parquet')
        'file_v2'
        >>> generate_handle('hkhskhsh787s90iw_)_.parquet')
        'hkhskhsh787s90iw_'
    """
    # Extract filename without extension
    original_name = Path(s3_key).stem

    # Keep only alphanumeric characters and underscores
    sanitized = ''.join(c for c in original_name if c.isalnum() or c == '_')

    # Truncate to max length, fallback to 'source' if empty
    return sanitized[:max_length] if sanitized else 'source'
