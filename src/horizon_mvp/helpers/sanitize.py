"""Sanitization utilities for filenames, handles, and data processing."""

from pathlib import Path


def generate_handle(s3_key: str, max_length: int = 50) -> str:
    """Generate sanitized LLM-friendly file-handle from S3 key.

    Extracts filename from a S3 key, removes extension and special characters,
    keeps only alphanumeric and underscores.

    Args:
        s3_key: S3 object key (e.g., 'data/sales.csv')
        max_length: Maximum length for the handle (default: 50)

    Returns:
        Sanitized handle string, or 'source' if empty after sanitization

    Examples:
        >>> generate_handle('data/sales.csv', max_length=50)
        'sales'
        >>> generate_handle('Customer Data (2023).csv')
        'CustomerData2023'
    """
    # extract filename from S3 key without extension
    original_name = Path(s3_key).stem

    # keep only alphanumeric characters and underscores
    sanitized = ''.join(c for c in original_name if c.isalnum() or c == '_')

    # truncate to max length, fallback to 'source' if empty
    return sanitized[:max_length] if sanitized else 'source'
