# mypy: ignore-errors
# ruff: noqa
# Reference-only — see worker/_legacy/README.md. Do not import.
"""Executor node - executes tool calls using ToolNode."""

from langgraph.prebuilt import ToolNode  # use convenience class for V0
from langgraph.runtime import Runtime

from solantis_mvp.worker.schemas.context import ContextSchema
from solantis_mvp.worker.schemas.state import GraphState


def executor(state: GraphState, *, runtime: Runtime[ContextSchema]) -> dict:
    """Execute tool calls from planner node using ToolNode.

    Wraps LangGraph's ToolNode to work with runtime context tools.
    Currently only executes python_repl tool tool calls.
    """
    # Get python_repl tool from context
    tools = [t for t in runtime.context.tools if t.name == 'python_repl']

    # Create ToolNode with filtered tools
    tool_node = ToolNode(tools)

    # when this node is invoked, it will automatically:
    # - extract tool_calls from last AIMessage
    # - execute each tool call
    # - return ToolMessages with the results of the tool calls, and append them
    # to the `messages` in the state
    return tool_node.invoke(state)
