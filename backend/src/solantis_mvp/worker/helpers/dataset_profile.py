from typing import Any, cast

import polars as pl
from celery.exceptions import SoftTimeLimitExceeded

from solantis_mvp.worker.constants import (
    CATEGORY_TYPES,
    NUMERIC_TYPES,
    STRING_TYPES,
)
from solantis_mvp.worker.helpers.sanitize import cast_polars_scalar_to_float
from solantis_mvp.worker.schemas.dataset_profile import (
    ColumnProfile,
    DatasetProfile,
)


def _looks_like_zip_code(
    cleaned: pl.Series,
    col_name: str,
    threshold: float = 0.8,
) -> bool:
    """Detect if column contains postal/ZIP codes.

    Uses column name hints and validates against real postal code formats
    for multiple countries (US, UK, Canada, Germany, France) via stdnum.

    Args:
        cleaned: Series with missing values already filtered out.
                 Accepts any Polars dtype.
        col_name: Column name to check for hints
        threshold: Minimum share of values that must be valid postal codes

    Returns:
        True if column looks like postal codes, otherwise False
    """
    # Handle empty column (all nulls)
    if cleaned.len() == 0:
        return False

    # Check column name for postal code keywords
    postal_keywords = ['zip', 'postal', 'postcode', 'plz', 'cp', 'cep']
    if any(k in col_name.lower() for k in postal_keywords):
        return True  # Trust the column name

    # Validate actual values using stdnum library
    # Lazy import: only load stdnum if name check doesn't match
    # (performance optimization - avoids loading 5 country modules
    # if not needed)
    try:
        from stdnum import ca, de, fr, gb, us

        # Convert to strings for validation
        values = cleaned.cast(pl.Utf8, strict=False).to_list()

        # Sample if dataset is large (for performance)
        if len(values) > 1000:
            import random  # Lazy import - only needed for large datasets

            sample_size = min(1000, len(values))
            values = random.sample(values, sample_size)

        valid_count = 0
        for val in values:
            val_str = str(val).strip()

            # Try validating as different postal code formats
            validators = [
                lambda v: us.postnet.validate(v.zfill(5)),  # type: ignore[attr-defined]
                lambda v: gb.postcode.validate(v),  # type: ignore[attr-defined]
                lambda v: ca.postalcode.validate(v),  # type: ignore[attr-defined]
                lambda v: de.plz.validate(v),  # type: ignore[attr-defined]
                lambda v: fr.postalcode.validate(v),  # type: ignore[attr-defined]
            ]

            for validator in validators:
                try:
                    validator(val_str)
                    valid_count += 1
                    break  # Valid in at least one format
                # the graph task's time limit ends the run
                except SoftTimeLimitExceeded:
                    raise
                except Exception:
                    continue

        # Calculate percentage of values that are valid postal codes
        # Column is classified as postal code if >= threshold
        # (default 80%) are valid
        validation_rate = valid_count / len(values)
        return validation_rate >= threshold

    except ImportError:
        # Fallback: if stdnum not installed, return False
        # (conservative - don't force string type without confirmation)
        return False


def _calculate_robust_bounds(
    numeric_series: pl.Series,
) -> tuple[float | None, float | None]:
    """Calculate robust bounds using IQR-based outlier detection.

    Uses Tukey's fences (Q1 - 1.5*IQR, Q3 + 1.5*IQR), clipped to
    observed min/max. Enforces non-negative lower bound if all values >= 0.

    Args:
        numeric_series: Float64 series with numeric values

    Returns:
        (lower_bound, upper_bound) or (None, None) if series is empty
    """
    if numeric_series.len() == 0:
        return None, None

    q1_val = numeric_series.quantile(0.25, interpolation='nearest')
    q3_val = numeric_series.quantile(0.75, interpolation='nearest')
    assert q1_val is not None  # series not empty
    assert q3_val is not None  # series not empty
    q1 = float(q1_val)
    q3 = float(q3_val)

    # get the middle half of the data
    iqr = q3 - q1
    lower_bound = q1 - 1.5 * iqr
    upper_bound = q3 + 1.5 * iqr

    # clip to observed domain so bounds are never outside actual data
    obs_min_val = numeric_series.min()
    obs_max_val = numeric_series.max()
    assert obs_min_val is not None  # series not empty
    assert obs_max_val is not None  # series not empty
    obs_min = float(cast(float, obs_min_val))  # casted to float by caller
    obs_max = float(cast(float, obs_max_val))  # casted to float by caller
    lower_bound = max(lower_bound, obs_min)
    upper_bound = min(upper_bound, obs_max)

    # if all values are non-negative, enforce non-negative lower bound
    if obs_min >= 0.0:
        lower_bound = max(lower_bound, 0.0)

    # guard for constant column
    if iqr == 0.0:
        lower_bound, upper_bound = q1, q3

    return lower_bound, upper_bound


