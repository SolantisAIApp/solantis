"""The user-facing plan and result summary, and the facts code computes for
them."""

from typing import Annotated, Literal, Optional, Union

from pydantic import (
    BaseModel,
    Field,
    PlainSerializer,
    ValidationInfo,
    model_validator,
)

from solantis_mvp.worker.constants import UncommittedReason
from solantis_mvp.worker.schemas.plan import Cause, WebLimit

# the longest step title the draft check accepts; the field description asks
# for at most 70, and a slightly longer title still wraps to about 3 lines on
# a phone, which is not worth a whole rewrite
MAX_STEP_TITLE_CHARS = 85
# the left-empty groups the user reads at a glance
MAX_LEFT_EMPTY_GROUPS = 5

# ---------------------------------------------------------------------------
# Plan facts
# ---------------------------------------------------------------------------


class NotFilledCause(BaseModel):
    """Missing values of one column that stay empty for one cause."""

    cause: Cause
    count: int


class StepColumnFacts(BaseModel):
    """One column a step fills."""

    column: str
    # values of the column still missing when this step runs
    missing_before: int
    # values of the column this step fills
    filled: int
    # values of the column still missing after this step
    missing_after: int
    # why the values of this column that the step leaves empty stay empty,
    # as a list of causes with their cell counts, most cells first
    not_filled_causes: list[NotFilledCause]
    # True when the counts are estimates, from a web lookup tested on a
    # sample or from values another step fills
    estimated: bool


class StepFacts(BaseModel):
    """One step of the plan, numbered in plan order."""

    step_id: str
    step_number: int
    # step numbers this step runs after, from its depends_on; [] for every
    # step that waits for none
    waits_for_steps: list[int]
    columns_filled: list[StepColumnFacts]
    # True when missing_after is above 0 for one of its columns
    leaves_values_empty: bool


class ColumnFacts(BaseModel):
    """One column with missing values, over the whole plan."""

    column: str
    missing: int
    filled: int
    left_empty: int


class LeftEmptyFacts(BaseModel):
    """The values of one column that stay empty, and why."""

    column: str
    count: int
    # the last step that fills the column, None when no step fills it
    from_step: Optional[str]
    # why the rest of this column stays empty when steps fill part of it,
    # as a list of causes with their cell counts, most cells first
    partial_fill_causes: list[NotFilledCause]
    # why no step fills this column at all, one sentence for the user
    column_not_filled_reason: Optional[str]


class SourceFacts(BaseModel):
    """One place values come from, used by the plan or not."""

    # the name the frontend shows for the source, e.g. "supplier_catalog.csv",
    # "your target dataset" or "the web"
    source_name: str
    kind: Literal['target', 'file', 'web']
    used: bool
    used_by_steps: list[int]
    # the profiler's description of an uploaded file
    description: Optional[str]


class PlanFacts(BaseModel):
    """Every number and name the plan review page needs, from the plan."""

    missing_total: int
    filled_total: int
    left_empty_total: int
    columns: list[ColumnFacts]
    steps: list[StepFacts]
    left_empty: list[LeftEmptyFacts]
    sources: list[SourceFacts]


# ---------------------------------------------------------------------------
# User plan draft
# ---------------------------------------------------------------------------


