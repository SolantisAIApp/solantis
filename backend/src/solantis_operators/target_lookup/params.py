"""What a target_lookup step declares: the key that determines a value."""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class TargetDedupRule(BaseModel):
    """How to choose when rows with the same key disagree on a value.

    Rows with the same key should all hold the same value. When they
    do not, each differing value is a candidate, and this rule says
    which one fills the missing cells.

    For example, a product was renamed part way through, so its lines
    carry two names. Strategy 'most_recent' with order_by_column
    'order_date' fills with the newer one.
    """

    strategy: Literal[
        'majority_vote', 'most_recent', 'take_first', 'flag_for_review'
    ] = Field(
        description=(
            'Which of the competing values is used for the fill. '
            "'majority_vote' takes the value that most rows with that "
            "key hold. 'most_recent' takes the value from the row whose "
            "order_by_column is latest. 'take_first' takes the value "
            "from the first of those rows. 'flag_for_review' hands the "
            'choice to the user at plan review, and is the right option '
            'when none of the others is certain to select the correct '
            'value.'
        )
    )
    order_by_column: Optional[str] = Field(
        default=None,
        description=(
            'The target column that puts those rows in order for '
            "'most_recent', usually a date, timestamp or version "
            'column. Leave empty for the other strategies.'
        ),
    )
    rationale: str = Field(
        description=(
            'Why this strategy fits these values, in one or two '
            'sentences. Most important for flag_for_review, where it is '
            'shown at plan review and should say what disagrees and why '
            'a person has to choose. Required for all strategies.'
        )
    )


class TargetLookupParams(BaseModel):
    """A step that fills a column using a relationship in the target.

    One or more columns can determine the column with missing
    values. Rows that share the same values in those columns also
    share the same value in the column being filled. Those columns
    are the key columns, and the column they determine is the value
    column. A missing value is copied from the rows carrying the same
    key.

    For example, an orders target repeats product_id on every line and
    product_name is missing on some of them. With key_columns
    ['product_id'] and value_column 'product_name', each missing name
    is copied from the other lines carrying that product_id.
    """

    operator: Literal['target_lookup'] = 'target_lookup'
    key_columns: list[str] = Field(
        min_length=1,
        description=(
            'The columns that determine the value. There can be one or more of '
            'them. Rows holding the same value in every key column '
            'must hold the same value in value_column. For example, '
            'zip is the key column when zip determines state, because '
            'rows with the same zip have the same state. Two key '
            'columns are needed when neither alone decides the value, '
            'for example country and product_type together determining '
            'a vat_rate.'
        ),
    )
    value_column: str = Field(
        description=(
            'The column the key determines, which is the column being '
            'filled. A row missing it takes the value held by the rows '
            'with the same key. It must be one of the target columns of '
            'this step.'
        )
    )
    conflict_resolution: Optional[TargetDedupRule] = Field(
        default=None,
        description=(
            'How to choose when rows with the same key hold different '
            'values. For example when a product was renamed and both '
            'names appear, the name with the most recent order '
            'date is taken. Leave it empty when each key maps to one '
            'value throughout, which is the usual case.'
        ),
    )
