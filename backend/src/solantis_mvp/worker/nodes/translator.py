"""Translator node: writes the user-facing version of the plan."""

import json
import logging
import time

from langchain_core.messages import HumanMessage
from pydantic import ValidationError

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.helpers.cost_and_runtime import (
    format_cost,
    measure_node_runtime,
    record_llm_call,
)
from solantis_mvp.worker.helpers.llm_config import get_translator_llm
from solantis_mvp.worker.helpers.plan_review import (
    build_plan_facts,
    replace_source_handles,
)
from solantis_mvp.worker.helpers.prompt_builder import build_prompt_messages
from solantis_mvp.worker.schemas.state import PipelineBuilderState
from solantis_mvp.worker.schemas.user_plan import UserPlanDraft

log = logging.getLogger('solantis.graph')

# the first call plus one retry when the draft fails its checks
MAX_DRAFT_ATTEMPTS = 2


@measure_node_runtime('translator')
def translator(state: PipelineBuilderState) -> dict:
    """Translate the pending plan into the user-facing plan.

    Reads: pending_plan, missing_value_report, sources_metadata
    Writes: user_plan

    Args:
        state: Current PipelineBuilderState.

    Returns:
        A partial state update with the user-facing plan.
    """
    if state.pending_plan is None or state.missing_value_report is None:
        raise ValueError('pending_plan and missing_value_report required')
    plan = state.pending_plan
    sources_metadata = state.sources_metadata or []

    # --- 1. Build the context pieces the LLM gets: the plan facts and the
    # plan
    # the counts, names and reasons per step, column and source that the
    # plan does not state itself
    facts = build_plan_facts(plan, state.missing_value_report, sources_metadata)
    # the plan as JSON, without the dataset paths of its steps, which are
    # system paths with nothing for the user
    plan_json = plan.model_dump_json(
        indent=2,
        exclude={
            'steps': {'__all__': {'input_dataset_uri', 'output_dataset_uri'}}
        },
    )
    # the same plan naming each source as the user knows it, e.g.
    # "supplier_catalog.csv" instead of its handle
    plan_json = replace_source_handles(plan_json, sources_metadata)

    # the prompt versions the settings select, e.g.
    # "v0_translator_plan_review_system"
    system_key = (
        f'v{settings.translator_plan_review_system_prompt_version}'
        '_translator_plan_review_system'
    )
    user_key = (
        f'v{settings.translator_plan_review_user_prompt_version}'
        '_translator_plan_review_user'
    )
    # the LLM input: the system prompt with the task and the rules, and the
    # user prompt with the plan and the plan facts
    messages = build_prompt_messages(
        prompt_ids=[system_key, user_key],
        values_by_prompt={
            user_key: {
                'plan_json': plan_json,
                'plan_facts_json': facts.model_dump_json(indent=2),
            }
        },
    )

    # --- 2. Get the user plan draft from the LLM and check it against the
    # plan facts, with one retry when the check fails
    # native structured output constrains the answer to the UserPlanDraft
    # JSON schema; the raw message is kept for its token usage
    llm = get_translator_llm().with_structured_output(
        UserPlanDraft, method='json_schema', include_raw=True
    )
    for attempt in range(1, MAX_DRAFT_ATTEMPTS + 1):
        call_started = time.monotonic()
        output = llm.invoke(messages)
        call_seconds = time.monotonic() - call_started
        response = output['raw']
        # add the call to the run's cost table and log its duration and
        # tokens
        if response.usage_metadata:
            model = response.response_metadata.get('model_name', '')
            cost = record_llm_call('translator', model, response.usage_metadata)
            log.info(
                '🗣️ [translator] attempt=%d model=%s seconds=%.1f usage=%s '
                'cost=%s',
                attempt,
                model,
                call_seconds,
                json.dumps(response.usage_metadata, default=str, indent=None),
                format_cost(cost),
            )
        # the parsed draft, or the error when the answer did not match the
        # schema
        if output['parsing_error'] is not None:
            raise output['parsing_error']
        draft = output['parsed']

        # the plan facts go in as validation context, so the draft's
        # validator can compare its steps, sources and left-empty columns
        # with them
        try:
            draft = UserPlanDraft.model_validate(
                draft.model_dump(), context={'plan_facts': facts}
            )
            break
        except ValidationError as error:
            # the validator's message lists every problem, e.g.
            # "fill_steps needs exactly one entry for step_1, it has 0."
            problems = ' '.join(
                str(detail['msg']).removeprefix('Value error, ')
                for detail in error.errors()
            )
            if attempt == MAX_DRAFT_ATTEMPTS:
                # the draft is used as it is
                log.warning(
                    '⚠️ [translator] draft still fails its checks after the '
                    'retry: %s',
                    problems,
                )
                break
            # the LLM gets its own answer back with the problems and writes
            # the whole draft again
            messages = [
                *messages,
                response,
                HumanMessage(
                    content=(
                        'Your draft does not match the plan facts. '
                        f'{problems} Write the whole draft again with these '
                        'problems fixed.'
                    )
                ),
            ]

    # TODO: set a notice flag when the draft still fails after the retry,
    # and merge facts and draft into the UserPlan the frontend renders
    return {'user_plan': draft}