class StepDraft(BaseModel):
    """The text of one fill step in the user-facing plan."""

    # matches the draft to the plan's step and its facts
    step_id: str = Field(
        description=(
            'The step_id from the steps list in the plan facts, copied exactly.'
        )
    )
    # the one line shown for the step before the user expands it
    step_title: str = Field(
        description=(
            'A one-line title for the step. It stands on its own, since the '
            "user reads it before the step's details. Start with what the "
            'step does, as "copy", "match", "calculate" or "look up", then '
            'name the columns it fills and how its rows are matched. Never '
            'more than 70 characters, and fewer is better when the title '
            'holds all the above. Name no counts. For example, "Match '
            '`patients.csv` on `patient_id` to fill `birth_date`" or "Look '
            'up each airport\'s `city` on the web by its `iata_code`".'
        )
    )
    # the Rows filled field of the step details, shown only when set
    rows_filled: Optional[str] = Field(
        default=None,
        description=(
            'Write this only when `leaves_values_empty` is true for the step '
            'in the steps list of the plan facts. Otherwise leave it out.\n\n'
            'Tell the user which rows the step fills and why the other rows '
            "stay empty after the step. The step's `columns_filled` entries "
            'in the plan facts hold what you need per column: `filled` is '
            'how many values the step fills, `missing_after` is how many '
            'stay empty after the step, and `not_filled_causes` lists why, '
            'one cause per entry with its cell count, the cause with the '
            'most cells first. Decide which causes to name based on their '
            'cell counts, focusing on what explains most of the empty '
            'values.\n\n'
            'Write two sentences. The first says which rows the step fills. '
            'The second says why the other values stay empty.\n\n'
            'For example, "I\'ll fill the 5 rows that have a price and a '
            'quantity. The other 84 market values have no price to calculate '
            'from."'
        ),
    )
    # the Step rule field of the step details
    step_rule: str = Field(
        description=(
            'Tells the user why the step works. Every step rests on a rule, '
            "a fact that holds across the rows of the user's data, or "
            "between the user's data and an external source.\n\n"
            "The step's `rule` field in the plan holds this rule, written "
            'for the engineer. Its `target_observations` and '
            '`source_observations` fields hold what the planner saw in the '
            'data that confirms the rule.\n\n'
            'Write two clear sentences the user understands. The first '
            'states the rule, starting from the real-world fact behind it '
            'and naming the columns and files it holds for. The second says '
            'what the planner saw that confirms it. Leave out implementation '
            'details.\n\n'
            'For example, "Each zip code belongs to one state. The 40 other '
            'listings with zip code 10001 all say NY."'
        )
    )
    # the Step strategy field of the step details
    step_strategy: str = Field(
        description=(
            "Tells the user what the step does to fill the values. The step's "
            '`retrieval_procedure` field in the plan holds it. For a web '
            "lookup, the step's `web_lookup_spec` field adds the search "
            'query or page and what is read from the results, so read both.'
            '\n\n'
            'Write one sentence with the strategy verb, "copy", "match", '
            '"calculate" or "look up". Add a second sentence only for a '
            'detail the user would ask about. When the `retrieval_procedure` '
            'says how the written value is formatted, state that only when '
            'it is not obvious. Never state what is obvious to the user. '
            "Examples of what's obvious are that only empty cells get filled "
            'and that values are formatted to match the format of the '
            "column's existing values. "
            "Leave out the engineer's mechanics, such as for example details "
            'on what join to perform. Tell the user simply '
            'where the values come from and how they get filled into their '
            'dataset.\n\n'
            'For example, "I\'ll match `sku` to `item_code` and copy '
            '`catalog_price_usd` into `unit_price_usd` and `stock_count` '
            'into `qty_on_hand`." or "I\'ll search the web for '
            '`{company_name} headquarters city` and write the city name '
            'only, without the state or country, to match the other rows in '
            'the column."'
        )
    )
    # the Waits for field of the step details, shown only when set
    waits_for: Optional[str] = Field(
        default=None,
        description=(
            "Write this only when the step's `waits_for_steps` in the plan "
            'facts is not empty. Otherwise leave it out.\n\n'
            'Tells the user which other steps this step waits for and why. '
            'Name the steps it waits for by their step numbers, which '
            "`waits_for_steps` gives. Use the plan's `reasoning` field and "
            "the step's `depends_on` and `rule` fields to find the reason. A "
            'step depends on other steps for one of two reasons:\n\n'
            '- it needs values an earlier step fills\n'
            '- an earlier step fills part of the same columns first, so this '
            'step only fills what is still empty afterwards\n\n'
            'Write one sentence. Name the steps waited for by number, then '
            'give the reason.\n\n'
            'For example, "This step waits for steps 2 and 3, because it '
            'needs the prices from step 2 and the quantities and costs from '
            'step 3."'
        ),
    )


class SourceUsage(BaseModel):
    """Whether the plan uses one source and why, under Sources used."""

    # matches the sentences to the source in the plan facts
    source_name: str = Field(
        description=(
            'The `source_name` of the source in the plan facts, copied exactly.'
        )
    )
    source_usage: str = Field(
        description=(
            'Tells the user whether the plan uses this source and why. Check '
            "the source's `used` field in the plan facts to know whether it "
            "is used. Read the plan's `data_understanding` and `reasoning` "
            'fields for how the source is used in the plan, or why it is not '
            "used. For the web, read the steps' `web_lookup_spec` fields for "
            'what '
            'is looked up where.\n\n'
            'Write two sentences. The first sentence names the source and '
            'says whether it is used. The second says how the plan uses it, '
            'or why it does not.\n\n'
            'For example, "`supplier_catalog.csv` is used. It holds the '
            'missing prices, stock counts and restock dates for the product '
            'codes that miss them." or "`transactions.csv` is not used. It '
            'holds the same instrument details as your dataset, so it adds '
            'no new values."'
        )
    )


