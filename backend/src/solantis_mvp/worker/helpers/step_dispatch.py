"""Helpers for the step dispatcher node."""

import logging

import polars as pl

from solantis_mvp.worker.constants import (
    FLOAT_TYPES,
    INTEGER_TYPES,
    SOURCELESS_HANDLES,
    UncommittedReason,
)
from solantis_mvp.worker.helpers.missing_value_report import (
    mask_ids_by_column,
)
from solantis_mvp.worker.schemas.null_reports import MissingValueReport
from solantis_mvp.worker.schemas.plan import EnrichedStep
from solantis_mvp.worker.schemas.state import (
    PipelineBuilderState,
    UncommittedFills,
)
from solantis_mvp.worker.schemas.step_execution import StepStatus

log = logging.getLogger('solantis.graph')


def get_status(
    state: PipelineBuilderState,
    step_id: str,
) -> StepStatus:
    """Return the status entry for the given step id.

    Args:
        state: Current PipelineBuilderState carrying the step_statuses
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


def find_ready_steps(state: PipelineBuilderState) -> list[EnrichedStep]:
    """Return all plan steps that are ready to run.

    A step is ready when its status is pending and every step it
    depends on has completed.

    Args:
        state: Current PipelineBuilderState with the approved plan and
            step_statuses populated.

    Returns:
        A list of EnrichedStep entries ready for dispatch. Empty if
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
    ready_steps: list[EnrichedStep] = []
    for step in state.plan.steps:
        step_status = get_status(state, step.step_id)
        # skip steps that have already started, completed, or failed
        if step_status.status != 'pending':
            continue
        # dispatch this step only when all of its dependencies completed
        if all(dep_id in completed_ids for dep_id in step.depends_on):
            ready_steps.append(step)
    return ready_steps


def find_blocked_steps(state: PipelineBuilderState) -> list[StepStatus]:
    """Find the pending steps a failed step keeps from running.

    A step is blocked when a step it depends on failed, directly or
    through other steps: with step_2 failed, step_3 depending on step_2
    and step_4 depending on step_3, both step_3 and step_4 are blocked.

    Args:
        state: Current PipelineBuilderState with the approved plan and
            step_statuses populated.

    Returns:
        A failed status with the reason per blocked step, e.g.
            [StepStatus(step_id='step_3', status='failed',
                        error_details='depends on step_2, which failed')]
        Empty when no step failed or no pending step depends on one.
    """
    if state.plan is None:
        return []
    failed_ids = {
        step_status.step_id
        for step_status in state.step_statuses
        if step_status.status == 'failed'
    }
    pending_ids = {
        step_status.step_id
        for step_status in state.step_statuses
        if step_status.status == 'pending'
    }
    blocked: list[StepStatus] = []
    # each pass blocks the pending steps that depend on a failed step; a
    # step blocked in one pass blocks its own dependents in the next, and
    # a pass that blocks nothing ends the search
    while True:
        newly_blocked = [
            step
            for step in state.plan.steps
            if step.step_id in pending_ids
            and any(
                dependency_id in failed_ids for dependency_id in step.depends_on
            )
        ]
        if not newly_blocked:
            return blocked
        for step in newly_blocked:
            # the first failed step it depends on, named in the reason
            failed_dependency = next(
                dependency_id
                for dependency_id in step.depends_on
                if dependency_id in failed_ids
            )
            blocked.append(
                StepStatus(
                    step_id=step.step_id,
                    status='failed',
                    error_details=(
                        f'depends on {failed_dependency}, which failed'
                    ),
                )
            )
            failed_ids.add(step.step_id)
            pending_ids.remove(step.step_id)


def _in_column_dtype(
    column: str,
    base_dtype: pl.DataType,
    step_dtype: pl.DataType,
) -> pl.Expr:
    """Return the step's value in the dtype of the column it fills.

    Values that do not convert become null, which is what marks them
    as refused later. Values already in the column's dtype pass
    through untouched.
    """
    step_value = pl.col(f'__step_{column}')
    if step_dtype == base_dtype:
        return step_value.alias(f'__cast_{column}')
    if base_dtype in INTEGER_TYPES and step_dtype in FLOAT_TYPES:
        # casting a float to an integer rounds it, so 3.7 would land in
        # the column as 3, a value the step never produced. null every
        # float that is not already a whole number: 3.7 becomes null,
        # 3.0 stays and casts to 3
        step_value = (
            pl.when(step_value == step_value.floor())
            .then(step_value)
            .otherwise(None)
        )
    # the value as the column's own dtype, e.g. '42' as 42 for an
    # integer column, and null where it does not convert at all
    return step_value.cast(base_dtype, strict=False).alias(f'__cast_{column}')


