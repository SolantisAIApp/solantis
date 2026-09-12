"""What a source_join step declares: its joins and its conflict policy."""

from typing import Literal, Optional

from pydantic import BaseModel, Field


class JoinSpec(BaseModel):
    """One join that puts the columns of a source beside target rows.

    A join matches the rows of two tables on key columns. The left
    table is the one already loaded in this step, and the right table
    is the source being added to it. Every row of the left table is
    kept, whether or not its key finds a match.

    For example, a join with left_table 'target', right_table
    'departments' and department_id on both sides puts the columns of
    each department beside the target rows that reference it.
    """

    left_table: str = Field(
        description=(
            "The table being joined onto. Use 'target' for the target "
            'dataset, or the handle of a source that an earlier join in '
            'this step already added. Handles are the ones list_sources '
            'reports.'
        )
    )
    left_table_join_columns: list[str] = Field(
        min_length=1,
        description=(
            'The key columns on the left table. When a key spans '
            'several columns, list them so that each position matches '
            'the same position in right_table_join_columns. For a join '
            "on city and year, ['city', 'year'] here pairs with "
            "['city_name', 'fiscal_year'] there, matching city to "
            'city_name and year to fiscal_year.'
        ),
    )
    right_table: str = Field(
        description=(
            'The handle of the source being joined in, as reported by '
            'list_sources. Never the target dataset, because joining '
            'the target onto itself multiplies its rows instead of '
            'filling them.'
        )
    )
    right_table_join_columns: list[str] = Field(
        min_length=1,
        description=(
            'The key columns on the source, listed so that each '
            'position matches the same position in '
            'left_table_join_columns.'
        ),
    )


class JoinCollisionPolicy(BaseModel):
    """How to choose when a cell ends up with several candidate values.

    Several candidates arise when a join matches more than one source
    row, or when several sources supply the same target column.

    For example, when two rows of a price list share a product key and
    disagree on the price, strategy 'most_recent' with order_by_column
    'valid_from' takes the price from the later row.
    """

    strategy: Literal[
        'take_first', 'most_recent', 'most_frequent', 'flag_for_review'
    ] = Field(
        description=(
            "How the winner is picked. 'take_first' keeps whichever "
            "candidate the source lists first. 'most_recent' keeps the "
            'candidate whose order_by_column is latest. '
            "'most_frequent' keeps the value that the most candidates "
            "agree on. 'flag_for_review' hands the choice to the user "
            'at plan review, and is the right option when none of the '
            'other strategies is certain to select the correct value.'
        )
    )
    order_by_column: Optional[str] = Field(
        default=None,
        description=(
            'The source column that puts candidates in order for '
            "'most_recent', usually a date, timestamp or version "
            'column. Leave empty for the other strategies.'
        ),
    )
    rationale: str = Field(
        description=(
            'Why this strategy fits these candidates, in one or two '
            'sentences. Most important for flag_for_review, where it is '
            'shown at plan review and should say what disagrees and why '
            'a person has to choose. Required for all strategies.'
        )
    )


class SourceJoinParams(BaseModel):
    """A step that joins uploaded sources and copies their values in.

    Use it when the missing values already exist in a source whose
    rows can be matched to target rows on shared key columns. Several
    joins run in sequence when a source is only reachable through
    another one.

    For example, a target with a missing country column holds
    customer_id, the customers source maps customer_id to address_id,
    and the addresses source holds the country. Two joins bring the
    country beside each target row, and value_columns then fills it
    from 'addresses.country'.
    """

    operator: Literal['source_join'] = 'source_join'
    joins: list[JoinSpec] = Field(
        min_length=1,
        description=(
            'The joins to run, in order. Each join adds the columns of its '
            'source to every row, and later joins can use those columns as '
            'keys. For example, the target table holds customer_id, the '
            'customers table maps customer_id to address_id, and the '
            'addresses table maps address_id to country. Join customers '
            'onto the target on customer_id so every row gains an '
            'address_id, then join addresses onto customers on address_id '
            'so every row gains a country.'
        ),
    )
    value_columns: dict[str, list[str]] = Field(
        description=(
            'The source columns that hold the values to copy into each '
            'target column. Each key is a target column to fill, and its '
            'list says where the value comes from, written as '
            "'<handle>.<column>' with the handle of a table one of the "
            "joins added. For example, {'country': ['addresses.country']} "
            'fills country from the country column of the addresses table. '
            'List more than one when several sources hold the same value, '
            "such as {'country': ['addresses.country', "
            "'legacy_crm.country']}, and set conflict_resolution to say "
            'which wins.'
        )
    )
    conflict_resolution: Optional[JoinCollisionPolicy] = Field(
        default=None,
        description=(
            'How to choose when a target cell ends up with more than '
            'one candidate value. Leave empty when every row can match '
            'at most one candidate.'
        ),
    )
