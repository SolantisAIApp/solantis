import logging

import polars as pl

from solantis_mvp.worker.constants import FLOAT_TYPES, INTEGER_TYPES
from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.null_reports import ValidatedMissingValueReport

log = logging.getLogger('horizon.graph')


def _profile_dtype_to_polars(profile_dtype: str) -> type[pl.DataType] | None:
    """Convert profile dtype string to Polars dtype.

    Args:
        profile_dtype: Profile dtype string

    Returns:
        Polars dtype or None if not found
    """
    dtype_norm = str(profile_dtype).lower()
    if 'datetime' in dtype_norm:
        return pl.Datetime
    if 'date' in dtype_norm:
        return pl.Date
    if 'time' in dtype_norm:
        return pl.Time
    if 'int' in dtype_norm:
        return pl.Int64
    if 'float' in dtype_norm or 'decimal' in dtype_norm:
        return pl.Float64
    if 'string' in dtype_norm or 'utf8' in dtype_norm:
        return pl.Utf8
    if 'bool' in dtype_norm:
        return pl.Boolean
    return None


def _replace_markers_with_null(
    df: pl.DataFrame,
    validated_report: ValidatedMissingValueReport,
) -> pl.DataFrame:
    """Replace confirmed marker strings with typed null per column.

    Args:
        df: Frame that may still contain marker literals in cells.
        validated_report: LLM-confirmed (column, marker) pairs.

    Returns:
        DataFrame with marker values replaced by ``null``.
    """
    marker_cols = validated_report.marker_null_report.columns
    replacements: list[pl.Expr] = []

    for col, col_report in marker_cols.items():
        if col not in df.columns:
            continue
        raw_markers = list(col_report.rle_by_marker.keys())
        if not raw_markers:
            continue

        # cast markers to the column dtype — is_in rejects mixed types
        col_dtype = df[col].dtype
        if col_dtype in INTEGER_TYPES:
            markers: list = [int(m) for m in raw_markers]
        elif col_dtype in FLOAT_TYPES:
            markers = [float(m) for m in raw_markers]
        else:
            markers = raw_markers

        replacements.append(
            pl.when(pl.col(col).is_in(markers))
            .then(None)
            .otherwise(pl.col(col))
            .alias(col)
        )

    if replacements:
        df = df.with_columns(replacements)
        total = sum(r.null_count for r in marker_cols.values())
        log.info(
            f'Replaced {total} marker values with null '
            f'across {len(replacements)} columns.'
        )

    return df


def nullify_markers_and_align_to_profile(
    df: pl.DataFrame,
    profile: DatasetProfile,
    *,
    validated_report: ValidatedMissingValueReport | None = None,
    exclude_columns: set[str] | None = None,
) -> pl.DataFrame:
    """Replace confirmed markers with null, then cast columns to profile dtypes.

    Casts use ``strict=False`` (unparseable values become null).

    Args:
        df: Input frame.
        profile: Column metadata including target dtypes.
        validated_report: Per-column marker strings treated as missing; matching
            cells become null before dtype casts. Omit to skip marker removal.
        exclude_columns: Column names to skip entirely.

    Returns:
        Frame aligned to the profile.
    """
    if validated_report is not None:
        df = _replace_markers_with_null(df, validated_report)

    if not profile.columns:
        log.warning('Profile columns missing; skipping dtype alignment.')
        return df

    exclude = exclude_columns or set()
    # get all columns with metadata dict from the profile (created by profiler)
    for col, meta in profile.columns.items():
        if col in exclude or col not in df.columns:
            continue
        profile_dtype = meta.get('dtype') if meta else None
        if not profile_dtype:
            log.warning(f'Missing dtype for column {col}; skipping cast.')
            continue
        # get the Polars dtype which corresponds to the profile dtype
        target_dtype = _profile_dtype_to_polars(profile_dtype)
        if target_dtype is None:
            log.warning(f'Unknown dtype {profile_dtype} for column {col}.')
            continue
        # if the column already has the target dtype, no need to cast

        if df.schema.get(col) == target_dtype:
            continue
        # if the datatype in the dataframe is not the same as the profile dtype,
        # cast the column to the target dtype
        try:
            # with strict=False any values that cannot be converted to the
            # target data type will be quietly converted to null, this is
            # safe since correct datatypes are only set in the profile if
            # missing values are validated, otherwise the column will be left as
            # string and therefore a cast will not be needed.
            df = df.with_columns(pl.col(col).cast(target_dtype, strict=False))
        except Exception as e:
            # in case of an uncastable value, log a warning and leave the column
            # unchanged
            log.warning(f'Failed to cast column {col} to {target_dtype}: {e}')

    # normalize NaN → null so downstream diffs treat all missing values
    # uniformly (CSV readers produce NaN for empty numeric cells while
    # Polars/parquet writes with Pandas DataFrame produce null)
    float_cols = [c for c, dt in zip(df.columns, df.dtypes) if dt.is_float()]
    if float_cols:
        df = df.with_columns(pl.col(c).fill_nan(None) for c in float_cols)
    return df