def _unknown_source(column: str, known_handles: set[str]) -> pl.Expr:
    """Return an expression flagging fills from a handle we do not have.

    True on rows whose __source_step holds an entry for this column
    naming a provenance outside known_handles. A column the step left
    unannotated has no entry, so it is never flagged.
    """
    handles = list(known_handles | SOURCELESS_HANDLES)
    return (
        pl.col('__source_step')
        .list.eval(
            pl.element().filter(
                (pl.element().struct.field('column') == pl.lit(column))
                & ~pl.element().struct.field('provenance').is_in(handles)
            )
        )
        .list.len()
        # a null list has a null length, which is no entry, not a match
        .fill_null(0)
        > 0
    )


def _count_matches(
    merged: pl.DataFrame,
    to_count: dict[str, pl.Expr],
) -> dict[str, int]:
    """Evaluate one expression per column and count the True cells.

    Returns a structure like this: {'price': 3, 'qty': 0, 'name': 1}
    """
    return merged.select(
        [expr.sum().alias(col) for col, expr in to_count.items()]
    ).row(0, named=True)


def _uncommitted_entries(
    step_id: str,
    reason: UncommittedReason,
    counts: dict[str, int],
) -> list[UncommittedFills]:
    """Return one entry per column that refused values, zeros dropped."""
    return [
        UncommittedFills(
            step_id=step_id,
            column=col,
            reason=reason,
            count=count,
        )
        for col, count in counts.items()
        if count
    ]


def _strip_refused_source_entries(
    to_revert: dict[str, pl.Expr],
    target_columns: list[str],
) -> pl.Expr:
    """Drop provenance entries for cells whose value was not taken.

    For each target column, rows where to_revert is True lose the matching
    {column, provenance} entry in __source_step. An empty list becomes
    null.
    """
    source = pl.col('__source_step')
    # for each column in merged affected by the step, for each row if
    # to_revert[col] is true on that row, drop list entries whose column field
    # is that name; otherwise leave the list as-is.
    for col in target_columns:
        source = (
            pl.when(to_revert[col])
            # remove the struct for that column from the list
            .then(
                source.list.eval(
                    pl.element().filter(
                        pl.element().struct.field('column') != pl.lit(col)
                    )
                )
            )
            .otherwise(source)
        )
    return (
        pl.when(source.list.len() == 0)
        .then(None)
        .otherwise(source)
        .alias('__source_step')
    )


