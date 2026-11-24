"""Step dispatcher node for the pipeline builder subgraph.

Folds outputs of newly-completed steps into the running base dataset,
marks the steps a failed step blocks as failed, then makes one of three
routing decisions:
1. Every step completed or failed — write the final dataset uri and
   terminate, or terminate with a structured error when none completed.
2. Ready steps — resolve input and output dataset uris for every ready
   step, flip their status to in_progress, and dispatch them to the
   notebook scaffolder.
3. Otherwise — wait for the steps still in progress.
"""

import logging
from pathlib import Path

from langgraph.graph import END
from langgraph.types import Command, Send

from solantis_mvp.helpers.file_storage import (
    download_s3_to_tmp,
    generate_run_tmp_path,
    s3_uri_to_key,
)
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.helpers.cost_and_runtime import measure_node_runtime
from solantis_mvp.worker.helpers.execution_progress import (
    MAX_PREVIEW_ROWS,
    add_dataset_preview_event,
    add_step_statuses_event,
    choose_preview_columns,
    choose_preview_rows,
)
from solantis_mvp.worker.helpers.step_dispatch import (
    find_blocked_steps,
    find_ready_steps,
    get_status,
    merge_step_output,
)
from solantis_mvp.worker.schemas.state import (
    GraphError,
    PipelineBuilderState,
    UncommittedFills,
)
from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    StepWorkerState,
    merge_step_statuses,
)

log = logging.getLogger('solantis.graph')


