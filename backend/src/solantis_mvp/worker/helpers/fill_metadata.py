import logging
import math
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Optional, TypedDict

import polars as pl
from celery.exceptions import SoftTimeLimitExceeded

from solantis_mvp.worker.constants import (
    NUMERIC_TYPES,
    PUBLIC_WEB_HANDLE,
    TARGET_INTERNAL_HANDLE,
    UncommittedReason,
)
from solantis_mvp.worker.helpers.missing_value_report import (
    mask_ids_by_column,
)
from solantis_mvp.worker.schemas.null_reports import MissingValueReport
from solantis_mvp.worker.schemas.plan import EnrichedPlan
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.schemas.state import DatasetProfile

log = logging.getLogger('solantis.graph')


class CellSignals(TypedDict):
    """The confidence signals collected for one filled cell.

    soft holds every score a check produced, and a check that could
    not run adds none. zero_confidence_reasons names the checks that
    scored the value at zero, which is what makes the cell's final
    confidence zero.
    """

    soft: list[float]
    zero_confidence_reasons: list[UncommittedReason]


def build_fill_metadata_dfs(
    target_recovered_path: str,
    target_baseline_uri: str,
    target_profile: DatasetProfile,
    report: MissingValueReport,
) -> pl.DataFrame:
    """
    Analyzes the recovered dataset to extract comprehensive fill metadata.

    Compares baseline and recovered target datasets to find all changed
    cells, then extracts fill data with optional source annotations for
    confidence scoring.

    Args:
        target_recovered_path: Path to recovered dataset (CSV or Parquet)
        target_baseline_uri: Pre-recovery target parquet (same rows/order
            as subgraph input; includes ``solantis_idx``). Written by the
            sampler.
        target_profile: Dataset profile with column characteristics
        report: Missing value report defining which cells were allowed to
            be filled. Changed cells outside it are restored to their
            baseline value and left out of the returned metadata.

    Returns:
        DataFrame with ALL filled cells and columns:
        - solantis_idx: Row identifier
        - column: Column name that was filled
        - value: Filled value (cast to string for consistency)
        - recovered_dtype: Dtype from recovered dataset schema
        - dtype: Expected data type from profile
        - source_path: Source file/API the LLM claimed to use
        - source_type: Type of source - csv, api, web

    Raises:
        ValueError: If recovered df file format is unsupported

    Note:
        If 'source' column or profile columns are missing, logs warning but
        continues processing. Source columns will be NULL for all cells.
        Confidence scoring can still proceed using available signals
        (type, range, domain, code quality).
    """
    # Check if profile has column metadata
    # If missing, log warning but continue without dtype signal
    if not target_profile.columns:
        log.warning(
            'target_profile.columns is empty - confidence scoring will '
            'proceed without dtype validation signal'
        )

    # auto-detect format and read recovered dataset
    ext = Path(target_recovered_path).suffix.lower()
    if ext == '.csv':
        df_recovered = pl.read_csv(target_recovered_path)
    elif ext == '.parquet':
        df_recovered = pl.read_parquet(target_recovered_path)
    else:
        raise ValueError(f'Unsupported file format: {ext}')

    recovered_dtypes = {
        col: str(dtype)
        for col, dtype in zip(df_recovered.columns, df_recovered.dtypes)
    }

    df_baseline = pl.read_parquet(target_baseline_uri)
    if 'solantis_idx' not in df_baseline.columns:
        raise ValueError(
            "Target baseline parquet must include 'solantis_idx' column."
        )

    if df_baseline.height != df_recovered.height:
        raise ValueError(
            f'Target baseline ({df_baseline.height} rows) and recovered '
            f'dataset ({df_recovered.height} rows) must have the same row '
            f'count.'
        )

    # create a Polars DataFrame from the profile struct to lookup data types
    # this maps datatypes from profile to columns in recovered dataset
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

    recovered_schema_df = pl.DataFrame(
        {
            'column': df_recovered.columns,
            'recovered_dtype': [
                recovered_dtypes[col] for col in df_recovered.columns
            ],
        }
    )

    # get columns that exist in both baseline and recovered datasets
    common_cols = [
        col
        for col in df_baseline.columns
        if col in df_recovered.columns and col != 'solantis_idx'
    ]

    # find ALL cells that changed from baseline to recovered
    # this identifies all filled cells, even if LLM didn't annotate them
    actual_recovered_cells = set()
    mask_ids = mask_ids_by_column(report)
    # changed cells that were not missing, keyed by column
    not_in_mask: dict[str, list[int]] = {}
    for col in common_cols:
        baseline_col_dtype = df_baseline[col].dtype
        recovered_dtype = df_recovered[col].dtype

        if baseline_col_dtype != recovered_dtype:
            # if both columns are numeric but different dtypes, cast to float64
            # and compare as floats, this ensures that if the LLM changed the
            # column dtype but the values are the same, they are not considered
            # filled/changed
            if (
                baseline_col_dtype in NUMERIC_TYPES
                and recovered_dtype in NUMERIC_TYPES
            ):
                baseline_as_float = df_baseline[col].cast(pl.Float64)
                recovered_as_float = df_recovered[col].cast(pl.Float64)
                changed_mask = (baseline_as_float != recovered_as_float) | (
                    baseline_as_float.is_null() != recovered_as_float.is_null()
                )
            else:
                baseline_col_as_str = df_baseline[col].cast(pl.Utf8)
                recovered_col_as_str = df_recovered[col].cast(pl.Utf8)
                changed_mask = (baseline_col_as_str != recovered_col_as_str) | (
                    baseline_col_as_str.is_null()
                    != recovered_col_as_str.is_null()
                )
        else:
            changed_mask = (df_baseline[col] != df_recovered[col]) | (
                df_baseline[col].is_null() != df_recovered[col].is_null()
            )

        changed_rows = (
            df_recovered.filter(changed_mask)
            .select('solantis_idx')
            .to_series()
            .to_list()
        )
        # a changed cell that was never missing should have been reset at
        # step merge; collect any that got past it
        # TODO: remove this restore, the step merge already keeps the
        # base value in every cell that was not missing
        fillable_ids = set(mask_ids.get(col, []))
        for solantis_idx in changed_rows:
            if solantis_idx in fillable_ids:
                actual_recovered_cells.add((solantis_idx, col))
            else:
                not_in_mask.setdefault(col, []).append(solantis_idx)

    if not_in_mask:
        log.warning(
            '🛡️ [metadata] %d cells that were never missing reached the '
            'final dataset and were restored: %s',
            sum(len(ids) for ids in not_in_mask.values()),
            {col: len(ids) for col, ids in not_in_mask.items()},
        )
        base_values = df_baseline.select(['solantis_idx', *not_in_mask]).rename(
            {col: f'__base_{col}' for col in not_in_mask}
        )
        df_recovered = (
            df_recovered.join(base_values, on='solantis_idx', how='left')
            .with_columns(
                [
                    pl.when(pl.col('solantis_idx').is_in(ids))
                    .then(pl.col(f'__base_{col}'))
                    .otherwise(pl.col(col))
                    .alias(col)
                    for col, ids in not_in_mask.items()
                ]
            )
            .drop([f'__base_{col}' for col in not_in_mask])
        )
        # downstream scoring reads this path again
        df_recovered.write_parquet(target_recovered_path)

    # if no cells were filled, return early with empty DataFrame
    if not actual_recovered_cells:
        return pl.DataFrame(
            schema={
                'solantis_idx': pl.Int64,
                'column': pl.Utf8,
                'value': pl.Utf8,
                'recovered_dtype': pl.Utf8,
                'dtype': pl.Utf8,
                'source_path': pl.Utf8,
                'source_type': pl.Utf8,
            }
        )

    # build DataFrame of ALL filled cells with values and dtypes
    recovered_cols_all = list(set(col for _, col in actual_recovered_cells))
    values_all_recovered = df_recovered.select(
        ['solantis_idx'] + recovered_cols_all
    ).unpivot(
        index='solantis_idx',
        on=recovered_cols_all,
        variable_name='column',
        value_name='value',
    )

    all_recovered_cells_df = (
        pl.DataFrame(
            [
                {'solantis_idx': hid, 'column': col}
                for hid, col in actual_recovered_cells
            ]
        )
        .join(values_all_recovered, on=['solantis_idx', 'column'], how='left')
        .join(recovered_schema_df, on='column', how='left')
        .join(profile_df, on='column', how='left')
        .select('solantis_idx', 'column', 'value', 'recovered_dtype', 'dtype')
        .with_columns(pl.col('value').cast(pl.Utf8))
    )

    # check if source column exists in recovered dataset - if not log a warning
    if 'source' not in df_recovered.columns:
        log.warning(
            "🚨 'source' column MISSING - confidence scoring will proceed "
            'without source signal'
        )
        # return all_recovered_cells_df with NULL source columns
        return all_recovered_cells_df.with_columns(
            source_path=pl.lit(None, dtype=pl.Utf8),
            source_type=pl.lit(None, dtype=pl.Utf8),
        )
    else:
        # count non-null source annotations
        source_count = df_recovered.filter(
            pl.col('source').is_not_null()
        ).height
        log.warning(
            f'✓ Found "source" column with {source_count} non-null annotations'
        )

    # if the source column exists, define schema of new `source` column
    # to add to recovered dataset
    schema = pl.List(
        pl.Struct(
            [
                pl.Field('column', pl.Utf8),
                pl.Field('provenance', pl.Utf8),
            ]
        )
    )
    # ensure source column has the expected List(Struct) dtype
    # with null rows defaulting to an empty list
    df_recovered = df_recovered.with_columns(
        source=pl.coalesce([pl.col('source'), pl.lit([], dtype=schema)])
    )

    # extract (solantis_idx, column, source_path) from the recovered df's
    # source column into a dataframe with these fields as columns
    # contains only columns that were actually filled
    try:
        recovered_source_data = (
            df_recovered.select('solantis_idx', 'source')
            .explode('source')
            .drop_nulls('source')
            .select(
                'solantis_idx',
                pl.col('source').struct.field('column').alias('column'),
                pl.col('source')
                .struct.field('provenance')
                .alias('source_path'),
            )
        )
    # the graph task's time limit ends the run
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        log.error(f'❌ JSON parsing failed: {e}')
        # Return empty dataframe to continue
        recovered_source_data = pl.DataFrame(
            schema={
                'solantis_idx': pl.Int64,
                'column': pl.Utf8,
                'source_path': pl.Utf8,
            }
        )

    # get unique list of columns filled
    recovered_cols = (
        recovered_source_data.select('column').unique().to_series().to_list()
    )

    # handle edge case where no source annotations exist
    if not recovered_cols:
        log.warning(
            'No source annotations found in recovered dataset - returning '
            'all filled cells with NULL source columns'
        )
        # return all_recovered_cells_df with NULL source columns
        return all_recovered_cells_df.with_columns(
            source_path=pl.lit(None, dtype=pl.Utf8),
            source_type=pl.lit(None, dtype=pl.Utf8),
        )

    # join all_recovered_cells_df with source annotations
    # LEFT JOIN ensures all filled cells are included, with NULL source columns
    # for cells without annotations
    metadata_df = all_recovered_cells_df.join(
        recovered_source_data, on=['solantis_idx', 'column'], how='left'
    )

    # source_type will be inferred AFTER handle resolution in signal detection
    # (handles like "surveyor_rent_log" don't have file extensions)
    metadata_df = metadata_df.with_columns(
        source_type=pl.lit(None, dtype=pl.Utf8)
    )

    # compare actual filled cells to source-annotated cells
    annotated_cells = set(
        metadata_df.filter(pl.col('source_path').is_not_null())
        .select('solantis_idx', 'column')
        .unique()  # if several sources were annotated for one filled cell
        .iter_rows()
    )
    missing_annotations = actual_recovered_cells - annotated_cells

    # emit a warning if LLM missed annotating some fills
    if missing_annotations:
        log.warning(
            f'Found {len(missing_annotations)} filled cells without source '
            f'annotations. LLM may have missed annotating some fills.'
        )

    return metadata_df


