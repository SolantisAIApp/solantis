"""Sanitization utilities for filenames, handles, and data processing."""

from pathlib import Path


def sanitize_handle(handle: str, max_length: int = 50) -> str:
    """Reduce a handle to the characters every consumer accepts.

    A handle names a source in prompts, in the provenance string of a
    fill, and in the notebook variable the source loads into, so it is
    kept to alphanumerics and underscores.

    Args:
        handle: Raw handle, e.g. one an LLM proposed.
        max_length: Maximum length for the handle (default: 50)

    Returns:
        Sanitized handle string, or 'source' if empty after sanitization

    Examples:
        >>> sanitize_handle('customer_orders')
        'customer_orders'
        >>> sanitize_handle('Customer Orders (2023)')
        'CustomerOrders2023'
    """
    sanitized = ''.join(
        char for char in handle if char.isalnum() or char == '_'
    )
    return sanitized[:max_length] if sanitized else 'source'


def generate_handle(s3_key: str, max_length: int = 50) -> str:
    """Generate sanitized LLM-friendly file-handle from S3 key.

    Extracts filename from a S3 key, removes extension, timestamp, run_id,
    and special characters. Keeps only alphanumeric and underscores.

    Args:
        s3_key: S3 object key (e.g., 'data/sales_20251220_abc123.csv')
        max_length: Maximum length for the handle (default: 50)

    Returns:
        Sanitized handle string, or 'source' if empty after sanitization

    Examples:
        >>> generate_handle('data/sales.csv', max_length=50)
        'sales'
        >>> generate_handle('data/sales_20251220205755_016dc8e1.csv')
        'sales'
        >>> generate_handle('Customer Data (2023).csv')
        'CustomerData2023'
    """
    # extract filename from S3 key without extension
    original_name = Path(s3_key).stem

    # strip trailing timestamp and run_id segments; requires name like:
    # {base}_{timestamp}_{run_id}
    parts = original_name.split('_')
    if len(parts) >= 3:
        parts = parts[:-2]
    cleaned_name = '_'.join(parts)

    # keep only alphanumeric characters and underscores, truncate to
    # max length, fallback to 'source' if empty
    return sanitize_handle(cleaned_name, max_length)