class LeftEmptyGroup(BaseModel):
    """Columns whose values stay empty for one reason, under Left empty."""

    # matches the group to the columns in the plan facts' left_empty
    columns: list[str] = Field(
        description=(
            'The columns from `left_empty` in the plan facts whose values '
            'stay empty for the same reason, copied exactly.'
        )
    )
    explanation: str = Field(
        description=(
            'One or two sentences that fully cover the underlying facts of '
            'why the values of these columns stay empty. Such a fact can be '
            'one of two kinds:\n\n'
            '- the value does not exist in the real world\n'
            '- the value exists, but no available source holds it\n\n'
            'Read the `partial_fill_causes` of these columns in the '
            '`left_empty` list of the plan facts when steps fill part of a '
            'column, and their `column_not_filled_reason` when no step fills '
            'it, to get the facts. Read the '
            "plan's `missing_value_summary` and `data_understanding` fields "
            'to get the rows they affect and other details the planner '
            'added.\n\n'
            'Your text must cover:\n\n'
            '- the fact that explains why the values are left empty\n'
            '- every fact the plan gives for it, when there are several\n'
            "- which rows of the user's dataset it affects, all of them or a "
            'subset\n\n'
            'For example, "Only bonds have a maturity date and a duration, so '
            "for the 12 instruments that aren't bonds an empty cell is the "
            'correct value."'
        )
    )


