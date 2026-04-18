from pydantic import BaseModel


class ContextSchema(BaseModel):
    """Context to pass to nodes."""

    missing_value_markers: list[str]
