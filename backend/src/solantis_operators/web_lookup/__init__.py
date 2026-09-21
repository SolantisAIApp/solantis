"""Recover missing values from the web."""

from solantis_operators.web_lookup.extract import extract
from solantis_operators.web_lookup.fetch import (
    RequestType,
    fetch,
    template_columns,
)

__all__ = ['RequestType', 'extract', 'fetch', 'template_columns']