class UserPlanDraft(BaseModel):
    """The text of the user-facing plan, as the plan translator writes it."""

    # --- Summary: the sentences the user reads first, one per line
    summary: list[str] = Field(
        description=(
            '2 to 4 sentences, one statement each, in this order. Two '
            'sentences when every missing value gets filled, three or four '
            'when values stay empty. Read the plan as a whole to fill them, '
            'since '
            'any of its fields can hold what a sentence needs.\n\n'
            "Sentence 1: how many of the missing values in the user's "
            'dataset get filled. The plan facts hold the numbers in '
            'filled_total and missing_total.\n\n'
            'Sentence 2: how the values get filled and from where. Name the '
            "strategies and the sources. The plan's steps hold the "
            '`strategy` and `source` of each step.\n\n'
            'Sentences 3 and 4: add these only when values stay empty. They '
            'say how many values stay empty, in which columns and why. Each '
            'sentence gives one reason with its count and columns. Write one '
            'sentence when one reason covers all the values left empty, and '
            'two when there are more. When there are more than two reasons '
            'for why values stay missing, cover the two that leave the most '
            'values empty. The plan facts hold the counts in '
            'left_empty_total and left_empty, and the reasons per column in '
            'their left_empty entries, in partial_fill_causes for a column '
            'steps fill only partly and in column_not_filled_reason for a '
            "column no step fills. The plan's missing_value_summary and "
            'data_understanding hold additional information on the reasons '
            'across the whole dataset.'
            '\n\n'
            'The user skims this, so every sentence must be short, concrete '
            'and new. Repeat nothing between sentences, name no step numbers, '
            'and leave the detail to the fields below.'
        )
    )

    # --- Fill strategy: the sentences above the steps, one per group of
    # steps that run at the same time, then the steps
    fill_strategy_summary: list[str] = Field(
        description=(
            'Tell the user how the fill steps together fill their dataset. '
            'Write one sentence per group of steps that run at the same '
            'time, and order the sentences by when the steps run. Steps run '
            'at the same time when they wait for the same steps or for none, '
            "which the plan facts' waits_for_steps show.\n\n"
            'Each sentence covers, for one group of steps, what the steps '
            'do, which columns they fill, and where the values come '
            'from.\n\n'
            "What the steps do comes from each step's strategy field. "
            'source_join is "match" the user\'s file, target_lookup is '
            '"copy" from other rows, target_compute is "calculate" from '
            'other columns, web_lookup is "look up" on the web.\n\n'
            'Where the values come from covers which sources the steps use '
            "and how they are matched to the user's dataset. Each step's "
            "`source` field names its source. Each step's "
            '`retrieval_procedure` and `rule` fields say by which columns '
            "the source's values are matched to the rows of the user's "
            "dataset. For a web lookup, the `key_columns` of the step's "
            "`web_lookup_spec` field name these columns. The plan's "
            '`reasoning` '
            'field holds why the steps are split and ordered this way.\n\n'
            'For example, "First I\'ll copy instrument details and prices '
            'from other rows of the same instrument." followed by "Then '
            'I\'ll calculate market value and profit from those values." For '
            'a plan with one step, say that one step fills everything, "in '
            'one step", and why. Name no step numbers and no counts, they '
            'belong to the step titles and the step details.'
        )
    )
    fill_steps: list[StepDraft] = Field(
        description=(
            "One entry per step_id in the plan facts' steps list. Each entry "
            'gives the user the detail on one fill step of the plan.'
        )
    )

    # --- Data understanding: one paragraph per heading; sources_provided
    # only when files were uploaded, notes only when set
    target_understanding: str = Field(
        description=(
            'Tells the user how the planner understood their dataset, so '
            'they can check this understanding against what they know about '
            "their data. Read the plan's `data_understanding` field first, "
            'then the rest of the plan, since other fields can add a '
            'necessary detail about the dataset.\n\n'
            'Tell the user clearly and simply what their dataset is and what '
            'one row in it represents. Say how many rows there are and what '
            'each row records, in everyday words such as "location, size, '
            'rent and posting date" instead of column names. Focus primarily '
            'on the columns the plan uses. When a '
            'step relies on a relationship inside the dataset, state that '
            'relationship. Do not state the missing values here, `summary`, '
            '`left_empty` covers them. '
            'The shorter the text while it holds all this, the better. Aim '
            'for two sentences and never write more than four.\n\n'
            'For example, "Your dataset lists rental properties, with one '
            'row per listing. It covers 208 listings in 8 zip codes across 6 '
            'states, with location, size, rent and posting date. Each zip '
            'code belongs to one city and one state."'
        )
    )
    sources_provided: Optional[str] = Field(
        default=None,
        description=(
            'Write this only when the `sources` list in the plan facts holds '
            'at least one file. Otherwise leave it out.\n\n'
            'Tells the user what the files they uploaded hold, so they can '
            'check the planner read them right. The `sources` list in the '
            'plan facts names the files and holds a `description` of each. '
            "The plan's `data_understanding` field says what the planner "
            'found in them.\n\n'
            'Write two sentences that name the files and say what they hold. '
            'Say what one row is, what each row records, and how many rows '
            'the source has if the plan states it. Use everyday words '
            'instead of column names and focus primarily on the source '
            'columns the plan uses. Describe every file in the `sources` '
            'list, also one no step uses, and do not say whether a file is '
            'used here. `source_usage` covers that.\n\n'
            'For example, if `sources` holds one file named '
            '`supplier_catalog.csv`, "You provided `supplier_catalog.csv`. It '
            'lists 13 products with their catalog price, stock count, '
            'restock date and warehouse."'
        ),
    )
    source_usage: list[SourceUsage] = Field(
        description=(
            'One entry per source in the `sources` list of the plan facts. '
            'Tells the user which sources the plan uses and which it leaves '
            'unused, and why.'
        )
    )
    notes: Optional[str] = Field(
        default=None,
        description=(
            'Write this only when the plan states something the user may '
            'want to decide on or check, which no other field covers yet. '
            'Otherwise leave it out.\n\n'
            'Tells the user what the planner noticed and decided on its own, '
            'so they can say if they want it handled differently. Examples '
            'of this are a placeholder-looking value the planner left alone, '
            'such as "unknown" or "n/a" in some cells, or an assumption a '
            'step relies on that the planner is not sure about.\n\n'
            "Read the plan's `data_understanding`, `missing_value_summary` "
            'and `reasoning` fields for these.\n\n'
            'Write one or two sentences per item. Say what was found and '
            'what was decided. Cover everything these fields list that no '
            'other field covers, and leave nothing out.\n\n'
            'For example, "Three cells hold `unknown` or `N/A`. I read these '
            'as real values and don\'t treat them as missing." or "I take '
            '`list_price` in `price_sheet.csv` as the unit price. Tell me if '
            'it is not the price per unit."'
        ),
    )

    # --- Left empty: set only when values stay empty after all steps
    left_empty: Optional[list[LeftEmptyGroup]] = Field(
        default=None,
        description=(
            'Write this only when `left_empty` in the plan facts is not '
            'empty. Otherwise leave it out.\n\n'
            'Tells the user, at a glance, which values stay empty and why, so '
            'they can tell values left empty on purpose from values the plan '
            'may have overlooked. A value stays empty when no step fills it. '
            'This covers columns no step touches and the rest of columns the '
            'steps fill only partly. The `left_empty` list in the plan facts '
            'holds one entry per such column, with its `count` field holding '
            'how many values of the column stay empty after all steps. For a '
            'column steps fill only partly, its `partial_fill_causes` field '
            'lists why some of its values stay missing, the cause with the '
            'most cells first. For a column no step fills, its '
            '`column_not_filled_reason` field holds why no missing value of '
            'the column can be filled. '
            "Read the plan's `missing_value_summary` and "
            '`data_understanding` fields for the reasons behind these, but '
            'also consider the plan as a whole, since it may hold necessary '
            'details.\n\n'
            'Write one entry per cause, at most five entries, each listing '
            'every column from `left_empty` that shares the cause. Every '
            'column in `left_empty` must appear in exactly one entry. Two '
            'columns share a cause when their reasons come down to the same '
            'underlying fact. The explanation says which values stay empty, '
            'in words, and states that fact. There are two kinds of fact:\n\n'
            '- The value does not exist in the real world. For example, '
            '"Only bonds have a maturity date and a duration, so for the 12 '
            "instruments that aren't bonds an empty cell is the correct "
            'value."\n'
            '- The value exists, but no available source holds it. For '
            'example, "Position notes stay empty, because notes are free '
            'text and no available source holds them."\n\n'
            'With more than five causes, keep one entry for each of the four '
            'largest and cover all remaining causes in the fifth.\n\n'
            'For example:\n\n'
            '[\n'
            '  {"columns": ["maturity_date", "duration"],\n'
            '   "explanation": "Only bonds have a maturity date and a '
            "duration, so for the 12 instruments that aren't bonds an empty "
            'cell is the correct value."},\n'
            '  {"columns": ["position_notes"],\n'
            '   "explanation": "Position notes stay empty, because notes are '
            'free text and no available source holds them."}\n'
            ']'
        ),
    )

    @model_validator(mode='after')
    def _check_against_facts(self, info: ValidationInfo) -> 'UserPlanDraft':
        """Check the draft against the plan facts in the validation context.

        Args:
            info: Pydantic's validation info; its context holds the plan
                facts under "plan_facts", or None, and then nothing is
                checked.

        Returns:
            The draft, when it has one step per step id and one source per
            source name of the facts, every left-empty column in exactly
            one group, the optional fields set exactly when the facts call
            for them, titles of at most 85 characters, 2 to 4 summary
            sentences and at most 5 left-empty groups.

        Raises:
            ValueError: Listing every problem found, e.g. "fill_steps
                needs exactly one entry for step_1, it has 0."
        """
        if info.context is None or 'plan_facts' not in info.context:
            return self
        facts: PlanFacts = info.context['plan_facts']
        problems = []

        # --- summary: 2 to 4 sentences
        if not 2 <= len(self.summary) <= 4:
            problems.append(
                f'summary has {len(self.summary)} sentences, write 2 to 4.'
            )

        # --- steps: one per step id, titles within the limit, the optional
        # fields set exactly when the facts call for them
        facts_steps = {step.step_id: step for step in facts.steps}
        draft_step_ids = [step.step_id for step in self.fill_steps]
        for step_id in facts_steps:
            if draft_step_ids.count(step_id) != 1:
                problems.append(
                    f'fill_steps needs exactly one entry for {step_id}, it '
                    f'has {draft_step_ids.count(step_id)}.'
                )
        for step in self.fill_steps:
            step_facts = facts_steps.get(step.step_id)
            if step_facts is None:
                problems.append(
                    f'fill_steps has {step.step_id}, which the plan facts do '
                    'not have.'
                )
                continue
            if len(step.step_title) > MAX_STEP_TITLE_CHARS:
                problems.append(
                    f'step_title of {step.step_id} has '
                    f'{len(step.step_title)} characters, the limit is '
                    f'{MAX_STEP_TITLE_CHARS}.'
                )
            if bool(step.rows_filled) != step_facts.leaves_values_empty:
                problems.append(
                    f'rows_filled of {step.step_id} must be set exactly when '
                    'leaves_values_empty is true, which is '
                    f'{step_facts.leaves_values_empty}.'
                )
            if bool(step.waits_for) != bool(step_facts.waits_for_steps):
                problems.append(
                    f'waits_for of {step.step_id} must be set exactly when '
                    'waits_for_steps is not empty, which is '
                    f'{step_facts.waits_for_steps}.'
                )

        # --- sources: one usage per source, sources_provided exactly when
        # the user uploaded a file
        source_names_in_facts = [source.source_name for source in facts.sources]
        draft_names = [usage.source_name for usage in self.source_usage]
        for name in source_names_in_facts:
            if draft_names.count(name) != 1:
                problems.append(
                    f'source_usage needs exactly one entry for {name}, it '
                    f'has {draft_names.count(name)}.'
                )
        for name in draft_names:
            if name not in source_names_in_facts:
                problems.append(
                    f'source_usage has {name}, which the plan facts do not '
                    'have.'
                )
        has_file = any(source.kind == 'file' for source in facts.sources)
        if bool(self.sources_provided) != has_file:
            problems.append(
                'sources_provided must be set exactly when the user uploaded '
                f'a file, which is {has_file}.'
            )

        # --- left empty: set exactly when values stay empty, at most 5
        # groups, every column in exactly one group
        columns_left_empty_in_facts = [
            entry.column for entry in facts.left_empty
        ]
        groups = self.left_empty or []
        if bool(groups) != bool(columns_left_empty_in_facts):
            problems.append(
                'left_empty must be set exactly when the plan facts have '
                'left_empty entries, which is '
                f'{bool(columns_left_empty_in_facts)}.'
            )
        if len(groups) > MAX_LEFT_EMPTY_GROUPS:
            problems.append(
                f'left_empty has {len(groups)} groups, the limit is '
                f'{MAX_LEFT_EMPTY_GROUPS}.'
            )
        grouped_columns = [
            column for group in groups for column in group.columns
        ]
        for column in columns_left_empty_in_facts:
            if grouped_columns.count(column) != 1:
                problems.append(
                    f'left_empty must hold {column} in exactly one group, it '
                    f'is in {grouped_columns.count(column)}.'
                )
        for column in grouped_columns:
            if column not in columns_left_empty_in_facts:
                problems.append(
                    f'left_empty has {column}, which the plan facts do not '
                    'have.'
                )

        if problems:
            raise ValueError(' '.join(problems))
        return self


