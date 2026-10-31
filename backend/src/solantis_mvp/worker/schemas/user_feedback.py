"""The requirements in a user's feedback and how Solantis judges them."""

from typing import Literal, Optional

from pydantic import BaseModel, Field, model_validator


class RequirementItem(BaseModel):
    """One requirement from the user's feedback and your judgment of it."""

    kind: Literal['constraint', 'fact', 'check'] = Field(
        description='The kind of requirement, "constraint", "fact" or "check".'
    )
    requirement: str = Field(
        max_length=300,
        description='The requirement in one plain sentence of at most 200 '
        'characters that names the columns, files and rows it applies to '
        'and what the user wants for them. Write only what the user asked '
        'for, and add no way of doing it the user did not ask for. For '
        'example, the user writes "the prices look off, the catalog has old '
        'prices" and the requirement is "The prices in `catalog_price_usd` '
        'of `supplier_catalog.csv` are outdated.", not "Replace '
        '`supplier_catalog.csv` with a newer catalog."',
    )
    usable: bool = Field(
        description='True when Solantis can use the requirement in this run, '
        'false when it cannot.'
    )
    unusable_and_user_can_fix: bool = Field(
        description='True only when Solantis cannot use the requirement and '
        'the user can make it usable, e.g. by adding a file Solantis can '
        'read or by clarifying the requirement. False in every other case.'
    )
    not_usable_reason: Optional[str] = Field(
        default=None,
        max_length=450,
        description='Write this only when usable is false. Otherwise leave it '
        'out. Write it both when the user can make the requirement usable '
        'and when the user cannot. It is addressed to the user, who reads it '
        'on the plan review page. In at most 300 characters, '
        'say why Solantis cannot use the requirement and, when the user can '
        'make it usable, what the user can do. For example, when the user '
        'can make it usable, "Solantis cannot connect to company systems '
        'like an ERP. Adding an export of the supplier codes as a CSV lets '
        'it use them." When the user cannot, "Solantis only fills empty '
        'cells and keeps every row as it is, so it cannot remove duplicate '
        'rows."',
    )
    notes_for_planner: Optional[str] = Field(
        default=None,
        max_length=600,
        description='Write this only when usable is true. Otherwise leave it '
        'out. It is addressed to the planner, who changes the plan to meet '
        'the user requirement. Write what you observed first, then the '
        'change you suggest based on your observations, as guidance the '
        'planner may follow, in at most 400 characters. For example, the '
        'user writes "Take the cities from this list instead of searching '
        'each airport, https://example.com/airports", and you write "The '
        'page the user linked lists the city of all 120 airports missing '
        '`city`, by IATA code. Step 2 fills `city` with a web lookup, and '
        'step 4 waits for step 2. To meet this user requirement, I would '
        'fill `city` from this page in step 2, which also affects step 4."',
    )

    @model_validator(mode='after')
    def _check_fields_match_usable(self) -> 'RequirementItem':
        """Check that the fields written for the planner or the user match
        whether Solantis can use the requirement.

        Returns:
            The item, when a usable requirement has notes for the planner,
            no reason for the user and unusable_and_user_can_fix false, and
            one that is not usable has a reason for the user and no notes.

        Raises:
            ValueError: Naming what to change, e.g. "This requirement is not
                usable, so write its not_usable_reason."
        """
        # a usable requirement has no reason for the user
        if self.usable and self.not_usable_reason:
            raise ValueError(
                'This requirement is usable, so leave out not_usable_reason.'
            )
        # a usable requirement has nothing for the user to fix
        if self.usable and self.unusable_and_user_can_fix:
            raise ValueError(
                'This requirement is usable, so set unusable_and_user_can_fix '
                'to false.'
            )
        # a usable requirement has guidance for the planner
        if self.usable and not self.notes_for_planner:
            raise ValueError(
                'This requirement is usable, so write its notes_for_planner.'
            )
        # a requirement Solantis cannot use tells the user why, or the user
        # would see it without an explanation
        if not self.usable and not self.not_usable_reason:
            raise ValueError(
                'This requirement is not usable, so write its '
                'not_usable_reason.'
            )
        # a requirement Solantis cannot use needs no guidance for the planner
        if not self.usable and self.notes_for_planner:
            raise ValueError(
                'This requirement is not usable, so leave out '
                'notes_for_planner.'
            )
        return self


class RequirementsReport(BaseModel):
    """Your evaluation of the user's feedback, with one item per
    requirement in it."""

    items: list[RequirementItem] = Field(
        description="A requirement is one statement in the user's feedback "
        'that should shape the plan, a change the user wants, information '
        'about the data, or a check the output must pass. One item per '
        "requirement, in the order they appear in the user's feedback. A "
        'sentence that holds several requirements gives several items.'
    )


# never shown to the subagent; code builds it from a RequirementItem once
# the report arrives
class UserRequirement(RequirementItem):
    """A requirement with the id code gives it, e.g. "user_req_1", which the
    planner agent, the translator and the plan review page refer to it by."""

    item_id: str