def _parse_to_native(val: str, profile_dtype: str) -> Any:
    """Parse a string value to its native Python type based on profile dtype."""
    dt = profile_dtype.lower()
    if 'int' in dt:
        # int("2736.0") raises ValueError, so fall back to float() — the caller
        # (_check_castability) then determines whether it's a lossless cast.
        try:
            return int(val)
        except (ValueError, TypeError):
            return float(val)
    if 'float' in dt or 'decimal' in dt:
        return float(val)
    if 'bool' in dt:
        if val.lower() in ('true', '1', 'yes'):
            return True
        if val.lower() in ('false', '0', 'no'):
            return False
        raise ValueError(f'Cannot parse {val!r} as bool')
    if 'datetime' in dt:
        return datetime.fromisoformat(val)
    if 'date' in dt:
        return date.fromisoformat(val)
    if 'time' in dt:
        return time.fromisoformat(val)
    return val


def _check_castability(val: Any, profile_dtype: str) -> tuple[bool, bool]:
    """Check if value matches or is castable to target dtype.

    Args:
        val: The value to check
        profile_dtype: Target dtype string (e.g., 'int64', 'float', 'utf8')

    Returns:
        Tuple of (exact_match, castable) booleans
    """
    if 'int' in profile_dtype:
        # check if integer and not subclass bool of integer
        exact = isinstance(val, int) and not isinstance(val, bool)
        if exact:
            castable = True
        elif isinstance(val, bool):
            # bools (True=1, False=0) are castable to int
            castable = True
        elif isinstance(val, float):
            # whole-number floats (e.g. 2736.0) are losslessly castable to int;
            # fractional floats (e.g. 2736.5) are not
            castable = val == int(val)
        elif isinstance(val, str):
            try:
                int(val)
                castable = True
            except ValueError:
                castable = False
        else:
            castable = False

    elif 'float' in profile_dtype or 'decimal' in profile_dtype:
        exact = isinstance(val, float)
        if exact:
            castable = True
        elif isinstance(val, int):
            castable = True
        elif isinstance(val, str):
            try:
                float(val)
                castable = True
            except ValueError:
                castable = False
        else:
            castable = False

    elif 'string' in profile_dtype or 'utf8' in profile_dtype:
        exact = isinstance(val, str)
        castable = exact  # strings only

    elif 'bool' in profile_dtype:
        exact = isinstance(val, bool)
        # only integers 0/1 are castable (Python's bool() handles these)
        castable = exact or (isinstance(val, int) and val in (0, 1))

    elif 'datetime' in profile_dtype:
        exact = castable = isinstance(val, datetime)

    elif 'date' in profile_dtype:
        exact = isinstance(val, date) and not isinstance(val, datetime)
        castable = exact or isinstance(val, datetime)

    elif 'time' in profile_dtype:
        exact = isinstance(val, time)
        castable = exact or isinstance(val, datetime)

    else:
        # unknown type - can't validate
        exact = False
        castable = False

    return exact, castable


