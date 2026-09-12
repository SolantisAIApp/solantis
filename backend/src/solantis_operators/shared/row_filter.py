"""Conditions that narrow which target rows a recovery step fills."""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class RowCondition(BaseModel):
    """One test on one column that narrows which rows a step fills.

    By default a step fills every row where the column it targets is
    missing. Add conditions when only part of those rows should be
    filled. A row stays in scope only when it passes all conditions in
    the filter, so conditions combine with AND, never OR.

    Because of this, two conditions that pin the same column to
    different values match no rows at all: country equals 'DE' in one
    condition and country equals 'FR' in another excludes every row.
    To accept alternatives, put them in one condition with is_one_of.
    For example, to fill only rows from Germany or France, write one
    condition with column 'country', comparison 'is_one_of' and value
    ['DE', 'FR'].
    """

    column: str = Field(
        description=(
            'The column this condition tests. Choose the column that '
            'separates the rows to fill from the rest. For example, a '
            'fill that only applies to business accounts is scoped by an '
            'account_type column, and one that only applies to recent records '
            'is scoped by an order_date column. Any column of the dataset '
            'works except the one this step fills.'
        )
    )
    comparison: Literal[
        'equals',
        'not_equals',
        'is_one_of',
        'is_not_one_of',
        'is_missing',
        'is_present',
        'greater_than',
        'less_than',
        'greater_or_equal',
        'less_or_equal',
    ] = Field(
        description=(
            'How the column is tested against the value field. equals and '
            'not_equals match one exact value. is_one_of and is_not_one_of '
            'match any value in a list. greater_than, less_than, '
            'greater_or_equal and less_or_equal order numbers or ISO dates, '
            'for example greater_or_equal on order_date with value '
            "'2025-01-01' keeps records dated 2025 or later. is_missing and "
            'is_present test whether the cell has a value and take no value.'
        )
    )
    value: Optional[str | int | float | bool | list[str | int | float]] = Field(
        default=None,
        description=(
            'What the column is compared against. Single values suit '
            'equals, not_equals and the greater and less comparisons, '
            "for example 500 for greater_than or 'business' for "
            'equals. Lists suit is_one_of and is_not_one_of. Leave it '
            'empty for is_missing and is_present. Give dates as ISO '
            "strings, for example '2025-01-31'."
        ),
    )
