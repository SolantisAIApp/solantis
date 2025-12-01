from langchain_core.messages import SystemMessage
from langgraph.runtime import Runtime

from horizon_mvp.app.helpers.llm_config import get_planner_llm
from horizon_mvp.app.schemas.context import ContextSchema
from horizon_mvp.app.schemas.state import GraphState

# initialize the configured LLM without tools as module level variable
_planner_llm = get_planner_llm()  # GPT-5.1


def planner(state: GraphState, *, runtime: Runtime[ContextSchema]) -> dict:
    """
    Planner node V0 - basic integration test

    Receives:
    - messages from state (currently empty list)
    - system prompt from context

    Returns:
    - system prompt and messages for testing
    """
    messages = state.messages  # access messages from state
    system_prompt = runtime.context.planner_system_prompt
    tools = runtime.context.tools  # get list of all tools from context

    # bind the sandboxed repl tool to the planner LLM
    planner_tools = [tool for tool in tools if tool.name == 'python_repl']

    # bind planner tools to the planner LLM
    llm_with_tools = _planner_llm.bind_tools(planner_tools)

    # pass the system message and the messages from state to the LLM
    msgs = [SystemMessage(content=system_prompt), *messages]

    # invoke the LLM with tools with the messages from state
    response = llm_with_tools.invoke(msgs)

    # append a new message to state with the tool call or LLM response
    return {'messages': [response]}