def _resolve_source(
    handle_or_path: str, sources_metadata: list
) -> Optional[SourceMetadata]:
    """Resolve a source annotation to the registered source it names.

    Args:
        handle_or_path: Handle from LLM annotation (e.g., "sales_data")
        sources_metadata: List of available sources with handles and URIs

    Returns:
        The source's metadata if found, None otherwise (logs error)
    """
    # the notebook shows an agent `semantic_handle or source_handle`, so
    # a fill may be annotated with either name. the target is never
    # assigned a semantic_handle by the profiler
    for src in sources_metadata:
        if handle_or_path in (src.semantic_handle, src.source_handle):
            return src

    # handle not found
    available_handles = [
        src.source_handle
        if src.semantic_handle is None
        and src.source_handle == TARGET_INTERNAL_HANDLE
        else src.semantic_handle
        for src in sources_metadata
    ]
    log.error(
        f"Source handle '{handle_or_path}' not found. "
        f'Available handles: {available_handles}'
    )
    return None


def build_lookup_columns(
    plan: Optional[EnrichedPlan],
    sources_metadata: list,
) -> dict[tuple[str, str], list[str]]:
    """Map each (source, target column) to the columns to look up in.

    Built from the plan's `source_columns` declarations and keyed by the
    registered source's `source_handle`, which resolving an annotation
    also yields, whichever handle the annotation carries.

    Returns a structure like this:
    {('source_handle', 'target_column'): ['source_column']}
    """
    lookup: dict[tuple[str, str], list[str]] = {}
    if plan is None:
        return lookup
    for step in plan.steps:
        if not step.source_columns or step.source_handle == PUBLIC_WEB_HANDLE:
            continue
        source = _resolve_source(step.source_handle, sources_metadata)
        # a step naming a source the run lacks has nothing to look up in
        if source is None:
            continue
        for column in step.target_columns:
            lookup[(source.source_handle, column)] = list(step.source_columns)
    return lookup