# ---------------------------------------------------------------------------
# User plan
# ---------------------------------------------------------------------------


class ColumnFill(BaseModel):
    """One line of Columns filled in a step's details."""

    column: str
    # values of the column this step fills
    filled: int
    # values missing in the column before any step, the same for every step
    # that fills it
    missing: int
    # True when the check could test only part of the fill, so the page
    # shows the count with "about"
    estimated: bool = False
    # values of the column the step leaves empty at a web limit, and which
    # limit; 0 and None when it reaches none
    over_limit: int = 0
    limit: Optional[WebLimit] = None


class UserPlanStep(BaseModel):
    """One fill step as the frontend shows it."""

    step_number: int
    step_title: str
    columns_filled: list[ColumnFill]
    rows_filled: Optional[str]
    step_rule: str
    step_strategy: str
    # step numbers this step runs after; [] for every step that waits for
    # none
    waits_for_steps: list[int]
    waits_for: Optional[str]
    # the plan step's expected_confidence
    confidence: float


class UserPlanSource(BaseModel):
    """One entry under Sources used."""

    source_name: str
    used: bool
    source_usage: str


class UserPlanLeftEmpty(BaseModel):
    """One group of columns under Left empty."""

    columns: list[str]
    # values left empty, summed over the group's columns
    count: int
    explanation: str