# TODO: make this one lazy later
def apply_step_fills(
    merged: pl.DataFrame,
    step: EnrichedStep,
    mask_ids: dict[str, list[int]],
    known_handles: set[str],
) -> tuple[pl.DataFrame, list[UncommittedFills], int]:
    """Write the step's values into the columns it is responsible for.

    A cell takes the step's value only if it is still missing, meaning
    missing in the user's data and not filled by an earlier step, and no
    check refused that value. Values left out lose their source
    annotation, so nothing claims a fill that did not happen.

    Args:
        merged: Base dataset joined with the step's output, carrying a
            ``__step_{column}`` per target column and ``__source_step``
            when the step annotated its fills.
        step: The step whose output is being applied.
        mask_ids: Fillable solantis_idx values, keyed by column, from
            the run's missing value report.
        known_handles: Semantic handles of the run's uploaded sources.

    Returns:
        (dataset with the step's values applied, refused value counts,
        number of cells that took a value from the step).
    """
    # bool: whether the step annotated the fills it made
    step_has_source = '__source_step' in merged.columns

    # {column: expression that is True on the solantis_idx values
    # listed as missing for that column}
    # example: {'column_1': pl.col('solantis_idx').is_in([1, 2, 3])}
    fillable = {
        col: pl.col('solantis_idx').is_in(mask_ids.get(col, []))
        for col in step.target_columns
    }
    # add one __cast_{col} column per target column, holding the step's
    # value in that column's own dtype and null where it does not
    # convert. the checks and the merge below read this value and never
    # the raw one: comparing across dtypes raises, and the converted
    # value is the one a cell would actually receive
    merged = merged.with_columns(
        [
            _in_column_dtype(
                col, merged.schema[col], merged.schema[f'__step_{col}']
            )
            for col in step.target_columns
        ]
    )

    # a cell listed as missing in the report that is not null was filled by
    # an earlier step; stored as one __filled_earlier_{col} column per target
    # column now, before the commit below fills the column and changes it
    merged = merged.with_columns(
        [
            (fillable[col] & pl.col(col).is_not_null()).alias(
                f'__filled_earlier_{col}'
            )
            for col in step.target_columns
        ]
    )
    filled_earlier = {
        col: pl.col(f'__filled_earlier_{col}') for col in step.target_columns
    }
    # returns an expression that evaluates to True for all values in a column
    # that should not have been filled; example expression:
    # ~fillable['price'] & pl.col('__cast_price').ne_missing(pl.col('price'))
    cell_not_missing = {
        # cell was not missing and is not the same as in the base column
        # this means a cell that shouldn't have been filled was filled
        # also counts values now missing that weren't missing before
        # evaluates to True for a cell where values shouldn't have been filled
        col: ~fillable[col] & pl.col(f'__cast_{col}').ne_missing(pl.col(col))
        for col in step.target_columns
    }
    # returns an expression that evaluates to True where the step wrote a
    # value into a fillable cell that does not convert to the column's
    # dtype, like 'n/a' into an integer column; example expression:
    # fillable['price'] & pl.col('__step_price').is_not_null()
    #   & pl.col('__cast_price').is_null()
    wrong_dtype = {
        col: fillable[col]
        # cells an earlier step filled keep that value, so this step's
        # value there is discarded even with a wrong dtype and never
        # checked or counted
        & ~filled_earlier[col]
        & pl.col(f'__step_{col}').is_not_null()
        & pl.col(f'__cast_{col}').is_null()
        for col in step.target_columns
    }
    # returns an expression that evaluates to True where the step filled a
    # cell but credited a source the run does not have; excludes
    # wrong_dtype so a value both checks refuse is only counted once
    if step_has_source:
        unknown_source = {
            col: fillable[col]
            # cells an earlier step filled keep that value, so this step's
            # value there is discarded even with a wrong source and never
            # checked or counted
            & ~filled_earlier[col]
            & _unknown_source(col, known_handles)
            & ~wrong_dtype[col]
            for col in step.target_columns
        }
    else:
        # a step that annotated nothing can not name an unknown source
        unknown_source = {col: pl.lit(False) for col in step.target_columns}
    cell_not_missing_counts = _count_matches(merged, cell_not_missing)
    wrong_dtype_counts = _count_matches(merged, wrong_dtype)
    unknown_source_counts = _count_matches(merged, unknown_source)

    # merge the step's value into every fillable cell no check refused,
    # every other cell keeps the value the base already held
    commit = {
        col: fillable[col]
        # the first fill wins: a cell an earlier step filled keeps its
        # value, and is never overwritten with a different or empty one
        & ~filled_earlier[col]
        & ~wrong_dtype[col]
        & ~unknown_source[col]
        for col in step.target_columns
    }
    # a cell counts as filled by this step when the merge takes the step's
    # value for it (commit) and that value is not empty, since commit is
    # also True where the step left a missing cell empty
    cells_filled = sum(
        _count_matches(
            merged,
            {
                col: commit[col] & pl.col(f'__cast_{col}').is_not_null()
                for col in step.target_columns
            },
        ).values()
    )
    merged = merged.with_columns(
        [
            pl.when(commit[col])
            .then(pl.col(f'__cast_{col}'))
            .otherwise(pl.col(col))
            .alias(col)
            for col in step.target_columns
        ]
    )
    total_cell_not_missing = sum(cell_not_missing_counts.values())
    if total_cell_not_missing:
        log.warning(
            '⚠️ [merge] step %r wrote %d cells that were not missing; '
            'restored the original values: %s',
            step.step_id,
            total_cell_not_missing,
            {
                col: count
                for col, count in cell_not_missing_counts.items()
                if count
            },
        )
    total_wrong_dtype = sum(wrong_dtype_counts.values())
    if total_wrong_dtype:
        log.warning(
            '⚠️ [merge] step %r wrote %d values that do not convert to '
            'the column data type; left the cells missing: %s',
            step.step_id,
            total_wrong_dtype,
            {col: count for col, count in wrong_dtype_counts.items() if count},
        )
    total_unknown_source = sum(unknown_source_counts.values())
    if total_unknown_source:
        log.warning(
            '⚠️ [merge] step %r credited %d values to a source the run '
            'does not have; left the cells missing: %s',
            step.step_id,
            total_unknown_source,
            {
                col: count
                for col, count in unknown_source_counts.items()
                if count
            },
        )

    # revert values in metadata columns the step added for cells whose value
    # was not taken, the join that created merged added them and even
    # though actual values were not filled, the metadata is still there
    total_refused = (
        total_cell_not_missing + total_wrong_dtype + total_unknown_source
    )
    # cells an earlier step filled did not take this step's value either,
    # so the earlier step's source entry stays
    total_filled_earlier = sum(_count_matches(merged, filled_earlier).values())
    if (total_refused or total_filled_earlier) and step_has_source:
        # a cell that kept the base value must not carry a claim that it
        # was filled, so remove any metadata indicating a fill was made
        to_revert = {
            col: cell_not_missing[col]
            | wrong_dtype[col]
            | unknown_source[col]
            | filled_earlier[col]
            for col in step.target_columns
        }
        merged = merged.with_columns(
            _strip_refused_source_entries(to_revert, step.target_columns)
        )

    merged = merged.drop(
        [f'__step_{col}' for col in step.target_columns]
        + [f'__cast_{col}' for col in step.target_columns]
        + [f'__filled_earlier_{col}' for col in step.target_columns]
    )

    # construct the UncommittedFills list used to communicate what was removed
    # to the user, one dict object per column and reason
    uncommitted = (
        _uncommitted_entries(
            step.step_id, 'cell_not_missing', cell_not_missing_counts
        )
        + _uncommitted_entries(step.step_id, 'wrong_dtype', wrong_dtype_counts)
        + _uncommitted_entries(
            step.step_id, 'unknown_source', unknown_source_counts
        )
    )
    return merged, uncommitted, cells_filled