def _lookup_in_declared_columns(
    source_lf: pl.LazyFrame,
    source_schema: pl.Schema,
    columns: list[str],
    rec: dict,
) -> tuple[float, Optional[UncommittedReason]]:
    """Look the recovered value up in the columns the plan declared.

    The value is cast into each column's dtype before comparing, so a
    text value still matches a numeric column.

    Returns (source score, the check that failed or None).
    """
    cell = f'{rec["column"]}[{rec["solantis_idx"]}]={rec["value"]}'
    missing = [name for name in columns if name not in source_schema]
    if missing:
        log.warning(
            f'[confidence_scorer] declared source columns {missing} are '
            f'not in {rec["source_path"]}, cannot look up {cell}'
        )
        return 0.0, 'source_lookup_failed'

    value_text = str(rec['value'])
    castable = False
    for name in columns:
        literal = pl.lit(value_text).cast(source_schema[name], strict=False)
        # a value that does not convert to the column's dtype cannot be
        # in that column
        if pl.select(literal).item() is None:
            continue
        castable = True
        if (
            source_lf.filter(pl.col(name) == literal).limit(1).collect().height
            > 0
        ):
            return 0.9, None
    if not castable:
        log.warning(
            f'[confidence_scorer] {cell} does not convert to the dtype of '
            f'any declared source column {columns}'
        )
        return 0.0, 'source_lookup_failed'
    log.warning(
        f'[confidence_scorer] no match for {cell} in declared source '
        f'columns {columns} of {rec["source_path"]}'
    )
    return 0.0, 'value_not_in_source'


