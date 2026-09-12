"""What a target_inference step declares: its features and its floor."""

from typing import Literal

from pydantic import BaseModel, Field

# fewest rows holding a value before a group can be judged; the
# operator applies it and the field descriptions quote it
MIN_SUPPORT_ROWS = 3


class TargetInferenceParams(BaseModel):
    """A step that fills a column from rows that look alike in the target.

    The only choice is the feature columns. Rows with the same values
    in all feature columns form a group, and a missing cell is filled
    with the value most rows of its group hold. Each group is judged on
    its own. A group whose rows mostly agree fills its missing cells,
    and the share that agree is the confidence. A group whose rows
    disagree, or that has too few rows with a value, fills nothing.

    Choose the features by looking at rows where both the features and
    the value are present. Good features split those rows into groups
    that each point to one value. If most groups hold mixed values the
    features do not predict the value and the step will fill little.
    Use target_lookup instead when the features fix the value exactly,
    with no disagreement at all.

    For example, with feature_columns ['country', 'product_type'], 50
    rows of the ('DE', 'book') group hold a vat_rate and 47 of them
    hold 7, so the group's missing cells are filled with 7 at 0.94.
    Only 2 rows of the ('FR', 'book') group hold a vat_rate, too few
    to judge, so its missing cells stay empty.
    """

    operator: Literal['target_inference'] = 'target_inference'
    feature_columns: list[str] = Field(
        min_length=1,
        description=(
            'The columns whose values together predict the value being '
            'filled. Rows agreeing on all of them form one group. Pick '
            'columns that make the rows of a group agree on the value, '
            'checked on the rows where both are present. Too few columns '
            'leave groups with mixed values. Too many leave groups too '
            f'small to judge, and a group needs at least '
            f'{MIN_SUPPORT_ROWS} rows holding a value. For example, country '
            'and product_type together predict a vat_rate, while country '
            'alone leaves several rates in one group.'
        ),
    )
    min_confidence: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description=(
            'The share of a group that has to agree before it fills, '
            'counted among its rows that hold a value. With 47 of 50 rows '
            'holding a vat_rate of 7 the share is 0.94, which is also the '
            'confidence reported for those fills. A group under the floor '
            'fills nothing. Keep the default unless the task gives a clear '
            'reason to move it.'
        ),
    )