def merge_step_output(
    base_s3_uri: str,
    step: EnrichedStep,
    step_output_s3_uri: str,
    run_id: str,
    user_id: str,
    bucket: str,
    report: MissingValueReport,
    known_handles: set[str],
) -> tuple[str, list[UncommittedFills], int]:
    """Merge a step's target_columns into the running base dataset.

    Reads base + step output from S3 and takes the step's value only for
    cells that are still missing, meaning missing in the user's data and
    not filled by an earlier step; every other cell keeps what the base
    already held. Writes the merged result to a fresh S3
    key, returns the new URI.

    Args:
        base_s3_uri: Current running base dataset URI.
        step: The completed step whose output is being merged.
        step_output_s3_uri: URI of the step's output dataset.
        run_id, user_id, bucket: S3 namespacing.
        report: Missing value report defining which cells may be filled,
            built on the same frame the base dataset came from.
        known_handles: Semantic handles of the run's uploaded sources.

    Returns:
        (S3 URI of the new merged base, refused value counts, number of
        cells that took a value from the step).

    Raises:
        ValueError: On merge invariant violation (row-count mismatch,
            missing target columns, duplicate solantis_idx).
    """
    # --- Prep ---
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

    # --- Apply the fills that passed every check ---
    # values that failed a check are left out of the base and returned
    # as counts per column and reason
    merged, uncommitted, cells_filled = apply_step_fills(
        merged=merged,
        step=step,
        mask_ids=mask_ids_by_column(report),
        known_handles=known_handles,
    )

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

    # --- Clean up ---

    # restore base's column order; append 'source' last if it was
    # newly added by this merge. base from the raw target dataset
    # has no 'source' column initially, so 'source' joins the column
    # order on the first merge that introduces it and stays last on
    # every subsequent merge
    output_cols = list(base.columns)
    if 'source' in merged.columns and 'source' not in output_cols:
        output_cols.append('source')
    merged = merged.select(output_cols)

    # fresh S3 key per step, partitioned by run_id
    new_s3_uri = (
        f's3://{bucket}/{user_id}/{run_id}/'
        f'intermediary/merged_{step.step_id}.parquet'
    )
    # --- Write ---
    merged.write_parquet(new_s3_uri)
    return new_s3_uri, uncommitted, cells_filled


def merge_source_entries(
    base_list: list[dict] | None,
    step_list: list[dict] | None,
) -> list[dict] | None:
    """Merge two per-row source struct lists by 'column' field.

    Each list contains structs of shape
    {'column': str, 'provenance': str}. On column collision, the
    entry from `step_list` overrides the one from `base_list`.
    Otherwise entries are concatenated. Returns None when both inputs
    are None/empty.
    """
    if not base_list and not step_list:
        return None
    by_column: dict[str, dict] = {
        entry['column']: entry for entry in (base_list or [])
    }
    for entry in step_list or []:
        by_column[entry['column']] = entry
    return list(by_column.values())
