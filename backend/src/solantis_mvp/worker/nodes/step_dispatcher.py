"""Step dispatcher node for the imputation core subgraph.

Folds outputs of newly-completed steps into the running base dataset,
then makes one of three routing decisions:
1. Any step failed — terminate the subgraph with a structured error
2. All steps completed — write the final dataset uri and terminate.
3. Otherwise — resolve input and output dataset uris for every ready
   step, flip their status to in_progress, and dispatch them to the
   templating engineer for execution.
"""

import logging

from langgraph.graph import END
from langgraph.types import Command, Send

from solantis_mvp.helpers.file_storage import (
    download_s3_to_tmp,
    s3_uri_to_key,
)
from solantis_mvp.worker.config import settings as app_settings
from solantis_mvp.worker.helpers.llm_cost import measure_node_runtime
from solantis_mvp.worker.helpers.step_dispatch import (
    find_ready_steps,
    get_status,
    merge_step_output,
)
from solantis_mvp.worker.schemas.state import (
    GraphError,
    ImputationCoreState,
    UncommittedFills,
)
from solantis_mvp.worker.schemas.step_execution import (
    StepStatus,
    StepWorkerState,
)

log = logging.getLogger('solantis.graph')


@measure_node_runtime('step_dispatcher')
def step_dispatcher(state: ImputationCoreState) -> Command:
    """Decide what to do next for the current plan execution.

    Folds outputs of newly-completed steps into the running merged
    base before deciding routing. Each dispatched step has its
    input/output dataset uris resolved and status flipped to
    in_progress.

    Args:
        state: Current ImputationCoreState with plan, step_statuses,
            target_dataset_uri, and run_id populated.

    Returns:
        A LangGraph Command — either terminating the subgraph (with an
        error or the final dataset uri) or dispatching one or more
        ready steps to the templating engineer via Send.
    """
    # ============================================================
    #  MERGE PASS — fold completed step outputs into running base
    # ============================================================
    # sampler / full_run_bootstrapper initialize merged_dataset_uri to
    # target_s3_uri so it is always set by the time the dispatcher runs
    if state.merged_dataset_uri is None:
        raise ValueError(
            'merged_dataset_uri is unset on state — sampler / '
            'full_run_bootstrapper must initialize it'
        )
    current_merged_uri: str = state.merged_dataset_uri

    # without it the merge cannot tell which cells were missing, so every
    # step output would be taken wholesale
    if state.missing_value_report is None:
        raise ValueError(
            'missing_value_report is unset on state — sampler / '
            'full_run_bootstrapper must initialize it'
        )

    # completed steps whose outputs haven't been folded in yet
    unmerged_completed = [
        step
        for step in (state.plan.steps if state.plan else [])
        if get_status(state, step.step_id).status == 'completed'
        and step.step_id not in state.merged_step_ids
    ]
    new_merged_ids: set[str] = set()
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
            current_merged_uri, step_uncommitted = merge_step_output(
                # merge logic args
                base_s3_uri=current_merged_uri,
                step=step,
                step_output_s3_uri=step_status.output_dataset_uri,
                # S3 path construction for the new merged base
                run_id=state.run_id or '',
                user_id=state.user_id or '',
                graph_mode=state.graph_mode,
                bucket=app_settings.aws_data_bucket,
                # defines which cells this step is allowed to fill
                report=state.missing_value_report,
                known_handles=known_handles,
            )
            new_merged_ids.add(step.step_id)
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
            # surfaces via graph_output_handler's error path
            log.exception('merge failed for step %r', step.step_id)
            return Command(
                update={
                    'error': GraphError(
                        error_type='dispatch_failure',
                        source_node='step_dispatcher',
                        step_id=step.step_id,
                        reason=str(merge_error),
                        attempts_made=0,
                    ),
                },
                goto=END,
            )

    # ============================================================
    #  BRANCH 1 — any step failed: terminate with structured error
    # ============================================================
    # TODO: for MVP failed steps end the run; post-MVP (#390) they
    # should route back to the planner for replanning.
    failed_statuses = [
        step_status
        for step_status in state.step_statuses
        if step_status.status == 'failed'
    ]
    if failed_statuses:
        first_failed = failed_statuses[0]
        log.warning(
            '❌ [step_dispatcher] step %r failed — terminating subgraph',
            first_failed.step_id,
        )
        return Command(
            update={
                'error': GraphError(
                    error_type='code_failure',
                    source_node='executor',
                    step_id=first_failed.step_id,
                    reason=(
                        first_failed.error_details
                        or 'no error details provided'
                    ),
                    attempts_made=first_failed.attempts,
                ),
            },
            goto=END,
        )

    # ============================================================
    #  BRANCH 2 — all steps completed: hand back the merged base
    # ============================================================
    # download to /tmp for confidence_scorer + graph_output_handler.
    # TODO: post-MVP (#349) route to quality_controller instead of END.
    all_completed = state.step_statuses and all(
        step_status.status == 'completed' for step_status in state.step_statuses
    )
    if all_completed:
        # confidence_scorer + graph_output_handler read /tmp locally
        final_local_path = download_s3_to_tmp(
            s3_uri_to_key(current_merged_uri),
            app_settings.aws_data_bucket,
        )
        log.info(
            '🏁 [step_dispatcher] all steps completed — final uri: %s',
            final_local_path,
        )
        return Command(
            update={
                'imputed_dataset_uri': final_local_path,
                'merged_dataset_uri': current_merged_uri,
                'merged_step_ids': new_merged_ids,
                'uncommitted_fills': uncommitted_fills,
            },
            goto=END,
        )

    # ============================================================
    #  BRANCH 3 — dispatch every ready step to templating engineer
    # ============================================================
    if state.run_id is None or state.user_id is None:
        raise ValueError(
            'run_id and user_id must be set on state — cannot dispatch steps'
        )

    # get ready list[ImputationStep]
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
                "⏳ [step_dispatcher] merged this branch's output; "
                'ending — %d steps still in_progress, siblings will '
                'finalize',
                len(in_progress),
            )
            # propagate this branch's merge work to shared state so
            # the sibling's later dispatcher invocation doesn't redo
            # the merges this branch already wrote to S3
            return Command(
                update={
                    'merged_dataset_uri': current_merged_uri,
                    'merged_step_ids': new_merged_ids,
                    'uncommitted_fills': uncommitted_fills,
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
            '⚠️  [step_dispatcher] dataset_profile is not set — '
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
                    f'{state.user_id}/{state.run_id}/{state.graph_mode}/'
                    f'intermediary/'
                    f'{ready_step.step_id}_{state.run_id}.parquet'
                ),
            }
        )

        # full mode reuse/adapt: look up the prior sample-run notebook
        # by step_id; new steps and sample mode get None
        sample_notebook_uri = (
            state.sample_notebooks.get(ready_step.step_id)
            if state.sample_notebooks
            and getattr(ready_step, 'reuse_status', None) in ('reuse', 'adapt')
            else None
        )

        # initialize worker state with ImputationStep definition and the
        # dataset profile propagated from parent state
        worker_state = StepWorkerState(
            step=dispatched_step,
            run_id=state.run_id,
            user_id=state.user_id,
            graph_mode=state.graph_mode,
            dataset_profile=state.dataset_profile,
            sources_metadata=state.sources_metadata or [],
            sample_notebook_uri=sample_notebook_uri,
        )

        # full-mode reuse → executor populates the notebook with full
        # dataset values and runs it; everything else → templating_engineer
        reuse_status = getattr(dispatched_step, 'reuse_status', None)
        target_node = (
            'executor'
            if state.graph_mode == 'full' and reuse_status == 'reuse'
            else 'templating_engineer'
        )
        sends.append(Send(target_node, worker_state))

        # flip this step's status to in_progress in step_statuses
        # so a subsequent dispatcher invocation does not re-dispatch it
        status_updates.append(
            StepStatus(step_id=ready_step.step_id, status='in_progress')
        )
        log.info(
            '🚀 [step_dispatcher] dispatching step %r: %s → %s',
            ready_step.step_id,
            dispatched_step.input_dataset_uri,
            dispatched_step.output_dataset_uri,
        )
    # dispatch all ready steps + flip their statuses to in_progress
    return Command(
        update={
            'step_statuses': status_updates,
            'merged_dataset_uri': current_merged_uri,
            'merged_step_ids': new_merged_ids,
            'uncommitted_fills': uncommitted_fills,
        },
        goto=sends,
    )
