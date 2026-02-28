"""Sanitization utilities for filenames, handles, and data processing."""

from pathlib import Path

import polars as pl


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