def _calculate_categorical_domain(
    cleaned_series: pl.Series,
    max_domain: int = 50,
    max_unique_ratio: float = 0.2,
    coverage: float = 0.95,
) -> list[Any]:
    """Calculate domain for categorical column.

    Determines the set of category values to include in the domain for
    categorical columns based on uniqueness and coverage thresholds.
    For small domains, returns all unique values. For large domains,
    returns top categories within coverage threshold.

    Args:
        cleaned_series: Series with missing values already filtered out
        max_domain: Maximum number of categories to include in the domain
        max_unique_ratio: If unique/total ratio <= this, keep all unique values
        in domain; otherwise use coverage-based filtering
        coverage: Target fraction of rows to cover when selecting top categories
        for the domain (only used when domain is large)

    Returns:
        List of category values for the domain (empty if series is empty)
    """
    num_strings = int(cleaned_series.len())
    if num_strings == 0:
        return []

    num_strings_unique = int(cleaned_series.n_unique())

    # small domain or low uniqueness -> keep full unique set
    if (
        num_strings_unique <= max_domain
        or (num_strings_unique / num_strings) <= max_unique_ratio
    ):
        domain = cleaned_series.unique().to_list()
        return domain

    # large domain -> keep top categories until coverage threshold met
    value_counts = cleaned_series.value_counts(sort=True)
    values_col = value_counts.columns[0]
    # series with counts for each unique value in the column
    counts_col = value_counts.columns[1]

    # add cumulative coverage column showing what fraction of total rows
    # are covered by top N categories (running sum of each category's share)
    coverage_df = value_counts.with_columns(
        ((pl.col(counts_col) / pl.lit(float(num_strings))).cum_sum()).alias(
            'cumulative_share'
        )
    )

    # keep categories until coverage threshold, limit to max_domain
    domain_df = coverage_df.filter(pl.col('cumulative_share') <= coverage).head(
        max_domain
    )

    # keep at least one category even if coverage is very low
    domain_df = domain_df if domain_df.height > 0 else coverage_df.head(1)

    domain = domain_df.get_column(values_col).to_list()
    return domain


