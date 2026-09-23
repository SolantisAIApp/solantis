import logging

import polars as pl

from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile

log = logging.getLogger('solantis.graph')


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


def align_dtypes_to_profile(
    lazy_frame: pl.LazyFrame,
    profile: DatasetProfile,
    *,
    exclude_columns: set[str] | None = None,
) -> pl.LazyFrame:
    """Cast columns to the dtypes the profile inferred for them.

    Mainly converts date and datetime columns, which CSV reads leave as
    strings. Casts are strict, so a value that does not fit its target
    dtype raises when the frame is materialized, naming the column and
    both dtypes.

    Args:
        lazy_frame: Input frame.
        profile: Column metadata including target dtypes.
        exclude_columns: Column names to skip entirely.

    Returns:
        Frame aligned to the profile.
    """
    if not profile.columns:
        log.warning('Profile columns missing; skipping dtype alignment.')
        return lazy_frame

    exclude = exclude_columns or set()
    schema = lazy_frame.collect_schema()
    # get all columns with metadata dict from the profile (created by profiler)
    for col, meta in profile.columns.items():
        if col in exclude or col not in schema.names():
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
        if schema.get(col) == target_dtype:
            continue
        # if the datatype in the dataframe is not the same as the profile dtype,
        # cast the column to the target dtype
        log.info(f'Aligning column {col} to {target_dtype}.')
        lazy_frame = lazy_frame.with_columns(
            # strict=True so a value that does not fit raises instead of
            # being quietly turned into null, which would destroy a value
            # the user supplied
            pl.col(col).cast(target_dtype, strict=True)
        )

    return lazy_frame