@measure_node_runtime('step_dispatcher')
def step_dispatcher(state: PipelineBuilderState) -> Command:
    """Decide what to do next for the current plan execution.

    Folds outputs of newly-completed steps into the running merged
    base before deciding routing. Each dispatched step has its
    input/output dataset uris resolved and status flipped to
    in_progress.

    Args:
        state: Current PipelineBuilderState with plan, step_statuses,
            target_dataset_uri, and run_id populated.

    Returns:
        A LangGraph Command — either terminating the subgraph (with an
        error or the final dataset uri) or dispatching one or more
        ready steps to the notebook scaffolder via Send.
    """
    # ============================================================
    #  MERGE PASS — fold completed step outputs into running base
    # ============================================================
    # the sampler initializes merged_dataset_uri to target_s3_uri so it
    # is always set by the time the dispatcher runs
    if state.merged_dataset_uri is None:
        raise ValueError(
            'merged_dataset_uri is unset on state — the sampler must '
            'initialize it'
        )
    current_merged_uri: str = state.merged_dataset_uri

    # without it the merge cannot tell which cells were missing, so every
    # step output would be taken wholesale
    if state.missing_value_report is None:
        raise ValueError(
            'missing_value_report is unset on state — load_null_profiler '
            'must initialize it'
        )
    missing_value_report = state.missing_value_report

    # completed steps whose outputs haven't been folded in yet
    unmerged_completed = [
        step
        for step in (state.plan.steps if state.plan else [])
        if get_status(state, step.step_id).status == 'completed'
        and step.step_id not in state.merged_step_ids
    ]
    new_merged_ids: set[str] = set()
    # the statuses of the steps merged now, each with cells_filled set to how
    # many cells the merge put into the dataset; only the execution progress
    # page shows cells_filled
    statuses_with_cells_filled: list[StepStatus] = []
    # the steps whose merge failed, each saved as failed with the reason
    merge_failed_statuses: list[StepStatus] = []
    # values the merges refused, reported to the user by the output handler
    uncommitted_fills: list[UncommittedFills] = []
    # the handles a step's fills may credit; a fill crediting anything
    # else names a source this run does not have
    known_handles = {
        source.semantic_handle or source.source_handle
        for source in (state.sources_metadata or [])
    }

    # fold each unmerged step's target_columns into the running base
    for step in unmerged_completed:
        step_status = get_status(state, step.step_id)
        if step_status.output_dataset_uri is None:
            raise ValueError(
                f'completed step {step.step_id!r} has no '
                'output_dataset_uri — cannot merge'
            )
        try:
            (
                current_merged_uri,
                step_uncommitted,
                cells_filled,  # only for the execution progress page
            ) = merge_step_output(
                # merge logic args
                base_s3_uri=current_merged_uri,
                step=step,
                step_output_s3_uri=step_status.output_dataset_uri,
                # S3 path construction for the new merged base
                run_id=state.run_id,
                user_id=state.user_id,
                bucket=app_settings.aws_data_bucket,
                # defines which cells this step is allowed to fill
                report=state.missing_value_report,
                known_handles=known_handles,
            )
            new_merged_ids.add(step.step_id)
            statuses_with_cells_filled.append(
                step_status.model_copy(update={'cells_filled': cells_filled})
            )
            # add this step's entries, one per column and reason, to
            # those of the steps already merged in this pass. a step
            # that refused nothing adds no new entry
            uncommitted_fills.extend(step_uncommitted)
            log.info(
                '🔀 [step_dispatcher] merged step %r → %s',
                step.step_id,
                current_merged_uri,
            )
        except Exception as merge_error:
            # the step fails and the run goes on without its values; the
            # merged dataset stays as it was before this step
            log.exception(
                '🔀 [step_dispatcher] ❌ merge failed for step %r',
                step.step_id,
            )
            merge_failed_statuses.append(
                step_status.model_copy(
                    update={
                        'status': 'failed',
                        'error_details': (
                            'values could not be added to the dataset: '
                            f'{merge_error}'
                        ),
                    }
                )
            )

    # every status change of this merge pass: the failed merges, and the
    # merged steps with cells_filled for the execution progress page; each
    # branch below writes them into step_statuses in the graph state
    merge_pass_statuses = statuses_with_cells_filled + merge_failed_statuses

    # the rest of this call reads the statuses from state: there, a step
    # whose merge failed is failed, so its dependents are blocked and the
    # finish check counts it as failed; the returns save these statuses
    if merge_failed_statuses:
        state = state.model_copy(
            update={
                'step_statuses': merge_step_statuses(
                    state.step_statuses, merge_failed_statuses
                )
            }
        )

    # ============================================================
    #  DATASET PREVIEW — only for the execution progress page
    # ============================================================
    preview_update: dict = {}
    preview_solantis_idxs = state.preview_solantis_idxs
    preview_columns = state.preview_columns
    # before the first step runs, no preview rows are chosen yet: choose the
    # rows and columns the preview shows for the whole run
    if preview_solantis_idxs is None or preview_columns is None:
        preview_solantis_idxs = choose_preview_rows(
            missing_value_report, MAX_PREVIEW_ROWS
        )
        preview_columns = choose_preview_columns(
            missing_value_report, current_merged_uri
        )
        preview_update = {
            'preview_solantis_idxs': preview_solantis_idxs,
            'preview_columns': preview_columns,
        }
    # before the first step runs, and after this dispatcher run merged a step:
    # add the preview rows, with the values the merged dataset holds now, to
    # the run's events in Redis
    if preview_update or new_merged_ids:
        add_dataset_preview_event(
            state.run_id,
            current_merged_uri,
            preview_solantis_idxs,
            preview_columns,
        )

    # ============================================================
    #  BLOCKED STEPS — steps that depend on a failed step fail too
    # ============================================================
    blocked_statuses = find_blocked_steps(state)
    for blocked_status in blocked_statuses:
        log.warning(
            '🔀 [step_dispatcher] ❌ step %r failed: %s',
            blocked_status.step_id,
            blocked_status.error_details,
        )
    # every step's status as stored in state, e.g.
    # {'step_1': 'completed', 'step_2': 'failed', 'step_3': 'pending'}
    statuses = {
        step_status.step_id: step_status.status
        for step_status in state.step_statuses
    }
    # mark steps that depend on steps that failed as failed too
    statuses.update(
        {
            blocked_status.step_id: 'failed'
            for blocked_status in blocked_statuses
        }
    )

    # ============================================================
    #  BRANCH 1 — every step completed or failed: finish the run
    # ============================================================
    # this branch is entered once every step is completed or failed; all()
    # is also true for a plan with 0 steps, which has no status at all
    all_finished = all(
        status in ('completed', 'failed') for status in statuses.values()
    )
    if all_finished:
        completed_count = sum(
            status == 'completed' for status in statuses.values()
        )
        plan_has_steps = bool(statuses)
        # no step completed: there is nothing to hand back, so the run ends
        # with the first failed step's reason; a plan with 0 steps skips
        # this and finishes with the data unchanged
        if completed_count == 0 and plan_has_steps:
            first_failed = next(
                step_status
                for step_status in state.step_statuses
                if step_status.status == 'failed'
            )
            log.warning(
                '🔀 [step_dispatcher] ❌ no step completed — terminating '
                'subgraph'
            )
            # end the run with an error: the first failed step's reason
            # becomes the run's error
            return Command(
                update={
                    'error': GraphError(
                        error_type='execution_failure',
                        source_node='step_dispatcher',
                        step_id=first_failed.step_id,
                        reason=(
                            first_failed.error_details
                            or 'no error details provided'
                        ),
                    ),
                },
                goto=END,
            )
        # at least one step completed: the merged dataset, holding every
        # completed step's values, becomes the run's result; it is
        # downloaded to /tmp for confidence_scorer + graph_output_handler
        merged_key = s3_uri_to_key(current_merged_uri)
        final_local_path = download_s3_to_tmp(
            # e.g. {user_id}/{run_id}/intermediary/merged_step_5.parquet
            s3_key=merged_key,
            bucket=app_settings.aws_data_bucket,
            # named like its S3 object, e.g. target/merged_step_5.parquet
            local_path=generate_run_tmp_path(
                user_id=state.user_id,
                run_id=state.run_id,
                folder='target',
                file_name=Path(merged_key).name,  # e.g. merged_step_5.parquet
            ),
        )
        log.info(
            '🔀 [step_dispatcher] ✅ %d steps completed, %d failed — final '
            'uri: %s',
            completed_count,
            len(statuses) - completed_count,
            final_local_path,
        )
        # add every step with its final status and cell counts to the run's
        # events in Redis, for the execution progress page
        add_step_statuses_event(state, merge_pass_statuses + blocked_statuses)
        # end the step loop with the merged dataset as the result and
        # terminate the subgraph
        return Command(
            update={
                'result_dataset_uri': final_local_path,
                'merged_dataset_uri': current_merged_uri,
                'merged_step_ids': new_merged_ids,
                'uncommitted_fills': uncommitted_fills,
                # save every step's status as of the end of the run: failed
                # merges and blocked steps as failed, and the merged steps'
                # cells_filled for the execution progress page
                'step_statuses': merge_pass_statuses + blocked_statuses,
                # the dataset preview's rows and columns
                **preview_update,
            },
            goto=END,
        )

    # ============================================================
    #  BRANCH 3 — dispatch every ready step to the notebook scaffolder
    # ============================================================
    # get ready list[Step]
    ready_steps = find_ready_steps(state)
    if not ready_steps:
        # ============================================================
        #  BRANCH 4 — no ready work, but siblings still in_progress:
        #  yield this path via END and let the last sibling finalize
        # ============================================================
        # collect every step still in_progress; the wait branch fires
        # when at least one such step exists
        in_progress = [
            step_status
            for step_status in state.step_statuses
            if step_status.status == 'in_progress'
        ]
        if in_progress:
            log.info(
                "🔀 [step_dispatcher] merged this branch's output; "
                'ending — %d steps still in_progress, siblings will '
                'finalize',
                len(in_progress),
            )
            # add every step with its status and cell counts to the run's
            # events in Redis, for the execution progress page, so a step that
            # finished while others still run shows as done now
            add_step_statuses_event(
                state, merge_pass_statuses + blocked_statuses
            )
            # propagate this branch's merge work to shared state so
            # the sibling's later dispatcher invocation doesn't redo
            # the merges this branch already wrote to S3
            return Command(
                update={
                    'merged_dataset_uri': current_merged_uri,
                    'merged_step_ids': new_merged_ids,
                    'uncommitted_fills': uncommitted_fills,
                    # save failed merges and blocked steps as failed now, so
                    # the state is correct while siblings run, and the merged
                    # steps' cells_filled for the execution progress page
                    'step_statuses': merge_pass_statuses + blocked_statuses,
                    # the dataset preview's rows and columns
                    **preview_update,
                },
                goto=END,
            )
        # truly no work and nothing in flight — keep as a real error
        raise RuntimeError(
            'step_dispatcher invoked with no failed, ready, or fully '
            'completed steps — subgraph would stall here'
        )

    if state.dataset_profile is None:
        log.warning(
            '🔀 [step_dispatcher] ⚠️ dataset_profile is not set — '
            'workers will scaffold notebooks without a dataset profile cell'
        )

    sends: list[Send] = []
    status_updates: list[StepStatus] = []
    for ready_step in ready_steps:
        # every step reads the running merged base as its input;
        # output goes to a deterministic per-step S3 path
        dispatched_step = ready_step.model_copy(
            update={
                'input_dataset_uri': current_merged_uri,
                'output_dataset_uri': (
                    f's3://{app_settings.aws_data_bucket}/'
                    f'{state.user_id}/{state.run_id}/intermediary/'
                    f'{ready_step.step_id}_{state.run_id}.parquet'
                ),
            }
        )

        # initialize worker state with Step definition and the
        # dataset profile propagated from parent state
        worker_state = StepWorkerState(
            step=dispatched_step,
            run_id=state.run_id,
            user_id=state.user_id,
            dataset_profile=state.dataset_profile,
            sources_metadata=state.sources_metadata or [],
        )
        sends.append(Send('notebook_scaffolder', worker_state))

        # flip this step's status to in_progress in step_statuses
        # so a subsequent dispatcher invocation does not re-dispatch it
        status_updates.append(
            StepStatus(step_id=ready_step.step_id, status='in_progress')
        )
        log.info(
            '🔀 [step_dispatcher] dispatching step %r: %s → %s',
            ready_step.step_id,
            dispatched_step.input_dataset_uri,
            dispatched_step.output_dataset_uri,
        )
    # add every step with its status and cell counts to the run's events in
    # Redis, for the execution progress page, with the started steps running
    add_step_statuses_event(
        state, merge_pass_statuses + blocked_statuses + status_updates
    )
    # dispatch all ready steps + flip their statuses to in_progress
    return Command(
        update={
            # this call's status changes: failed merges and blocked steps as
            # failed, the merged steps' cells_filled for the execution
            # progress page, and the steps being started as in_progress
            'step_statuses': merge_pass_statuses
            + blocked_statuses
            + status_updates,
            'merged_dataset_uri': current_merged_uri,
            'merged_step_ids': new_merged_ids,
            'uncommitted_fills': uncommitted_fills,
            # the dataset preview's rows and columns
            **preview_update,
        },
        goto=sends,
    )
