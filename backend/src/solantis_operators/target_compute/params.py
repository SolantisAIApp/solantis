"""What a target_compute step declares: the calculation to apply."""

from typing import Literal

from pydantic import BaseModel, Field


class TargetComputeParams(BaseModel):
    """A step that calculates a missing value from the same row.

    The value follows from other columns of the row through a fixed
    calculation, so nothing outside that row is needed. A row is
    filled only when every column the calculation reads holds a value
    in that row.

    For example, an order line holds quantity and unit_price and is
    missing subtotal. With formula 'quantity * unit_price', each
    missing subtotal is calculated from its own row.
    """

    operator: Literal['target_compute'] = 'target_compute'
    formula: str = Field(
        description=(
            'The calculation that produces the value, written as an '
            'expression over target columns, for example '
            "'quantity * unit_price' or '(subtotal + shipping) * "
            "tax_rate'. Name the columns exactly as they appear in the "
            'dataset. On the rows where the column being filled is not '
            'missing, the formula has to produce the value that is '
            'already there.'
        )
    )
