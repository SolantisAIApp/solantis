"""Build the fill mask: the values an operator found, one row per target row."""

import polars as pl


# TODO: take only a LazyFrame as target once notebooks are lazy
def build_fill_mask(
    target: pl.DataFrame | pl.LazyFrame,
    values_by_key: pl.LazyFrame,
    key_columns: list[str],
    target_columns: list[str],
) -> pl.LazyFrame:
    """Match values found per key value to the target rows they fill.

    A value found for a key value fills every target row with that key
    value. Rows whose key value is null or was not found get no values.

    Args:
        target: The dataset to fill, with a `solantis_idx` row id.
        values_by_key: One row per key value: the key columns and, per
            target column, the value found or null.
        key_columns: The columns that identify a value, e.g. ['isbn'].
        target_columns: The columns to fill, e.g. ['publisher'].

    Returns:
        The fill mask: one row per target row with an empty target cell
        for which a value was found in at least one target column,
        holding `solantis_idx` and, per target column, the found value
        or null. Example:
            solantis_idx | publisher
            1            | Bantam
            4            | Bantam
    """
    # the rows with at least one empty target cell, e.g. two rows of the
    # same book both missing their publisher
    rows_to_fill = (
        target.lazy()
        .filter(
            pl.any_horizontal(
                [pl.col(column).is_null() for column in target_columns]
            )
        )
        .select('solantis_idx', *key_columns)
    )
    # keep only the key and target columns, and one row per key value: the
    # first one in order when a key value appears more than once
    values = values_by_key.select(*key_columns, *target_columns).unique(
        subset=key_columns, keep='first', maintain_order=True
    )
    # give each row the values of its key value; a null or unknown key
    # value gets nulls
    matched = rows_to_fill.join(
        values, on=key_columns, how='left', maintain_order='left'
    )
    # keep the rows where at least one target column got a value
    # (any_horizontal: true when any of the columns is not null)
    found_rows = matched.filter(
        pl.any_horizontal(
            [pl.col(column).is_not_null() for column in target_columns]
        )
    )
    # the mask: per previously empty row, its row id and found values
    return found_rows.select('solantis_idx', *target_columns)