def build_signals_and_postprocess_struct(
    fill_metadata_df: pl.DataFrame,
    target_profile: DatasetProfile,
    sources_metadata: list,
    lookup_columns: Optional[dict[tuple[str, str], list[str]]] = None,
) -> tuple[dict, dict]:
    """Compute confidence signals for filled values.

    Expects fill_metadata_df from build_fill_metadata_dfs() with
    columns: solantis_idx, column, value, recovered_dtype, dtype, source_path,
    source_type.
    Source columns may be NULL for cells without source annotations.

    Args:
        lookup_columns: The source columns the plan declared per
            (source handle, target column), from build_lookup_columns.
            A cell with an entry is looked up in exactly those columns;
            a cell without one falls back to searching by column kind.

    Returns:
        Tuple of (signal_scores, postprocess) where signal_scores contains
        confidence scores per cell and postprocess contains dtype issues.
    """
    # create an information structure for the next node, for issues found that
    # need to be handled by the node - will be emitted by this function along
    # with signals
    postprocess: dict[str, list[dict[str, Any]]] = {
        'dtype_casts': [],
        'dtype_incompat': [],
    }

    # define required columns for the fill_metadata_df, if these columns
    # are missing no signals can be computed
    required_cols = {'solantis_idx', 'column', 'value'}
    df_cols = set(fill_metadata_df.columns)
    missing_required = required_cols - df_cols
    if missing_required:
        raise ValueError(
            'fill_metadata_df missing required columns: '
            f'{sorted(missing_required)}'
        )

    has_dtype = 'dtype' in df_cols
    has_recovered_dtype = 'recovered_dtype' in df_cols
    if not has_dtype:
        log.warning(
            'Missing dtype column in fill_metadata_df; '
            'skipping dtype checks and using score 0.0.'
        )
    has_source_cols = {'source_path', 'source_type'}.issubset(df_cols)
    if not has_source_cols:
        log.warning(
            'Missing source_path/source_type columns in '
            'fill_metadata_df; skipping source checks.'
        )

    # initialize structure to append signals to
    # TODO: currently only soft (probabilistic) signals are collected.
    # Future: add hard evidence signals that can override the final confidence
    # (for example rules/patterns calibrated from repeated positive
    #  user feedback on similar fills).
    signal_scores: dict[str, dict[int, CellSignals]] = {}

    # the handles of the target and of every uploaded file. A value taken
    # from them by a copy, join or formula is exact, so being unusual for
    # its column says nothing about it and the column checks below skip it
    exact_source_handles = {TARGET_INTERNAL_HANDLE}
    for source in sources_metadata:
        exact_source_handles.add(source.source_handle)
        if source.semantic_handle:
            exact_source_handles.add(source.semantic_handle)
    exact_source_handles.discard(PUBLIC_WEB_HANDLE)

    # TODO: Signal not used since misleading this way, this can not be
    # implemented correctly before we have a clear way to tell which strategy
    # was used to fill a cell, since existece in source can only be checked
    # for fills that are copied from a column in the source which is relevant
    # only for the source_join and target_lookup strategies.
    # compute dataset characteristics and source-alignment signals
    for rec in fill_metadata_df.to_dicts():  # one loop = one filled cell
        # check if source annotation exists for this cell
        if has_source_cols:
            source_path = rec['source_path']
            # source_type = rec['source_type']
        else:
            source_path = None
            # source_type = None

        # TODO: gate on the strategy here, run for source_join and
        # target_lookup fills only
        # if source_path is not None and source_path != PUBLIC_WEB_HANDLE:
        #     source_score = 0.0
        #     # why the source lookup left the score at zero. it stays set
        #     # whether the lookup ran and found nothing or never ran at
        #     # all: either way nothing vouches for the value
        #     source_check_failure: Optional[UncommittedReason] = (
        #         'source_lookup_failed'
        #     )
        #
        #     # resolve the annotation to the registered source it names
        #     # TODO: remove the unknown handle check, the step merge
        #     # already refuses values crediting a source the run lacks
        #     source = _resolve_source(source_path, sources_metadata)
        #     if source is None:
        #         source_check_failure = 'unknown_source'
        #         log.warning(
        #             '[confidence_scorer] 🚫 No source match for '
        #             f'{rec["column"]}[{rec["solantis_idx"]}] '
        #             f'handle={source_path}'
        #         )
        #     else:
        #         # the columns the plan declared for this source and target
        #         # column; a cell without any cannot be looked up
        #         declared_columns = (lookup_columns or {}).get(
        #             (source.source_handle, rec['column'])
        #         )
        #         # infer source_type from the uri if missing, source_type is
        #         # always None here since LLM annotates with handle not uri.
        #         if source_type is None:
        #             if source.uri.endswith('.csv'):
        #                 source_type = 'csv'
        #             elif source.uri.endswith('.parquet'):
        #                 source_type = 'parquet'
        #
        #         if not declared_columns:
        #             log.warning(
        #                 '[confidence_scorer] no source columns declared for '
        #                 f'{rec["column"]} from {source_path}, cannot look up '
        #                 f'{rec["column"]}[{rec["solantis_idx"]}]'
        #             )
        #         # in case of CSV or Parquet source read source as lazy frame
        #         elif source_type in ('csv', 'parquet'):
        #             try:
        #                 # inspect sources by their validated uris
        #                 if source_type == 'csv':
        #                     lf = pl.scan_csv(source.uri)
        #                 else:  # parquet
        #                     lf = pl.scan_parquet(source.uri)
        #                 source_score, source_check_failure = (
        #                     _lookup_in_declared_columns(
        #                         lf, lf.collect_schema(), declared_columns, rec
        #                     )
        #                 )
        #             except Exception as e:
        #                 # we could not verify the value exists in the
        #                 # source, so the score stays at zero
        #                 log.warning(
        #                     f'Failed to read source {rec["source_path"]}: {e}'
        #                 )
        #         else:
        #             log.warning(
        #                 f'[confidence_scorer] {source.uri} is not a csv or '
        #                 'parquet file, cannot look up '
        #                 f'{rec["column"]}[{rec["solantis_idx"]}]'
        #             )
        #
        #     # append source verification score to soft signals
        #     col = rec['column']
        #     rid = int(rec['solantis_idx'])
        #     cell_scores = signal_scores.setdefault(col, {}).setdefault(
        #         rid, {'soft': [], 'zero_confidence_reasons': []}
        #     )
        #     cell_scores['soft'].append(float(source_score))
        #     if source_check_failure is not None:
        #         cell_scores['zero_confidence_reasons'].append(
        #             source_check_failure
        #         )
        if source_path is None:
            # nothing recorded where this value came from, so there is no
            # claim to verify: score it zero like a failed lookup
            col = rec['column']
            rid = int(rec['solantis_idx'])
            cell_scores = signal_scores.setdefault(col, {}).setdefault(
                rid, {'soft': [], 'zero_confidence_reasons': []}
            )
            cell_scores['soft'].append(0.0)
            cell_scores['zero_confidence_reasons'].append(
                'no_source_annotation'
            )
            log.warning(
                '[confidence_scorer] 🚫 Source info missing for '
                f'{rec["column"]}[{rec["solantis_idx"]}] '
                f'source_path={source_path}'
            )

        # initialize cell_scores for ALL filled cells (with or without source)
        col = rec['column']
        rid = int(rec['solantis_idx'])
        cell_scores = signal_scores.setdefault(col, {}).setdefault(
            rid, {'soft': [], 'zero_confidence_reasons': []}
        )

        # add a dtype-match soft signal for all filled cells;
        # exact_match=0.9, castable=0.8, else=0.0
        # TODO: remove the datatype check as a confidence signal, the step
        # merge already refuses values that do not fit their column
        val = rec['value']  # get the recovered value

        exact = False
        castable = False
        if has_dtype:
            profile_dtype = str(rec['dtype']).lower()  # get dtype from profile
            try:
                # parse string value to native type before checking castability
                # (values are Utf8 in the metadata df due to unpivot)
                if isinstance(val, str):
                    try:
                        val = _parse_to_native(val, profile_dtype)
                    except (ValueError, TypeError):
                        pass  # keep as string — _check_castability handles it
                exact, castable = _check_castability(val, profile_dtype)
                # a value that does not fit the column is wrong, not weak
                score_dtype = 0.9 if exact else (0.8 if castable else 0.0)
                if not castable:
                    cell_scores['zero_confidence_reasons'].append('wrong_dtype')
            # the graph task's time limit ends the run
            except SoftTimeLimitExceeded:
                raise
            # for any unexpected error during datatype check set score to 0.1
            except Exception:
                score_dtype = 0.1
            cell_scores['soft'].append(float(score_dtype))

        if has_dtype:
            # construct postprocess entry for the next node, so it can handle
            # issues before a response is returned to the user
            entry = {
                'column': col,  # each column in the metadata dataframe
                'target_dtype': str(rec['dtype']),  # dtype from profile
            }
            if has_recovered_dtype:
                entry['recovered_dtype'] = rec.get('recovered_dtype')

            # check if recovered schema already matches profile schema
            # if schemas match, no cast needed (skip adding to dtype_casts)
            recovered_dtype = (
                rec.get('recovered_dtype') if has_recovered_dtype else None
            )
            profile_dtype_str = str(rec['dtype'])
            schemas_match = recovered_dtype == profile_dtype_str

            # add entries for filled values that don't match profile dtype:
            # castable → needs type conversion, not castable → incompatible
            # track per column + dtype only
            # ONLY add if schemas don't match AND value is castable
            if not schemas_match and not exact and castable:
                if not any(
                    existing_entry['column'] == entry['column']
                    and existing_entry['target_dtype'] == entry['target_dtype']
                    for existing_entry in postprocess['dtype_casts']
                ):
                    postprocess['dtype_casts'].append(entry)
            elif not castable:
                # add an entry with error information since if values are
                # not castable different handling is needed
                entry_err = {**entry, 'reason': 'not_castable'}
                if not any(
                    existing_entry['column'] == entry_err['column']
                    and existing_entry['target_dtype']
                    == entry_err['target_dtype']
                    and existing_entry.get('reason') == 'not_castable'
                    for existing_entry in postprocess['dtype_incompat']
                ):
                    postprocess['dtype_incompat'].append(entry_err)

        # for numeric columns additionally get a in robust range signal
        # this is based on observed data, filled values may be out of that
        # range and still valid fills
        col_meta = target_profile.columns.get(col, {})
        if source_path in exact_source_handles:
            pass
        elif col_meta.get('kind') == 'numeric':
            lb = col_meta.get('lower_bound')
            ub = col_meta.get('upper_bound')
            if lb is not None and ub is not None:
                try:
                    # convert value to float for range comparison
                    x = float(val)
                    # check if filled value is within lower and upper bound
                    in_range = (x >= float(lb)) and (x <= float(ub))
                    # if out of range set 0.4 since values out of range may
                    # still be valid fills
                    cell_scores['soft'].append(0.9 if in_range else 0.4)
                # the graph task's time limit ends the run
                except SoftTimeLimitExceeded:
                    raise
                except Exception as range_error:
                    # the check itself failed, so add no score at all: the
                    # cell is judged on the signals that did run, and the
                    # dtype signal already scores a value that is no number
                    log.warning(
                        '[confidence_scorer] range check failed for '
                        f'{col}[{rid}]: {range_error}'
                    )

        # for categorical columns only perform a domain check - if filled value
        # is in domain set score 0.9, if not in domain set score 0.4
        elif col_meta.get('kind') == 'categorical':
            domain_values = col_meta.get(
                'domain'
            )  # get domain list from profile
            # make sure it is a list and non-empty
            if isinstance(domain_values, list) and domain_values:
                try:
                    # loop through domain list and check if the filled value
                    # matches any list item
                    is_in_domain = any(
                        (val == d) or (str(val).lower() == str(d).lower())
                        for d in domain_values
                    )
                    cell_scores['soft'].append(0.9 if is_in_domain else 0.4)
                # the graph task's time limit ends the run
                except SoftTimeLimitExceeded:
                    raise
                except Exception as domain_error:
                    # the check itself failed, so add no score at all and
                    # judge the cell on the signals that did run
                    log.warning(
                        '[confidence_scorer] domain check failed for '
                        f'{col}[{rid}]: {domain_error}'
                    )

        # for string columns only check length smaller equal max length
        # is <= max_len set score 0.9, if > max_len set score 0.4
        elif col_meta.get('kind') == 'string':
            max_len = col_meta.get(
                'max_length'
            )  # get max len for column from profile
            if max_len is not None:
                try:
                    if isinstance(val, str):
                        cell_scores['soft'].append(
                            0.9 if len(val) <= int(max_len) else 0.4
                        )
                # the graph task's time limit ends the run
                except SoftTimeLimitExceeded:
                    raise
                except Exception as length_error:
                    # the check itself failed, so add no score at all and
                    # judge the cell on the signals that did run
                    log.warning(
                        '[confidence_scorer] length check failed for '
                        f'{col}[{rid}]: {length_error}'
                    )

    # Log signal scores summary
    total_cells = sum(len(rows) for rows in signal_scores.values())
    log.info(
        f'📊 Signal scores computed for {len(signal_scores)} columns, '
        f'{total_cells} cells total'
    )

    return signal_scores, postprocess


