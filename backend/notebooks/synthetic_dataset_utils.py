"""Utilities for building synthetic datasets.
Provides missing-value detection helpers
and a controlled null-injection function. All functions are stateless except
scatter_nulls, which takes an explicit rng instance so each notebook maintains
its own reproducible random state.
"""
from __future__ import annotations

from typing import TYPE_CHECKING, Set

import polars as pl

if TYPE_CHECKING:
    import numpy as np


def build_missing_indicator(
    df: pl.DataFrame,
    float_types: set,
    marker_set: Set[str],
) -> pl.DataFrame:
    """Boolean DataFrame — True where a cell is considered missing.
    Covers NaN (float), typed null, and any marker_set string."""
    return df.select([
        (pl.col(c).is_null() | pl.col(c).is_nan()).alias(c)
        if df[c].dtype in float_types
        else (pl.col(c).is_null() | pl.col(c).is_in(list(marker_set))).alias(c)
        if df[c].dtype == pl.String
        else pl.col(c).is_null().alias(c)
        for c in df.columns
    ])


def build_missing_type_df(
    df: pl.DataFrame,
    float_types: set,
    marker_set: Set[str],
) -> pl.DataFrame:
    """Per-cell missing label: 'nan', 'null', marker text, or None (not missing)."""
    return df.select([
        pl.when(pl.col(c).is_nan()).then(pl.lit('nan'))
          .when(pl.col(c).is_null()).then(pl.lit('null'))
          .otherwise(pl.lit(None)).alias(c)
        if df[c].dtype in float_types
        else pl.when(pl.col(c).is_null()).then(pl.lit('null'))
          .when(pl.col(c).is_in(list(marker_set))).then(pl.col(c))
          .otherwise(pl.lit(None)).alias(c)
        if df[c].dtype == pl.String
        else pl.when(pl.col(c).is_null()).then(pl.lit('null'))
          .otherwise(pl.lit(None)).alias(c)
        for c in df.columns
    ])


def scatter_nulls(
    df: pl.DataFrame,
    col: str,
    n: int,
    row_filter: pl.Expr,
    rng: "np.random.Generator",
) -> pl.DataFrame:
    """Null out n randomly chosen eligible rows in col.
    row_filter restricts the pool; already-null/NaN rows are excluded."""
    float_types = {pl.Float32, pl.Float64}
    eligible = (
        df.with_row_index('_idx')
        .filter(row_filter)
        .filter(pl.col(col).is_not_null())
    )
    if df[col].dtype in float_types:
        eligible = eligible.filter(~pl.col(col).is_nan())
    avail = eligible['_idx'].to_list()
    null_idx = set(int(i) for i in rng.choice(avail, size=min(n, len(avail)), replace=False))
    return (
        df.with_row_index('_idx')
        .with_columns(
            pl.when(pl.col('_idx').is_in(null_idx))
              .then(pl.lit(None).cast(df[col].dtype))
              .otherwise(pl.col(col))
              .alias(col)
        )
        .drop('_idx')
    )
