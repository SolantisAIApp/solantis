"""What the graph checks in the values of the user's answer to a gate."""

from typing import Literal

from pydantic import BaseModel


class ReviewAnswer(BaseModel):
    """The values of a reply to a gate that asks for a review_decision."""

    decision: Literal['approve', 'revise']
