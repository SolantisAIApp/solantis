from langchain_core.messages import BaseMessage
from langgraph.runtime import Runtime

from horizon_mvp.worker.helpers.templates import PROMPT_TEMPLATES
from horizon_mvp.worker.schemas.context import ContextSchema
from horizon_mvp.worker.schemas.state import GraphState, WorkflowState


def _build_prompt_values(state: GraphState, prompt_id: str) -> dict:
    """Build values dict for a specific prompt_id from state."""

    # no values needed for system prompt
    if prompt_id == 'planner_v0_system':
        return {}

    # planner user prompt needs file paths populated from state
    if prompt_id == 'planner_v0_user':
        if state.raw_state is None:
            raise ValueError('raw_state required for planner V0 user prompt')
        if state.workflow_state is None:
            raise ValueError(
                'workflow_state required for planner V0 user prompt'
            )
        sources = state.raw_state.sources_metadata
        if not sources:
            raise ValueError(
                'sources_metadata required for planner V0 user prompt'
            )
        if state.workflow_state.working_target_uri is None:
            raise ValueError(
                'working_target_uri required for planner V0 user prompt'
            )

        # build handle → path mapping for provenance annotation
        source_list_lines = []
        for src in state.raw_state.sources_metadata:
            source_list_lines.append(f'- "{src.source_handle}" → {src.uri}')
        source_list = '\n'.join(source_list_lines)

        return {
            'target_path': state.raw_state.local_target_uri,
            'source_path': state.raw_state.sources_metadata[0].uri,
            'source_list': source_list,
            'output_path': state.workflow_state.working_target_uri,
        }

    # if the prompt_id is not found, raise an error
    raise ValueError(f'Unknown prompt_id: {prompt_id}')


def prompt_builder(
    state: GraphState, *, runtime: Runtime[ContextSchema]
) -> dict:
    """
    Node function:
    Constructs prompts dynamically by associating prompt templates with values
    from state by prompt_id and returns prompts as messages.
    """

    if state.workflow_state is None:
        raise ValueError('workflow_state required for prompt_builder')

    prompt_ids = state.workflow_state.prompt_ids

    # if there are no prompt_ids in state, return {}
    if not prompt_ids:
        return {}

    # instantiate a list to add messages to
    messages: list[BaseMessage] = []

    # loop through all prompt_ids in state, this can be one or more, if both
    # system and user prompts are present for one LLM invocation
    for prompt_id in prompt_ids:
        # get the template by prompt_id from map
        template = PROMPT_TEMPLATES.get(prompt_id)
        if template is None:
            raise ValueError(f'Unknown prompt_id: {prompt_id}')

        # for each prompt_id get values to insert into the template from state
        values = _build_prompt_values(state, prompt_id)

        # format the prompt template with the values and add to messages
        # render the template into a LangChain Message object, substituting
        # the placeholders with values from state
        messages.extend(
            # returns a list of Message objects
            template.format_messages(**values)
        )

    # create new WorkflowState with cleared prompt_ids for next node run
    updated_workflow_state = WorkflowState(
        prompt_ids=[],
        working_target_uri=state.workflow_state.working_target_uri,
    )

    return {
        'messages': messages,
        'workflow_state': updated_workflow_state,
    }
