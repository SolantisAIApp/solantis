"""The user's answer to a gate, shared by the API and the graph."""

from typing import Any

from pydantic import BaseModel, ConfigDict


class GateReply(BaseModel):
    """The user's answer to a gate, passed to the graph on resume."""

    model_config = ConfigDict(extra='forbid')

    run_id: str  # the paused run this reply continues
    interrupt_id: str  # HumanGatePayload.interrupt_id of the gate it answers
    values: dict[str, Any]  # the answers, keyed by GateField.id
