"""Recover missing values from the web."""

from solantis_operators.web_lookup.extract import extract
from solantis_operators.web_lookup.fetch import SourceType, fetch, open_url

__all__ = ['SourceType', 'extract', 'fetch', 'open_url']
