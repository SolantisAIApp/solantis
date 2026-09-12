"""Deterministic operators that recover missing values in a dataset.

Each operator implements one recovery strategy as a fixed sequence of
steps over lazy Polars frames, producing a mask of candidate fill values
with their provenance.
"""

__version__ = '0.1.0'
