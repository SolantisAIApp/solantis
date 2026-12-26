"""Emptying the filled values whose confidence is below a minimum."""

from typing import Literal

import fsspec  # type: ignore[import-untyped]
import polars as pl

# how many cells of a CSV are in memory at a time, about 50,000 rows of a
# table with 20 columns
CSV_CELLS_PER_PIECE = 1_000_000
# S3 gets the CSV in uploads of this size; 5 MB is the least it accepts
CSV_UPLOAD_BYTES = 8 * 1024 * 1024


def clear_fills_below_confidence(
    scored_lf: pl.LazyFrame, min_confidence: float
) -> pl.LazyFrame:
    """Empty every filled cell whose confidence is below the minimum.

    The cell goes back to missing and loses its confidence and source
    entries, so nothing downstream shows the value or claims where it
    came from. Values that were there before the run have no confidence
    entry and stay.

    Args:
        scored_lf: Filled dataset carrying `confidence_evidence`, and
            `source` when the steps annotated their fills.
        min_confidence: The lowest confidence a filled value needs to
            stay, from 0 to 1.

    Returns:
        The dataset with those cells emptied.
    """
    entry_score = pl.element().struct.field('score')
    entry_column = pl.element().struct.field('column')
    # per row, the columns whose filled value is below the minimum
    columns_to_clear = pl.col('confidence_evidence').list.eval(
        entry_column.filter(entry_score < min_confidence)
    )
    # only columns holding at least one such value need touching
    cleared_columns = (
        scored_lf.select(columns_to_clear.alias('column'))
        .explode('column', empty_as_null=False)
        .drop_nulls()
        .unique()
        .collect(engine='streaming')['column']
        .to_list()
    )
    has_source = 'source' in scored_lf.collect_schema()

    filtered_lf = scored_lf.with_columns(
        columns_to_clear.alias('__cleared_columns')
    )
    for column in cleared_columns:
        is_cleared = pl.col('__cleared_columns').list.contains(pl.lit(column))
        filtered_lf = filtered_lf.with_columns(
            pl.when(is_cleared)
            .then(None)
            .otherwise(pl.col(column))
            .alias(column)
        )
        if has_source:
            # the emptied cell must not keep a claim that it was filled
            filtered_lf = filtered_lf.with_columns(
                pl.when(is_cleared)
                .then(
                    pl.col('source').list.eval(
                        pl.element().filter(entry_column != pl.lit(column))
                    )
                )
                .otherwise(pl.col('source'))
                .alias('source')
            )

    # drop the evidence of the emptied values. an empty list is how a
    # row holding no filled value at all is written
    filtered_lf = filtered_lf.with_columns(
        pl.col('confidence_evidence').list.eval(
            pl.element().filter(entry_score >= min_confidence)
        )
    )
    if has_source:
        filtered_lf = filtered_lf.with_columns(
            pl.when(pl.col('source').list.len() == 0)
            .then(None)
            .otherwise(pl.col('source'))
            .alias('source')
        )
    return filtered_lf.drop('__cleared_columns')


def write_csv_in_pieces(dataset_lf: pl.LazyFrame, csv_uri: str) -> None:
    """Write a dataset as one CSV file, a piece of its rows at a time.

    Each piece is sent before the next one is read. Polars' own CSV
    writer ran out of memory at 512 MB with a file of 238 MB.

    Args:
        dataset_lf: The dataset to write.
        csv_uri: Where the CSV file is written.
    """
    column_count = len(dataset_lf.collect_schema())
    rows_per_piece = max(1, CSV_CELLS_PER_PIECE // column_count)
    row_count = dataset_lf.select(pl.len()).collect(engine='streaming').item()
    with fsspec.open(
        csv_uri, 'wb', default_block_size=CSV_UPLOAD_BYTES, max_concurrency=1
    ) as csv_file:
        # a dataset without rows still gets its header
        for first_row in range(0, max(row_count, 1), rows_per_piece):
            piece_df = dataset_lf.slice(first_row, rows_per_piece).collect(
                engine='streaming'
            )
            piece_df.write_csv(csv_file, include_header=first_row == 0)


def write_filtered_dataset(
    scored_uri: str,
    result_uri: str,
    filtered_uri: str,
    min_confidence: float,
    file_format: Literal['parquet', 'csv'],
) -> int:
    """Write the user's dataset without the fills below the minimum.

    Streams the rows from the scored dataset to the new file, so the
    whole dataset is never in memory.

    Args:
        scored_uri: The filled dataset with the confidence of each fill,
            a Parquet file.
        result_uri: The final dataset, a Parquet file. Only its column
            names and data types are read, which are the user's own.
        filtered_uri: Where the new file is written.
        min_confidence: The lowest confidence a filled value needs to
            stay, from 0 to 1.
        file_format: The format of the new file.

    Returns:
        How many filled values the new file holds.
    """
    filtered_lf = clear_fills_below_confidence(
        pl.scan_parquet(scored_uri), min_confidence
    )
    filled_count = (
        filtered_lf.select(pl.col('confidence_evidence').list.len().sum())
        .collect(engine='streaming')
        .item()
    )

    user_schema = pl.scan_parquet(result_uri).collect_schema()
    # a failed cast raises, since the user needs their own data types back
    user_lf = filtered_lf.select(
        pl.col(column).cast(dtype, strict=True)
        for column, dtype in user_schema.items()
    )
    if file_format == 'parquet':
        user_lf.sink_parquet(filtered_uri)
    else:
        write_csv_in_pieces(user_lf, filtered_uri)
    return filled_count