# TODO: the weights parameter is a placeholder for later, like this different
# signals can be given more value than others, for now signals are not weighted
def _geometric_mean(
    scores: list[float],
    epsilon: float = 1e-6,
    weights: list[float] | None = None,
) -> float:
    """
    Compute the geometric mean of scores.

    Args:
        scores: List of scores (must be non-empty)
        epsilon: Small value to avoid log(0), set to 0.000001
        weights: List of non-negative weights (same length as scores)

    Returns:
        Geometric mean of scores, or 0.0 if computation not possible
    """
    # handle empty scores list
    if not scores:
        log.warning('Empty scores list, returning confidence score 0.0')
        return 0.0

    # increase scores that are too low slightly so they don't zero the mean
    floored_scores = [max(float(score), epsilon) for score in scores]
    # if no weights are passed compute the unweighted geometric mean
    if weights is None:
        # since sum of logs equal the log of the product of scores
        log_sum = sum(math.log(score) for score in floored_scores)
        return math.exp(log_sum / len(floored_scores))
    # if weights are supplied perform the below code for weighted geo mean
    weight_list = [float(weight) for weight in weights]

    # validate weights length matches scores length
    if len(floored_scores) != len(weight_list):
        log.warning(
            f'Length mismatch: {len(floored_scores)} scores vs '
            f'{len(weight_list)} weights, returning confidence score 0.0'
        )
        return 0.0

    # check for negative weights or zero total weight
    if any(w < 0 for w in weight_list):
        log.warning('Negative weights detected, returning confidence score 0.0')
        return 0.0

    total_weight = sum(weight_list)
    if total_weight == 0:
        log.warning('Zero total weight, returning confidence score 0.0')
        return 0.0

    weighted_log_sum = sum(
        weight * math.log(score)
        for score, weight in zip(floored_scores, weight_list)
    )
    return math.exp(weighted_log_sum / total_weight)


