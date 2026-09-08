"""Helpers for the step dispatcher node."""

import logging
from typing import Literal

import polars as pl

from solantis_mvp.worker.schemas.imputation_plan import StepUnion
from solantis_mvp.worker.schemas.null_reports import MissingValueReport
from solantis_mvp.worker.schemas.state import ImputationCoreState
from solantis_mvp.worker.schemas.step_execution import StepStatus

log = logging.getLogger('horizon.graph')


def get_status(
    state: ImputationCoreState,
    step_id: str,
) -> StepStatus:
    """Return the status entry for the given step id.

    Args:
        state: Current ImputationCoreState carrying the step_statuses
            list.
        step_id: Identifier of the step whose status is being fetched.

    Returns:
        The StepStatus with a matching step_id.

    Raises:
        KeyError: If no status entry exists for the given step_id.
    """
    for step_status in state.step_statuses:
        if step_status.step_id == step_id:
            return step_status
    raise KeyError(f'no step status found for step_id={step_id!r}')


def find_ready_steps(state: ImputationCoreState) -> list[StepUnion]:
    """Return all plan steps that are ready to run.

    A step is ready when its status is pending and every step it
    depends on has completed.

    Args:
        state: Current ImputationCoreState with the approved plan and
            step_statuses populated.

    Returns:
        A list of StepUnion entries ready for dispatch. Empty if
        no plan is set or no step currently satisfies the readiness
        conditions.
    """
    if state.plan is None:
        return []
    # collect ids of all steps that have already completed — a step is
    # only considered ready when every id in its depends_on is in here
    completed_ids = {
        step_status.step_id
        for step_status in state.step_statuses
        if step_status.status == 'completed'
    }
    ready_steps: list[StepUnion] = []
    for step in state.plan.steps:
        step_status = get_status(state, step.step_id)
        # skip steps that have already started, completed, or failed
        if step_status.status != 'pending':
            continue
        # dispatch this step only when all of its dependencies completed
        if all(dep_id in completed_ids for dep_id in step.depends_on):
            ready_steps.append(step)
    return ready_steps


def mask_ids_by_column(report: MissingValueReport) -> dict[str, list[int]]:
    """Expand the report's spans into the row ids that may be filled.

    solantis_idx is assigned as each row's position in the frame the
    report was built on, so a span index is also that row's solantis_idx.
    The annotation accepts SampleMissingValueReport too, since it
    subclasses this one — pass the report built on the same frame whose
    rows you are matching.

    Args:
        report: Missing value report for the target dataset.

    Returns:
        The solantis_idx values that are missing, keyed by column name.
        Columns with no missing values are absent.
    """
    return {
        # expand each inclusive (start, end) span into its row ids
        col.name: [
            row_idx
            for start_row, end_row in col.spans
            for row_idx in range(start_row, end_row + 1)
        ]
        for col in report.columns
    }


def _drop_source_entries(
    source_list: list[dict] | None,
    dropped_columns: list[str] | None,
) -> list[dict] | None:
    """Remove provenance entries for columns whose value was not taken.

    Args:
        source_list: Per-row source structs from the step output.
        dropped_columns: Column names whose value was restored to the base.

    Returns:
        The remaining entries, or None when nothing is left.
    """
    if not source_list:
        return None
    if not dropped_columns:
        return source_list
    dropped = set(dropped_columns)
    kept = [entry for entry in source_list if entry['column'] not in dropped]
    return kept or None


