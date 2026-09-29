"""Recover missing values from the web."""

from solantis_operators.web_lookup.extract import extract
from solantis_operators.web_lookup.fetch import SourceType, fetch, open_url
from solantis_operators.web_lookup.spot_check import spot_check

__all__ = ['SourceType', 'extract', 'fetch', 'open_url', 'spot_check']