def compute_cell_confidence(
    signal_scores: dict,
) -> dict[str, dict[int, float]]:
    """Aggregate each cell's signals into one confidence score.

    A cell whose checks all failed to run carries no signals and gets
    no score, which is a fault in these checks rather than a verdict on
    the value. Such a cell is absent from the result and must be
    disclosed to the user, never presented as scored.

    Args:
        signal_scores: Nested mapping of column -> solantis_idx ->
            signals dict, example: {'soft': [0.9, 0.8, 0.7]}

    Returns:
        {column: {solantis_idx: score}} rounded to one decimal.
    """
    # NOTE: assumes solantis_idx is int; if solantis_idx type changes in future,
    # update type annotation to dict[str, dict[<new_type>, float]]
    confidence_out: dict[str, dict[int, float]] = {}
    for col, rows in signal_scores.items():
        confidence_out[col] = {}
        for solantis_idx, signals_dict in rows.items():
            # get all scores in the scores list for the (col, solantis_idx)
            #  TODO: include non-'soft' signals (e.g., 'hard') once they’re
            # added to `signals_dict` and decide how to aggregate them and
            # combine them with the 'soft' signals
            scores = signals_dict.get('soft', [])
            if scores:
                # compute the geometric mean of scores
                geometric_mean_score = _geometric_mean(scores)
                # add to output structure, rounded to one decimal
                # one decimal is good enough for users who'll see this in UI
                # doesn't overwhelm & suggest precision that isn't there (yet)
                confidence_out[col][solantis_idx] = round(
                    geometric_mean_score, 1
                )
    return confidence_out


def count_zero_confidence_cells(
    signal_scores: dict,
) -> dict[tuple[str, UncommittedReason], int]:
    """Count the cells scored at zero, per column and failed check.

    A cell scores zero when a critical check refused the value or could
    not run at all, so each one carries the reason that check recorded.

    Returns a structure like this: {('price', 'value_not_in_source'): 2}
    """
    zero_counts: dict[tuple[str, UncommittedReason], int] = {}
    for col, rows in compute_cell_confidence(signal_scores).items():
        for solantis_idx, score in rows.items():
            if score > 0.0:
                continue
            reasons = signal_scores[col][solantis_idx].get(
                'zero_confidence_reasons'
            )
            if not reasons:
                log.warning(
                    f'[confidence_scorer] {col}[{solantis_idx}] scored zero '
                    'without a recorded reason'
                )
                continue
            # a cell counts once, under the first check that refused it
            key = (col, reasons[0])
            zero_counts[key] = zero_counts.get(key, 0) + 1
    return zero_counts


def clear_zero_confidence_fills(scored_df: pl.DataFrame) -> pl.DataFrame:
    """Empty every cell whose recovered value scored zero confidence.

    The cell goes back to missing and loses its confidence and source
    entries, so nothing downstream shows a value the checks refused or
    claims where it came from.

    Args:
        scored_df: Recovered dataset carrying `confidence_evidence`,
            and `source` when the steps annotated their fills.

    Returns:
        The dataset with those cells emptied.
    """
    # per row, the columns whose recovered value scored zero
    scored_df = scored_df.with_columns(
        pl.col('confidence_evidence')
        .list.eval(
            pl.element()
            .filter(pl.element().struct.field('score') == 0.0)
            .struct.field('column')
        )
        .alias('__zero_columns')
    )
    # only columns holding at least one such value need touching
    cleared_columns = [
        col
        for col in scored_df['__zero_columns'].explode().unique().to_list()
        if col is not None
    ]
    has_source = 'source' in scored_df.columns

    for col in cleared_columns:
        is_cleared = pl.col('__zero_columns').list.contains(pl.lit(col))
        scored_df = scored_df.with_columns(
            pl.when(is_cleared).then(None).otherwise(pl.col(col)).alias(col)
        )
        if has_source:
            # the emptied cell must not keep a claim that it was filled
            scored_df = scored_df.with_columns(
                pl.when(is_cleared)
                .then(
                    pl.col('source').list.eval(
                        pl.element().filter(
                            pl.element().struct.field('column') != pl.lit(col)
                        )
                    )
                )
                .otherwise(pl.col('source'))
                .alias('source')
            )

    # drop the evidence of the emptied values. an empty list is how a
    # row holding no recovered value at all is written
    scored_df = scored_df.with_columns(
        pl.col('confidence_evidence')
        .list.eval(
            pl.element().filter(pl.element().struct.field('score') != 0.0)
        )
        .alias('confidence_evidence')
    )
    if has_source:
        scored_df = scored_df.with_columns(
            pl.when(pl.col('source').list.len() == 0)
            .then(None)
            .otherwise(pl.col('source'))
            .alias('source')
        )
    return scored_df.drop('__zero_columns')