def merge_step_output(
    base_s3_uri: str,
    step: StepUnion,
    step_output_s3_uri: str,
    run_id: str,
    user_id: str,
    graph_mode: Literal['sample', 'full'],
    bucket: str,
    report: MissingValueReport,
) -> str:
    """Merge a step's target_columns into the running base dataset.

    Reads base + step output from S3 and takes the step's value only for
    cells that were missing in the user's data; every other cell keeps
    what the base already held. Writes the merged result to a fresh S3
    key, returns the new URI.

    Args:
        base_s3_uri: Current running base dataset URI.
        step: The completed step whose output is being merged.
        step_output_s3_uri: URI of the step's output dataset.
        run_id, user_id, graph_mode, bucket: S3 namespacing.
        report: Missing value report defining which cells may be filled,
            built on the same frame the base dataset came from.

    Returns:
        S3 URI of the new merged base.

    Raises:
        ValueError: On merge invariant violation (row-count mismatch,
            missing target columns, duplicate solantis_idx).
    """
    # polars reads s3:// URIs natively via object_store
    base = pl.read_parquet(base_s3_uri)
    step_output = pl.read_parquet(step_output_s3_uri)

    # row count must match for a 1:1 join on solantis_idx
    if base.height != step_output.height:
        raise ValueError(
            f'merge invariant violated: base has {base.height} rows, '
            f'step {step.step_id!r} output has {step_output.height}'
        )

    # step output must carry every column the step is responsible for
    missing_cols = set(step.target_columns) - set(step_output.columns)
    if missing_cols:
        raise ValueError(
            f'step {step.step_id!r} output is missing target columns: '
            f'{sorted(missing_cols)}'
        )

    # bring step_output's source column through the join under a
    # temp name to avoid colliding with base's source column
    base_has_source = 'source' in base.columns
    step_has_source = 'source' in step_output.columns
    step_cols = ['solantis_idx', *step.target_columns]
    if step_has_source:
        step_cols.append('source')
    step_select = step_output.select(step_cols)
    if step_has_source:
        step_select = step_select.rename({'source': '__source_step'})
    # keep base's target columns next to the step's so each cell can be
    # chosen individually below
    step_select = step_select.rename(
        {col: f'__step_{col}' for col in step.target_columns}
    )

    # validate='1:1' raises on duplicate solantis_idx on either side
    merged = base.join(
        step_select,
        on='solantis_idx',
        how='left',
        validate='1:1',
    )

    # a cell may only take the step's value if it was missing in the
    # user's data; anything else keeps what the base already held
    mask_ids = mask_ids_by_column(report)
    fillable = {
        col: pl.col('solantis_idx').is_in(mask_ids.get(col, []))
        for col in step.target_columns
    }
    # cells the step changed that it was not allowed to touch. ne_missing
    # so a null on either side still counts as a difference
    reverted = {
        col: ~fillable[col] & pl.col(f'__step_{col}').ne_missing(pl.col(col))
        for col in step.target_columns
    }
    reverted_counts = merged.select(
        [expr.sum().alias(col) for col, expr in reverted.items()]
    ).row(0, named=True)

    merged = merged.with_columns(
        [
            pl.when(fillable[col])
            .then(pl.col(f'__step_{col}'))
            .otherwise(pl.col(col))
            .alias(col)
            for col in step.target_columns
        ]
    )

    total_reverted = sum(reverted_counts.values())
    if total_reverted:
        log.warning(
            '🛡️ [merge] step %r wrote %d cells that were not missing; '
            'restored the original values: %s',
            step.step_id,
            total_reverted,
            {col: n for col, n in reverted_counts.items() if n},
        )
        if step_has_source:
            # a restored cell must not keep a claim that it was filled
            merged = merged.with_columns(
                pl.struct(
                    [
                        pl.col('__source_step'),
                        pl.concat_list(
                            [
                                pl.when(reverted[col])
                                .then(pl.lit(col))
                                .otherwise(None)
                                for col in step.target_columns
                            ]
                        )
                        .list.drop_nulls()
                        .alias('__reverted'),
                    ]
                )
                .map_elements(
                    lambda row: _drop_source_entries(
                        row['__source_step'], row['__reverted']
                    ),
                    return_dtype=pl.List(
                        pl.Struct({'column': pl.Utf8, 'provenance': pl.Utf8})
                    ),
                )
                .alias('__source_step')
            )

    merged = merged.drop([f'__step_{col}' for col in step.target_columns])

    # both sides have source: merge per-row by 'column' field.
    # filter to rows that have at least one side non-null so the
    # Python UDF doesn't run on untouched rows
    if base_has_source and step_has_source:
        merged = merged.with_row_index('__idx')
        needs_merge = (
            pl.col('source').is_not_null()
            | pl.col('__source_step').is_not_null()
        )
        to_merge = merged.filter(needs_merge)
        untouched = merged.filter(~needs_merge)
        merged_subset = to_merge.with_columns(
            # pack both list columns into a single struct column per
            # row, e.g. {"source": [...], "__source_step": [...]},
            # run merge_source_entries on the struct, write the
            # result back as the canonical 'source' column
            pl.struct(['source', '__source_step'])
            .map_elements(
                lambda row: merge_source_entries(
                    row['source'], row['__source_step']
                ),
                return_dtype=pl.List(
                    pl.Struct({'column': pl.Utf8, 'provenance': pl.Utf8})
                ),
            )
            .alias('source')
        )
        # restore pre-split row order via the index column
        merged = (
            pl.concat([merged_subset, untouched])
            .sort('__idx')
            .drop('__idx', '__source_step')
        )
    elif step_has_source:
        # only step contributed source — promote to the canonical name
        merged = merged.rename({'__source_step': 'source'})

    # restore base's column order; append 'source' last if it was
    # newly added by this merge. base from the raw target dataset
    # has no 'source' column initially, so 'source' joins the column
    # order on the first merge that introduces it and stays last on
    # every subsequent merge
    output_cols = list(base.columns)
    if 'source' in merged.columns and 'source' not in output_cols:
        output_cols.append('source')
    merged = merged.select(output_cols)

    # fresh S3 key per step, partitioned by run_id and graph_mode
    new_s3_uri = (
        f's3://{bucket}/{user_id}/{run_id}/{graph_mode}/'
        f'intermediary/merged_{step.step_id}.parquet'
    )
    merged.write_parquet(new_s3_uri)
    return new_s3_uri


def merge_source_entries(
    base_list: list[dict] | None,
    step_list: list[dict] | None,
) -> list[dict] | None:
    """Merge two per-row source struct lists by 'column' field.

    Each list contains structs of shape
    {'column': str, 'provenance': str}. On column collision, the
    entry from `step_list` overrides the one from `base_list` (later
    step wins, supports re-imputation of the same column). Otherwise
    entries are concatenated. Returns None when both inputs are
    None/empty.
    """
    if not base_list and not step_list:
        return None
    by_column: dict[str, dict] = {
        entry['column']: entry for entry in (base_list or [])
    }
    for entry in step_list or []:
        by_column[entry['column']] = entry
    return list(by_column.values())
