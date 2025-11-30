from langchain_core.tools import BaseTool
from pydantic import BaseModel


class ContextSchema(BaseModel):
    """Context to pass to nodes."""

    missing_value_markers: list[str]
    # planner system prompt for V0 - this will be removed in V1
    planner_system_prompt: str  # required for V0, will be removed in V1
    tools: list[BaseTool]