class UserPlan(BaseModel):
    """The plan as the frontend shows it: the plan translator's text with the
    counts from the plan facts."""

    summary: list[str]
    fill_strategy_summary: list[str]
    fill_steps: list[UserPlanStep]
    target_understanding: str
    sources_provided: Optional[str]
    source_usage: list[UserPlanSource]
    notes: Optional[str]
    # None when nothing stays empty, then the frontend hides Left empty
    left_empty: Optional[list[UserPlanLeftEmpty]]
    # True when the draft still failed its checks after the retry, then the
    # frontend shows a notice that some wording may be off
    wording_may_be_off: bool


# ---------------------------------------------------------------------------
# Result facts
# ---------------------------------------------------------------------------


def format_count(count: int) -> str:
    """Write a count the way the user reads it.

    Args:
        count: A count of values.

    Returns:
        The count with thousands separators, e.g. "10,929".
    """
    count_text = f'{count:,}'
    return count_text


# a count that the summary LLM reads with thousands separators, so it copies
# "10,929" and never writes "10929"
SummaryCount = Annotated[
    int, PlainSerializer(format_count, return_type=str, when_used='json')
]

# a step's status at the end of the run; skipped is a step that failed only
# because a step it depends on failed
ResultStatus = Literal['completed', 'failed', 'skipped']