def create_dataset_profile(
    lazy_frame: pl.LazyFrame,
    max_domain: int = 50,
    max_unique_ratio: float = 0.2,
    coverage: float = 0.95,
) -> DatasetProfile:
    """Profile raw dataset characteristics before recovery.

    Filters missing values from raw data, then infers column
    characteristics (dtypes, bounds, domains, max_lengths).

    Args:
        lazy_frame: Raw dataset (pre-recovery, unsampled, full dataset),
        with blanks already normalized to typed null at ingest
        max_domain: Sets how many unique categories are allowed to classify
        as categorical.
        max_unique_ratio: Sets the ratio between unique values and total values
        allowed to classify as categorical.
        coverage: Sets the percentage of values covered by the categories
        allowed to categorize a column as categorical.

    Returns:
        DatasetProfile with column characteristics
    """
    profile_dict = {}

    for col in lazy_frame.collect_schema().names():
        kind = None

        # dtype, kind, bounds, domain and lengths are all derived from a
        # single column, so collect one at a time rather than the whole frame
        series = lazy_frame.select(pl.col(col)).collect().to_series()

        # is_null covers everything missing — blanks became typed nulls at
        # ingest. Dtype inference below needs a null-free series to test
        # whether every real value parses.
        missing_mask = series.is_null()
        cleaned = series.filter(~missing_mask)

        # check if column contains postal codes BEFORE dtype inference
        # validates against postal code formats for US, UK, Canada, Germany,
        # France. This catches ZIP codes even if they're stored as Int64.
        looks_like_zip = _looks_like_zip_code(cleaned, col)

        # infer a simple 'real' dtype after removal of missing rows
        if cleaned.len() == 0:
            # keep original dtype if no rows left
            inferred_dtype = series.dtype
        else:
            if looks_like_zip:
                # postal codes are treated as string type for dtype inference
                inferred_dtype = pl.Utf8  # type: ignore[assignment]
            elif cleaned.dtype != pl.Utf8:
                # Polars already inferred a concrete dtype
                inferred_dtype = cleaned.dtype
            else:
                # try casting to integer (lossless)
                int_candidate = cleaned.cast(pl.Int64, strict=False)
                trimmed_str = cleaned.cast(
                    pl.Utf8, strict=False
                ).str.strip_chars()
                has_leading_zero = (
                    (trimmed_str.str.starts_with('0'))
                    & (trimmed_str.str.len_chars() > 1)
                ).any()

                # Keep as string if has leading zeros (e.g., "01234", IDs,
                # phone numbers). ZIP codes already handled above.
                if has_leading_zero:
                    inferred_dtype = pl.Utf8  # type: ignore[assignment]
                elif int_candidate.null_count() == 0:
                    inferred_dtype = pl.Int64  # type: ignore[assignment]
                else:
                    # try float (lossless)
                    float_candidate = cleaned.cast(pl.Float64, strict=False)
                    if float_candidate.null_count() == 0:
                        inferred_dtype = pl.Float64  # type: ignore[assignment]
                    else:
                        # try date parse (lossless)
                        date_candidate = cleaned.str.strptime(
                            pl.Date, strict=False, format='%Y-%m-%d'
                        )
                        if date_candidate.null_count() == 0:
                            inferred_dtype = pl.Date  # type: ignore[assignment]
                        else:
                            # try datetime parse (lossless) & keep string type
                            # if this fails
                            datetime_candidate = cleaned.str.strptime(
                                pl.Datetime,
                                format='%Y-%m-%d %H:%M:%S',
                                strict=False,
                            )
                            inferred_dtype = (
                                pl.Datetime  # type: ignore[assignment]
                                if datetime_candidate.null_count() == 0
                                else pl.Utf8  # type: ignore[assignment]
                            )

        # get base data type if parametized one
        # (like Decimal(0,2) becomes Decimal)
        base_type = (
            inferred_dtype.base_type()
            if hasattr(inferred_dtype, 'base_type')
            else inferred_dtype
        )

        # classify as numeric if inferred types in numeric types
        if base_type in NUMERIC_TYPES:
            kind = 'numeric'
        # categorical if in categorical types
        elif base_type in CATEGORY_TYPES:
            kind = 'categorical'
        # classify as string if base type is string or inferred type is Utf8
        elif base_type in STRING_TYPES or inferred_dtype == pl.Utf8:
            row_count = int(cleaned.len())
            if row_count == 0:
                kind = 'string'  # to avoid division through zero
            else:
                if looks_like_zip:
                    # postal codes are categorical (finite set, used for
                    # grouping) - better for recovery than string type
                    kind = 'categorical'
                else:
                    num_unique_str = int(cleaned.n_unique())
                    ratio = num_unique_str / row_count
                    # if 20% or less of strings in col unique,
                    # likely categorical
                    kind = (
                        'categorical'
                        if (ratio <= max_unique_ratio)
                        else 'string'
                    )
        # date/datetime columns
        elif base_type in (pl.Date, pl.Datetime):
            kind = 'date'
        # otherwise truly unknown, set to 'other'
        else:
            kind = 'other'

        # always add these fields to the profile for all columns
        # dict will be converted to ColumnProfile after building dynamically
        entry: dict[str, Any] = {'dtype': str(inferred_dtype), 'kind': kind}

        # additional fields to add for numeric columns
        if kind == 'numeric':
            # convert to numeric float for low and high bound profiling
            numeric_cleaned = (
                cleaned.cast(inferred_dtype, strict=False)
                # if cleaned type is not correct, use the inferred type
                if cleaned.dtype != inferred_dtype
                # if cleaned type is already correct, use it
                else cleaned
            ).cast(pl.Float64, strict=False)
            # compute upper and lower robust bound using IQR method
            entry['lower_bound'], entry['upper_bound'] = (
                _calculate_robust_bounds(numeric_cleaned)
            )

        # additionally for categorical add domain
        if kind == 'categorical':
            entry['domain'] = _calculate_categorical_domain(
                cleaned, max_domain, max_unique_ratio, coverage
            )

        # additionally for string type columns
        if kind == 'string':
            # convert to string dtype - series still has original dtype from
            # dataframe (e.g., numeric column with leading zeros like "01234")
            cleaned = cleaned.cast(pl.Utf8, strict=False)
            if cleaned.len() == 0:
                entry['max_length'] = 0
                entry['avg_length'] = 0
            else:
                str_lengths = cleaned.str.len_chars()
                # get the max string length in raw data
                max_len = str_lengths.max()
                entry['max_length'] = int(cast(int, max_len))  # UInt32
                avg_len = str_lengths.mean()
                entry['avg_length'] = int(
                    cast_polars_scalar_to_float(avg_len, default=0.0)
                )
        # validate entry with Pydantic then convert to dict, excluding None
        profile_dict[col] = ColumnProfile(**entry).model_dump(exclude_none=True)

    # validates the profile against the Pydantic schema
    return DatasetProfile(columns=profile_dict)
