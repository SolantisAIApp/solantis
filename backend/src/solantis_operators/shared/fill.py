"""Write an operator's found values into the empty cells of a dataset."""

import polars as pl

# the dtype of the source column: one entry per filled cell, naming the
# column and where its value came from
SOURCE_DTYPE = pl.List(
    pl.Struct({'column': pl.String, 'provenance': pl.String})
)


def _cast_to_column(
    value: pl.Expr,
    value_dtype: pl.DataType,
    column_dtype: pl.DataType,
) -> pl.Expr:
    """Turn a found value into a value for its column, or null.

    Args:
        value: A Polars expression for the found value, e.g.
            pl.col('founded__fill').
        value_dtype: The dtype of the found values, often String.
        column_dtype: The dtype of the column to fill.

    Returns:
        An expression holding the value in the column's dtype, or null
        when there is no usable value: blank text, or a value that does
        not cast, e.g. '1998' → 1998 and 'n/a' → null for an Int64
        column. A column of dtype Null keeps the value's own dtype.
    """
    # blank text is no value, e.g. '' or '  '
    if value_dtype == pl.String:
        value = (
            pl.when(value.str.strip_chars() == '').then(None).otherwise(value)
        )
    if column_dtype == pl.Null or column_dtype == value_dtype:
        return value
    # strict=False turns a value that does not cast into null instead of
    # raising an error
    return value.cast(column_dtype, strict=False)


# TODO: carry per-cell source detail, e.g. the page URL; that needs a new
# field in the source struct
# TODO: take only a LazyFrame as target once notebooks are lazy
def fill(
    target: pl.DataFrame | pl.LazyFrame,
    fill_mask: pl.LazyFrame,
    target_columns: list[str],
    source_handle: str,
) -> pl.LazyFrame:
    """Fill the empty cells of the target columns with the found values.

    Only null cells are filled; existing values never change. Each
    filled cell gets an entry in the `source` column naming its column
    and, as its provenance, the source handle; `source` is created when
    the target has none.

    Args:
        target: The dataset to fill, with a `solantis_idx` row id.
        fill_mask: One row per target row with values to fill:
            `solantis_idx` and, per target column, the found value or
            null, e.g. {'solantis_idx': 1, 'publisher': 'Bantam'}.
        target_columns: The columns to fill, e.g. ['publisher'].
        source_handle: Where the values came from, written as the
            provenance of each filled cell's source entry, e.g.
            'web_lookup'.

    Returns:
        The target with the same rows, order and columns (plus `source`
        when it was missing), its empty cells filled. Example:
            solantis_idx | publisher | source
            0            | Ace       | null
            1            | Bantam    | [{'column': 'publisher',
                                         'provenance': 'web_lookup'}]
            2            | null      | null
    """
    target_lf = target.lazy()
    target_schema = target_lf.collect_schema()
    # rename each found value column, e.g. publisher → publisher__fill, so
    # it sits next to the target's own publisher column after the join
    mask_lf = fill_mask.select(
        'solantis_idx',
        *[pl.col(column).alias(f'{column}__fill') for column in target_columns],
    )
    mask_schema = mask_lf.collect_schema()

    # line up each target row with its found values. validate='m:1' raises
    # when the mask holds a row twice, instead of duplicating that row;
    # maintain_order='left' keeps the target's row order
    joined = target_lf.join(
        mask_lf,
        on='solantis_idx',
        how='left',
        validate='m:1',
        maintain_order='left',
    )

    filled_values = []
    source_entries = []
    for column in target_columns:
        # the found value in the column's dtype, or null when unusable
        found = _cast_to_column(
            pl.col(f'{column}__fill'),
            mask_schema[f'{column}__fill'],
            target_schema[column],
        )
        # a cell gets a value only when it is empty and a value was found
        is_filled = pl.col(column).is_null() & found.is_not_null()
        # coalesce takes the first non-null per row: the existing value if
        # there is one, else the found value, e.g. (Ace, Bantam) → Ace
        filled_values.append(pl.coalesce(pl.col(column), found).alias(column))
        # the cell's source entry when it was filled, null otherwise
        source_entries.append(
            pl.when(is_filled).then(
                pl.struct(
                    pl.lit(column).alias('column'),
                    pl.lit(source_handle).alias('provenance'),
                )
            )
        )

    # this step's entries per row as one list, nulls dropped, e.g.
    # [entry, null] → [entry]; added after the entries already there
    new_entries = pl.concat_list(source_entries).list.drop_nulls()
    if 'source' in target_schema:
        all_entries = pl.concat_list(
            pl.col('source').fill_null(pl.lit([], dtype=SOURCE_DTYPE)),
            new_entries,
        )
    else:
        all_entries = new_entries
    # a row without any entry keeps a null source
    source = (
        pl.when(all_entries.list.len() > 0)
        .then(all_entries)
        .cast(SOURCE_DTYPE)
        .alias('source')
    )

    output_columns = target_schema.names()
    if 'source' not in target_schema:
        output_columns.append('source')
    # apply the expressions defined above: filled_values decide what each
    # target column holds after filling, source its entries; each replaces
    # the column it is named after
    filled = joined.with_columns(*filled_values, source)
    # drop the helper __fill columns the join added
    return filled.select(output_columns)