# why values of a column stay empty after the run: a cause the step's check
# counted before the run, a value the merge or the confidence scorer refused,
# or a cause only the run itself knows
ResultCause = Union[
    Cause,
    UncommittedReason,
    Literal[
        'step failed',
        'step did not run',
        'no step fills the column',
        'not recorded',
    ],
]


class ResultColumnFill(BaseModel):
    """The values one step filled in one column, still in the result."""

    column: str
    filled: SummaryCount
    # the other steps that fill the same column from the same source, which
    # share this count; [] for most steps
    shared_with_steps: list[int]


class ResultStepFacts(BaseModel):
    """One step of the plan, as the run ended it."""

    step_id: str
    step_number: int
    # the title the user read in plan review, or one code writes from the
    # step's strategy and columns
    step_title: str
    strategy: str
    # the source as the user knows it, e.g. "supplier_catalog.csv"
    source_name: str
    status: ResultStatus
    # the line of the error that states the problem; only for a failed step
    error_line: Optional[str]
    # the numbers of the steps it depends on that failed or didn't run; only
    # for a skipped step
    failed_dependencies: list[int]
    # the columns the step reads its values from, e.g. the inputs of a
    # formula; [] for a web lookup
    input_columns: list[str]
    columns_filled: list[ResultColumnFill]


class ResultEmptyCause(BaseModel):
    """Values of a left-empty entry that stay empty for one cause."""

    cause: ResultCause
    count: SummaryCount
    # the step the cause belongs to, for a step that failed, didn't run or
    # reached a web limit
    step_number: Optional[int] = None
    # the words the summary gives for the cause: the reason of a web limit,
    # or the planner's reason for a column no step fills
    reason: Optional[str] = None


class ResultLeftEmpty(BaseModel):
    """The values that stay empty in one column, or in the columns of one
    web lookup step that reached a web limit."""

    # matches the LLM's detail to the entry, e.g. "empty_1"
    left_empty_id: str
    columns: list[str]
    count: SummaryCount
    # the causes, the causes the run backs first, adding up to count
    causes: list[ResultEmptyCause]


class ResultFacts(BaseModel):
    """Every number and name the result summary needs, from the run."""

    missing_total: SummaryCount
    filled_total: SummaryCount
    left_empty_total: SummaryCount
    # the summary's first sentence, written by code
    first_line: str
    steps: list[ResultStepFacts]
    # most values first
    left_empty: list[ResultLeftEmpty]


# ---------------------------------------------------------------------------
# Result summary draft
# ---------------------------------------------------------------------------


class ResultTextFacts(BaseModel):
    """The parts of the result facts whose text needs language: the failed
    steps and the columns no step fills."""

    failed_steps: list[ResultStepFacts]
    no_step_columns: list[ResultLeftEmpty]


class FailedStepDraft(BaseModel):
    """The plain-words problem of one failed step."""

    step_id: str = Field(
        description=(
            'The step_id from the failed_steps list in the facts, copied '
            'exactly.'
        )
    )
    problem: str = Field(
        description=(
            'One short sentence on what went wrong, in everyday words, from '
            'the error_line of the step.'
        )
    )


class NoStepReasonDraft(BaseModel):
    """The plain-words reason why no step fills one column."""

    left_empty_id: str = Field(
        description=(
            'The left_empty_id from the no_step_columns list in the facts, '
            'copied exactly.'
        )
    )
    reason: str = Field(
        description=(
            'At most two short sentences on why no step fills the column, '
            'from the reason of its cause.'
        )
    )


class ResultSummaryDraft(BaseModel):
    """The lines of the result summary that need language, as the result
    translator writes them."""

    failed_steps: list[FailedStepDraft] = Field(
        description='One entry per step in failed_steps, in their order.'
    )
    no_step_columns: list[NoStepReasonDraft] = Field(
        description='One entry per entry in no_step_columns, in their order.'
    )