def add_confidence_to_recovered(
    signal_scores: dict, recovered_file_path: str
) -> pl.DataFrame:
    """
    Augments a recovered dataset with per-row confidence evidence.

    Aggregates available confidence information for filled values into a single
    score per (solantis_idx, column), rounds to 1 decimal place, and joins the
    results onto the recovered dataset as a `confidence_evidence` column
    containing a list of `{column, score}` structs per row. Rows without
    evidence receive an empty list.

    Args:
        signal_scores: Nested mapping of column -> solantis_idx -> signals dict
            example: {'soft': [0.9, 0.8, 0.7]}
        recovered_file_path: Path to the recovered dataset (CSV or Parquet)
            to read and annotate. Must include a `solantis_idx` column
            to join on.

    Returns:
        Polars DataFrame of the recovered dataset with an added
        `confidence_evidence` column.
    """
    # NOTE: assumes solantis_idx is int; if solantis_idx type changes in future,
    # update type annotation to dict[str, dict[<new_type>, float]]
    confidence_out: dict[str, dict[int, float]] = {}
    for col, rows in signal_scores.items():
        confidence_out[col] = {}
        for solantis_idx, signals_dict in rows.items():
            # get all scores in the scores list for the (col, solantis_idx)
            #  TODO: include non-'soft' signals (e.g., 'hard') once they’re
            # added to `signals_dict` and decide how to aggregate them and
            # combine them with the 'soft' signals
            scores = signals_dict.get('soft', [])
            if scores:
                # compute the geometric mean of scores
                geometric_mean_score = _geometric_mean(scores)
                # add to output structure, rounded to one decimal
                # one decimal is good enough for users who'll see this in UI
                # doesn't overwhelm & suggest precision that isn't there (yet)
                confidence_out[col][solantis_idx] = round(
                    geometric_mean_score, 1
                )

    # flatten the per-column dictionary into a list
    #  of (solantis_idx, column, score) triples, one for each combination of
    # column and solantis_idx (row)
    triples = [
        (solantis_idx, column, score)
        for column, rows_by_id in confidence_out.items()
        for solantis_idx, score in rows_by_id.items()
    ]

    struct_dtype = pl.Struct({'column': pl.Utf8, 'score': pl.Float64})
    empty_list = pl.lit([], dtype=pl.List(struct_dtype))

    # `triples` may be empty if no scores were produced (e.g., no filled
    # cells); in this case return an empty DataFrame with the expected schema.
    if not triples:
        df_with_confidence = pl.DataFrame(
            schema={
                'solantis_idx': pl.Int64,
                'confidence_evidence': pl.List(struct_dtype),
            }
        )
    else:
        # Create a long DataFrame with one row per (solantis_idx, column) and a
        # `confidence_evidence` struct for that single (solantis_idx, column)
        # pair.
        df_with_confidence = pl.DataFrame(
            triples, schema=['solantis_idx', 'column', 'score'], orient='row'
        ).with_columns(
            pl.col('solantis_idx').cast(pl.Int64),
            pl.struct(['column', 'score']).alias('confidence_evidence'),
        )

        # Group by row (solantis_idx): if several values were filled in
        # one row, this collects one struct per filled column into a list.
        df_with_confidence = df_with_confidence.group_by(
            'solantis_idx', maintain_order=True
        ).agg(pl.col('confidence_evidence'))

    # auto-detect format and read recovered dataset, allows for CSV and Parquet
    ext = Path(recovered_file_path).suffix.lower()
    if ext == '.csv':
        df_recovered = pl.read_csv(recovered_file_path)
    elif ext == '.parquet':
        df_recovered = pl.read_parquet(recovered_file_path)
    else:
        raise ValueError(f'Unsupported file format: {ext}')

    if 'solantis_idx' not in df_recovered.columns:
        raise ValueError(
            "Recovered dataset must include a 'solantis_idx' column to join "
            'confidence evidence on'
        )

    # CSVs can load solantis_idx as Utf8; normalize so the join works.
    try:
        df_recovered = df_recovered.with_columns(
            pl.col('solantis_idx').cast(pl.Int64)
        )
    # the graph task's time limit ends the run as stopped, not as a failure
    except SoftTimeLimitExceeded:
        raise
    except Exception as e:
        raise ValueError(
            "Recovered dataset 'solantis_idx' column must be integer "
            '(or castable to integer)'
        ) from e

    # join confidence evidence onto the recovered dataframe on solantis_idx
    df_recovered = df_recovered.join(
        df_with_confidence, on='solantis_idx', how='left'
    ).with_columns(
        pl.when(pl.col('confidence_evidence').is_null())
        # empty list if no confidence evidence for row, all rows without
        # filled values
        .then(empty_list)
        # otherwise add the confidence evidence column
        .otherwise(pl.col('confidence_evidence'))
        .alias('confidence_evidence')
    )

    return df_recovered
