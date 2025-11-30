from langchain_core.messages import AIMessage, SystemMessage
from langgraph.runtime import Runtime

from horizon_mvp.app.schemas.context import ContextSchema
from horizon_mvp.app.schemas.state import GraphState


def planner(state: GraphState, *, runtime: Runtime[ContextSchema]) -> dict:
    """
    Planner node V0 - basic integration test

    Receives:
    - messages from state (currently empty list)
    - system prompt from context

    Returns:
    - system prompt and messages for testing
    """
    messages = state.messages
    system_prompt = runtime.context.planner_system_prompt
    tools = runtime.context.tools
    # Build tool info string
    if tools:
        tool_names = [tool.name for tool in tools]
        tools_info = f'Available tools: {", ".join(tool_names)}'
    else:
        tools_info = 'No tools available'

    # read raw_state to verify integration; remove later on, this node doesn't
    # need to access raw_state in V0
    if state.raw_state:
        n_rows = state.raw_state.missing_value_report.n_rows
        n_cols = state.raw_state.missing_value_report.n_cols
        msg = (
            # length should be 0
            f'Planner V0: Found {len(messages)} existing messages. '
            f'Accessed raw_state with {n_rows} rows × {n_cols} cols for target dataset.'  # noqa: E501
            f'{tools_info}'  # print tool names
        )
    else:
        msg = (
            f'Planner V0 test: Found {len(messages)} existing messages. '
            'No raw_state.'
            f'{tools_info}'
        )
    # return both system prompt string and messages list
    return {
        'messages': [
            # return the system prompt to validate it is passed correctly
            SystemMessage(content=system_prompt),
            AIMessage(content=msg),  # return test message
        ]
    }
