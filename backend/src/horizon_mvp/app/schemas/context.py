from langchain_core.tools import BaseTool
from pydantic import BaseModel


class ContextSchema(BaseModel):
    """Context to pass to nodes."""

    missing_value_markers: list[str]
    tools: list[BaseTool]
