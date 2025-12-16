import logging
from pathlib import Path

import polars as pl

from horizon_mvp.app.schemas.state import DatasetProfile


def add_metadata_to_imputed(
    target_imputed_path: str,
    target_raw_path: str,
    target_profile: DatasetProfile,
) -> pl.DataFrame:
    """
    Processes the LLM-imputed dataset to extract metadata about which values
    were imputed and from which sources. This metadata feeds into confidence
    scoring to verify imputed values against their claimed sources.

    Args:
        target_imputed_path: Path to imputed dataset (CSV or Parquet)
        target_raw_path: Path to original target dataset before imputation
        target_profile: Dataset profile with column characteristics

    Returns:
        DataFrame with columns:
        - horizon_id: Row identifier
        - column: Column name that was imputed
        - value: Imputed value
        - dtype: Expected data type from profile
        - source_path: Source file/API the LLM claimed to use
        - source_type: Type of source (csv, api, web, or null)

    Raises:
        ValueError: If imputed df file format is unsupported

    Note:
        If 'source' column or profile columns are missing, logs warning but
        continues processing. Confidence scoring can still proceed using
        available signals (type, range, domain, code quality, source
        verification).
    """
    # Check if profile has column metadata
    # If missing, log warning but continue without dtype signal
    if not target_profile.columns:
        logging.warning(
            'target_profile.columns is empty - confidence scoring will '
            'proceed without dtype validation signal'
        )

    # auto-detect format and read imputed dataset
    ext = Path(target_imputed_path).suffix.lower()
    if ext == '.csv':
        df_imputed = pl.read_csv(target_imputed_path)
    elif ext == '.parquet':
        df_imputed = pl.read_parquet(target_imputed_path)
    else:
        raise ValueError(f'Unsupported file format: {ext}')

    # load original target dataset for comparison
    df_raw = pl.read_parquet(target_raw_path)

    # check if source column exists in imputed dataset - if not log a warning
    if 'source' not in df_imputed.columns:
        logging.warning(
            "'source' column missing - confidence scoring will proceed "
            'without source signal'
        )
        # return empty metadata DataFrame with expected schema to caller -
        # confidence scoring will proceed without the source signal
        return pl.DataFrame(
            schema={
                'horizon_id': pl.Int64,
                'column': pl.Utf8,
                'value': pl.Utf8,
                'dtype': pl.Utf8,
                'source_path': pl.Utf8,
                'source_type': pl.Utf8,
            }
        )

    # define schema of new `source` column to add to imputed dataset
    schema = pl.List(
        pl.Struct(
            [
                pl.Field('column', pl.Utf8),
                pl.Field('provenance', pl.Utf8),
            ]
        )
    )
    # add source structure if source exists, otherwise empty list
    # this is a list of structs with column and provenance
    df_imputed = df_imputed.with_columns(
        source=pl.coalesce([pl.col('source'), pl.lit('[]')]).str.json_decode(
            schema
        )  # convert JSON string to Polars List(Struct)
    )

    # create a Polars DataFrame from the profile struct to lookup data types
    # this maps datatypes from profile to columns in imputed dataset
    if target_profile.columns:
        profile_cols = list(target_profile.columns.keys())
        profile_df = pl.DataFrame(
            {
                'column': profile_cols,  # column names from profile
                # associated data types from profiler for each column
                'dtype': [
                    target_profile.columns[c].get('dtype') for c in profile_cols
                ],
            }
        )
    else:
        # empty profile - create empty lookup df
        profile_df = pl.DataFrame(schema={'column': pl.Utf8, 'dtype': pl.Utf8})

    # extract (horizon_id, column, source_path) from imputed df source column
    # into a dataframe with these fields as columns
    # contains only columns that were actually imputed
    imputed_source_data = (
        df_imputed.select('horizon_id', 'source')
        .explode('source')
        .drop_nulls('source')
        .select(
            'horizon_id',
            pl.col('source').struct.field('column').alias('column'),
            pl.col('source').struct.field('provenance').alias('source_path'),
        )
    )

    # get unique list of columns imputed
    imputed_cols = (
        imputed_source_data.select('column').unique().to_series().to_list()
    )

    # handle edge case where no source annotations exist
    if not imputed_cols:
        logging.warning(
            'No source annotations found in imputed dataset - returning '
            'empty metadata DataFrame'
        )
        return pl.DataFrame(
            schema={
                'horizon_id': pl.Int64,
                'column': pl.Utf8,
                'value': pl.Utf8,
                'dtype': pl.Utf8,
                'source_path': pl.Utf8,
                'source_type': pl.Utf8,
            }
        )

    # create a flat table where each row represents one column and imputed value
    # combination indexed by horizon_id -> horizon_id| column| imputed_value
    values_long = (
        df_imputed.filter(pl.col('source').list.len() > 0)
        .select(['horizon_id'] + imputed_cols)  # prune to needed cols
        .unpivot(
            index='horizon_id',
            on=imputed_cols,  # flatten the table
            variable_name='column',  # column name
            value_name='value',  # imputed value for the column
        )
    )

    # add dtype from profile_df and assemble full metadata df
    source_alignment_signals = (
        imputed_source_data.join(
            values_long, on=['horizon_id', 'column'], how='left'
        )
        .join(profile_df, on='column', how='left')
        .select('horizon_id', 'column', 'value', 'dtype', 'source_path')
    )

    # add source type column - infer from source_path using regex
    # NOTE: in the MVP the agent will annotate this, for core version use regex
    src = pl.col('source_path').cast(pl.Utf8, strict=False)
    source_alignment_signals = source_alignment_signals.with_columns(
        source_type=pl.when(src.str.ends_with('.csv'))
        .then(pl.lit('csv'))
        .when(src.str.contains('/api/') | src.str.contains('api.'))
        .then(pl.lit('api'))
        .when(src.str.starts_with('http'))
        .then(pl.lit('web'))
        .otherwise(None)
    )

    # get columns that exist in both raw and imputed datasets
    common_cols = [
        c
        for c in df_raw.columns
        if c in df_imputed.columns and c != 'horizon_id'
    ]

    # find cells that changed from raw to imputed
    # this identifies ALL imputed cells, even if LLM didn't annotate them in
    # the source column
    actual_imputed_cells = set()
    # loop through each column that exists in both raw and imputed datasets
    for col in common_cols:
        # detect changes: values differ OR null status differs
        # catches: null->value, value->null, value->different_value
        changed_mask = (df_raw[col] != df_imputed[col]) | (
            df_raw[col].is_null() != df_imputed[col].is_null()
        )
        # get list of horizon_ids where the values changed per column
        changed_rows = (
            df_imputed.filter(changed_mask)
            .select('horizon_id')
            .to_series()
            .to_list()
        )
        # add each horizon_id and column combination to the set of
        # actual imputed cells
        for horizon_id in changed_rows:
            actual_imputed_cells.add((horizon_id, col))

    # get all rows in source_alignment_signals - this contains only rows
    # with a source annotation, get unique rows since at least one annotation
    # is enough to be considered as annotated
    annotated_cells = set(
        source_alignment_signals.select('horizon_id', 'column')
        .unique()  # if several sources were annotated for one imputed cell
        .iter_rows()
    )
    # compare ground truth to LLM annotation in source column
    missing_annotations = actual_imputed_cells - annotated_cells

    # emit a warning but continue execution since source alignment is only a
    # soft signal without which confidence scoring is stillg possible
    if missing_annotations:
        logging.warning(
            f'Found {len(missing_annotations)} imputed cells without source '
            f'annotations. LLM may have missed annotating some imputations.'
        )

    return source_alignment_signals
