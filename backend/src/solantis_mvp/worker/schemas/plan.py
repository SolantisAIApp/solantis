"""The fill plan the planner emits and the steps it consists of."""

import json
from typing import Any, Literal, Optional, cast

import polars as pl
from pydantic import BaseModel, Field, ValidationInfo, model_validator

from solantis_mvp.worker.constants import (
    PUBLIC_WEB_HANDLE,
    TARGET_INTERNAL_HANDLE,
)
from solantis_mvp.worker.tools.step_checks.check_target_compute import (
    _find_formula_problems,
)
from solantis_mvp.worker.tools.step_checks.shared import (
    UNVERIFIED_STEP_CONFIDENCE,
    _find_current_checks,
    compute_check_confidence,
)

# ---------------------------------------------------------------------------
# Web lookup
# ---------------------------------------------------------------------------


class WebLookupSpec(BaseModel):
    """Where a web lookup step finds the missing values on the web, and
    how they are retrieved from there. Set only on steps whose strategy
    is web_lookup."""

    key_columns: list[str] = Field(
        description=(
            'The target columns that hold the key value for each missing '
            'value. A key value is the value you use to find a missing '
            'value on the web. With several key columns, the key value is '
            'the combination of their values. Rows with the same key value '
            'share one lookup, and its result fills all of them. For '
            'example, in a table of flights where some rows are missing the '
            'arrival city, the key column is arrival_airport_code. One '
            'lookup for the arrival airport code "LIS" finds Lisbon and '
            'fills the missing arrival city of every flight arriving at LIS. '
            'Use several key columns when one column alone does not '
            'identify the missing value. For example, to find who was CEO '
            'of a company on a given date, the key columns are the company '
            'and the date, since the same company had different CEOs at '
            'different times. A key value is used to build the web '
            'request, to pick the right value out of the response, or '
            'both. In the CEO example, the request can use both columns, '
            'such as a search for "Acme CEO 2019-03-01". Or the request '
            "can use only the company to open the company's page, and the "
            'date then picks out who was CEO on that date from the page '
            'text. Choose key columns that hold values in every row this '
            'step fills, since a row without a key value cannot be looked '
            'up.'
        )
    )
    source_type: Literal['api', 'page', 'search'] = Field(
        description=(
            'The kind of web source that holds the missing values. "api" '
            'is a web API that returns the value for a key value as '
            'structured data, such as JSON. "page" is a web page at a '
            'known URL, in '
            'one of two forms. A URL with the key value in it, such as '
            '"https://airports.example.com/LIS", opens one page per key '
            'value. A fixed URL, such as "https://airports.example.com/list", '
            'opens one page that lists all airports with their cities, so '
            'it holds the missing values for all key values. "search" is a '
            'web search for each key value whose top results, spread over '
            'several pages, hold the value. Use an API when one exists. '
            'Use a page when you know the URL of the page that holds the '
            'values, either one URL per key value or one fixed URL for all '
            'of them. Use search when the values are spread over several '
            'pages, or when you are confident that the top search results '
            'hold them but you cannot tell in advance which page does.'
        )
    )
    request_template: str = Field(
        description=(
            'The search query or URL for the web request, with key column '
            'names in braces. For each key value, the braces are replaced '
            'with that key value, e.g. "{arrival_airport_code} airport '
            'city" becomes "LIS airport city". Write the text outside the '
            'braces in the words that find the missing value best. A page '
            'or API URL works the same way, e.g. '
            '"https://airports.example.com/{arrival_airport_code}" becomes '
            '"https://airports.example.com/LIS". A fixed URL for one page '
            'that holds all the values has no braces, e.g. '
            '"https://airports.example.com/list". With several key columns, '
            '"{company} CEO {date}" becomes "Acme CEO 2019-03-01".'
        )
    )
    extract_instructions: dict[str, str] = Field(
        description=(
            'What to read from the response, as one instruction for every '
            'target column of this step. The key is the target column '
            'name. The value is an instruction naming the value to read '
            'and the format to write it in, matching the existing values '
            'of the column. Most steps have one target column and one '
            'instruction, e.g. {"arrival_city": "The city the arrival '
            'airport serves, city name only, e.g. Lisbon"}. A step with '
            'several target columns has one instruction for each, all '
            'answered from the same response in one go, e.g. '
            '{"arrival_city": "The city the arrival airport serves, city '
            'name only, e.g. Lisbon", "arrival_country": "The country the '
            'arrival airport is in, full English name, e.g. Portugal"}. '
            'For an API, name the field in the response that holds the '
            'value, e.g. {"arrival_city": "The city field of the '
            'response, e.g. Lisbon"}. An engineer gets each key value '
            'together with the response, and must be able to use these '
            'instructions to extract the missing values from the response.'
        )
    )
    rows_covered: Optional[dict[str, list[Any]]] = Field(
        default=None,
        description=(
            'Filters which rows this step looks up, for a source that holds '
            'the values of only some rows. It maps a column in the target '
            'dataset to the values a row must have in that column to be '
            'looked up. It can '
            'name one column or several, each with one value or several. A '
            "row matches when its value is one of a column's values, in "
            'every column named. For a page that lists only Portuguese and '
            'Spanish airports, {"country": ["Portugal", "Spain"]} looks up '
            'the rows whose country is Portugal or Spain and skips every '
            'other airport. For a page that lists only the international '
            'and domestic airports in India, {"country": ["India"], '
            '"airport_type": ["international", "domestic"]} looks up the '
            'rows whose country is India and whose airport_type is '
            'international or domestic, and skips the rows with any other '
            'airport_type in the target dataset. Use only columns this step '
            'does not fill. Leave it out when the '
            'source holds the values of every row. Rows outside the filter '
            'stay missing for other steps.'
        ),
    )


class TargetComputeSpec(BaseModel):
    """How a target compute step computes its values. Set only on steps
    whose strategy is target_compute."""

    formulas: dict[str, str] = Field(
        description=(
            'One SQL expression for each column in target_columns, '
            "computing the column's value from other columns of the same "
            'row. The key is the target column and the value is the '
            'expression, e.g. {"bmi": "weight_kg / (height_m * height_m)"}. '
            'An expression reads only columns of the target dataset, never '
            'the column it fills and never another target column of this '
            'step. When a formula needs a value that another step fills, '
            'put this step after it in depends_on.'
        )
    )


def _check_extract_instruction_columns(
    target_columns: list[str], web_lookup_spec: Optional[WebLookupSpec]
) -> None:
    """Check that a web lookup step has one instruction per target column.

    Args:
        target_columns: The step's target columns, e.g. ["city"].
        web_lookup_spec: The step's web lookup spec, or None for other
            steps.

    Returns:
        None.

    Raises:
        ValueError: If the keys of `extract_instructions` differ from
            `target_columns`, in any order, e.g. an instruction for
            "town" in a step that fills "city".
    """
    if web_lookup_spec is None:
        return
    # compared as sets, so the order of the columns does not matter
    if set(web_lookup_spec.extract_instructions) != set(target_columns):
        raise ValueError(
            'web_lookup_spec.extract_instructions holds one instruction per '
            'target column, keyed by the column name. target_columns is '
            f'{sorted(target_columns)}, but extract_instructions has keys '
            f'{sorted(web_lookup_spec.extract_instructions)}.'
        )


def _check_step_columns(
    target_columns: list[str],
    web_lookup_spec: Optional[WebLookupSpec],
    plan_context: Optional[dict],
) -> None:
    """Check a step's columns against the dataset the plan is for.

    Args:
        target_columns: The step's target columns, e.g. ["city"].
        web_lookup_spec: The step's web lookup spec, or None for other
            steps.
        plan_context: The dataset's columns and its columns with missing
            values, e.g. {"dataset_columns": ["name", "city"],
            "columns_with_missing_values": ["city"]}; None when the plan
            is built without it, e.g. in code, and then nothing is checked.

    Returns:
        None.

    Raises:
        ValueError: If a target column is not in the dataset or has no
            missing values, a key column is not in the dataset, or a web
            lookup step filters the rows it looks up by a column that is
            not in the dataset or is one of its target columns,
            e.g. "target column 'founded_year' is not in the dataset. The
            dataset has the columns ['name', 'city']."
    """
    if plan_context is None:
        return
    dataset_columns = plan_context['dataset_columns']
    columns_with_missing_values = plan_context['columns_with_missing_values']
    key_columns = web_lookup_spec.key_columns if web_lookup_spec else []
    rows_covered = (
        web_lookup_spec.rows_covered if web_lookup_spec else None
    ) or {}

    problems = []
    for column in target_columns:
        if column not in dataset_columns:
            problems.append(
                f'target column {column!r} is not in the dataset. The '
                f'dataset has the columns {dataset_columns}.'
            )
        elif column not in columns_with_missing_values:
            problems.append(
                f'target column {column!r} has no missing values, so this '
                'step has nothing to fill. The columns with missing values '
                f'are {columns_with_missing_values}.'
            )
    for column in key_columns:
        if column not in dataset_columns:
            problems.append(
                f'key column {column!r} is not in the dataset. The dataset '
                f'has the columns {dataset_columns}.'
            )
    # The filter picks which rows the source can answer, so it never uses a
    # column the step fills.
    for column in rows_covered:
        if column not in dataset_columns:
            problems.append(
                f'the filter column {column!r} you gave in rows_covered is '
                'not in the target dataset. The dataset has the columns '
                f'{dataset_columns}.'
            )
        elif column in target_columns:
            problems.append(
                f'the filter column {column!r} you gave in rows_covered is '
                'a target column of this web lookup step. Filter the rows by '
                'a column the step does not fill.'
            )
    if problems:
        raise ValueError(' '.join(problems))


def _check_compute_formulas(
    strategy: str,
    target_columns: list[str],
    target_compute_spec: Optional[TargetComputeSpec],
    plan_context: Optional[dict],
) -> None:
    """Check a target compute step's formulas.

    Args:
        strategy: The step's strategy, e.g. "target_compute".
        target_columns: The step's target columns, e.g. ["bmi"].
        target_compute_spec: The step's target compute spec, or None.
        plan_context: The dataset's columns, as _check_step_columns reads
            them; None when the plan is built without it, and then the
            formulas are checked without the dataset's columns.

    Returns:
        None.

    Raises:
        ValueError: If a target compute step has no spec, another step has
            one, the formulas do not match target_columns one to one, or a
            formula does not parse, reads no column, reads a column the
            dataset does not have, reads its own column or reads another
            target column of the step, e.g. "the formula for 'bmi' reads
            'bmi', the column it fills. ..."
    """
    # the spec belongs to target compute steps, and each one needs it, since
    # its formulas are what the step's check tests and the step runs
    if strategy != 'target_compute':
        if target_compute_spec is not None:
            raise ValueError(
                'target_compute_spec is set only on steps whose strategy is '
                'target_compute. Leave it out of this step.'
            )
        return
    if target_compute_spec is None:
        raise ValueError(
            'A target_compute step needs target_compute_spec with one '
            'formula for each column in target_columns.'
        )
    # the same formula checks check_target_compute_step runs, so a formula
    # gets the same sentence in a check call and in the plan
    problems = _find_formula_problems(
        target_columns=target_columns,
        formulas=target_compute_spec.formulas,
        dataset_columns=(
            plan_context['dataset_columns'] if plan_context else None
        ),
    )
    if problems:
        raise ValueError(' '.join(problems))


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------


# the check tool a step of each strategy runs before it is planned
STEP_CHECK_TOOLS: dict[str, str] = {
    'source_join': 'check_source_join_step',
    'target_lookup': 'check_target_lookup_step',
    'web_lookup': 'check_web_lookup_step',
    'target_compute': 'check_target_compute_step',
}

# why a missing cell cannot be filled. The step check tools give each
# missing cell a step cannot fill one cause and count them per column, the
# counts that go into the step's not_filled
Cause = Literal[
    # used by source_join, target_lookup and web_lookup alike
    'target key empty',
    # source_join
    'target key not in source',
    'matched source cell empty',
    'matched source rows disagree',
    # target_lookup
    'no other row with the same key has a value',
    'other rows with the same key disagree',
    # web_lookup
    'row excluded by step filter',
    'over web request limit',
    'over page read limit',
    'no web page returned',
    'value not found in web source',
    # target_compute
    'formula input empty',
    'formula gives no value',
]

# a web lookup step's limit that left cells empty: its most web requests,
# or its most full page reads
WebLimit = Literal['web_requests', 'page_reads']
# the cause each web limit gives the cells it leaves empty
WEB_LIMIT_CAUSES: dict[WebLimit, Cause] = {
    'web_requests': 'over web request limit',
    'page_reads': 'over page read limit',
}


class NotFilled(BaseModel):
    """Missing values of one target column that a step leaves empty, as
    its check tool counted them."""

    column: str = Field(
        description='A target column of the step, e.g. "price".'
    )
    cells_not_filled_count: int = Field(
        description=(
            'How many missing values of the column stay empty after the '
            'step. 0 means the step fills every missing value of the column.'
        )
    )
    causes: dict[Cause, int] = Field(
        default_factory=dict,
        description=(
            'The cell count per cause, e.g. {"target key not in source": '
            '24}. The counts add up to cells_not_filled_count. Empty when '
            'the count is 0.'
        ),
    )
    estimated: bool = Field(
        default=False,
        description=(
            'True when the counts are estimates, e.g. from a web lookup '
            'check that tested a sample of keys, or from a step whose fills '
            'wait for values a parent step fills. The plan review page then '
            'marks the counts as estimates.'
        ),
    )


class ColumnNotFilled(BaseModel):
    """A target column with missing values that no step fills."""

    column: str = Field(description='The target column, e.g. "position_notes".')
    reason: str = Field(
        description=(
            'One specific sentence telling the person approving the plan '
            'why no step fills this column, naming the concrete cause in '
            'words they understand without knowing SQL, e.g. "These are '
            'free-text notes that no source or rule can recover."'
        )
    )


# ---------------------------------------------------------------------------
# Plan and steps
# ---------------------------------------------------------------------------


class Step(BaseModel):
    """Step produced by the planner.

    Describes a single fill task — one strategy applied to one set of
    columns sharing the same source relationship — based on exploration
    of the target and sources.
    """

    # --- Identification ---
    step_id: str = Field(
        description=(
            "Unique identifier for this step, e.g. 'step_1', 'step_2'. "
            'Must be referenced in depends_on by downstream steps.'
        )
    )

    # --- Dependency (DAG) ---
    depends_on: list[str] = Field(
        description=(
            'List of step_ids that must complete before this step can run. '
            'Root steps (no prerequisites) have an empty list, and a step '
            'with prerequisites lists the step_id of every step it needs, '
            'e.g. both step_ids when it reads values two steps fill. Steps '
            'whose dependency lists do not overlap run in parallel. '
            'When two steps do not need to run in sequence, do not chain '
            'them: either give them the same predecessor so they run in '
            'parallel after it, or leave both with no predecessor so they '
            'run in parallel from the start.'
        )
    )

    # --- Scope ---
    target_columns: list[str] = Field(
        description=(
            'Exact column names in the target dataset that this step will '
            'fill. A column may appear in multiple steps if different subsets '
            'of its missing values require different strategies — later steps '
            'handle what earlier steps could not fill. If two columns require '
            'different strategies, they belong in separate steps.'
        )
    )

    # --- Observation ---
    target_observations: str = Field(
        description=(
            'What you observed in the target data about the missing values '
            'this step will fill, such as which rows, IDs, specific values, '
            'counts and patterns you noticed. Record facts, not rules.'
        )
    )
    source_observations: str = Field(
        description=(
            'Evidence from exploration that the source can supply the '
            'values this step needs — the concrete facts that justify '
            'your choice of source and method. Record facts, not rules.'
        )
    )

    # --- Generalization ---
    rule: str = Field(
        description=(
            'The general relationship that makes this step work. '
            'Write it as a claim that holds for the whole dataset, not '
            'just the rows you observed. Name three things: which '
            'target column has the missing values, where the correct '
            'values can be found (another column, another dataset, a '
            'public fact, etc.), and what connects the two — typically '
            'a shared key, a matching value, a formula, or an '
            'identifier. A rule states the general relationship, not '
            'the specific facts that support it. '
            'Good: "In the employee records, each `department_id` is '
            "managed by a single person; the manager's name is stored "
            'in the `departments` source table, keyed by '
            '`department_id`. Missing `manager_name` values in the '
            'target can be recovered by matching `department_id` '
            'against the source." '
            'Bad: "Employees E042 and E058 have missing `manager_name` '
            "and `department_id`='D12'; other employees with "
            "`department_id`='D12' have `manager_name`='Alex Chen'."
        )
    )

    # --- Sources ---
    source_handle: str = Field(
        description=(
            'Identifies the data source for this step. For source-based '
            'strategies: use the semantic handle of the source dataset. '
            'For target-internal strategies: "target_internal". '
            'For web-based strategies: "public_web".'
        )
    )
    source_columns: list[str] = Field(
        default_factory=list,
        description=(
            'Where the recovered values come from. For a join with a '
            'source table, name the columns of that table holding the '
            'values to recover. For a fill from within the target itself, '
            'name the target columns the values are copied from. Do not '
            'list the columns used to match rows, those belong in '
            'retrieval_procedure. Leave empty only for web lookup.'
        ),
    )

    # --- Mechanics ---
    strategy: Literal[
        'source_join',
        'target_lookup',
        'target_compute',
        'web_lookup',
    ] = Field(
        description=(
            'The fill approach of this step, one per step. Every one is a '
            'deterministic value recovery method — never statistical '
            'estimation. source_join joins source data on a shared key. '
            'target_lookup copies values from matching rows within the '
            'target. target_compute computes values from other columns via '
            'a known relationship. web_lookup retrieves factual data from '
            'the web.'
        )
    )
    retrieval_procedure: str = Field(
        description=(
            'How to retrieve the fill values from the source and apply '
            'them to the target. '
            'For source-based strategies: the join type, the join key '
            '(target column and source column), and the source '
            'column(s) holding the fill values. '
            'For target-internal strategies: the column that determines '
            'the match and the column whose values are copied (or the '
            'formula, if values are derived from other columns in the '
            'same row), and how to handle rows with no match. '
            'For web-based strategies: one high-level sentence that names '
            'the source, what is looked up there and by which key. For '
            'example, "Query the REST Countries API for each country\'s '
            'capital by its country code.", "Open each species\' Wikipedia '
            'page for its conservation status by its scientific name." or '
            '"Search the web for the city each airport serves by its '
            'airport code." Give only this one sentence here. The '
            'web_lookup_spec field holds the details of how the lookup is '
            'performed and is required for every web-based step. '
            'Do not restate the rule — the rule says which relationship '
            'holds, this field says how to apply it to fill the missing '
            'values.'
        )
    )

    # TODO: add a source_join_spec with target_key_columns and
    # source_key_columns, as check_source_join_step takes them, so the plan
    # holds the join keys the check tested for a join operator built later
    # --- Web lookup ---
    web_lookup_spec: Optional[WebLookupSpec] = Field(
        default=None,
        description=(
            'How this step retrieves its values from the web. Set it only '
            'when the strategy is web_lookup. One web lookup step fills all '
            'its target columns from the same lookup, meaning the same key '
            'columns, source and request. The target columns differ only '
            'in what is read from the response, and extract_instructions '
            'says that for each column. Put target columns that need a '
            'different key, source or request in separate steps.'
        ),
    )

    # --- Target compute ---
    target_compute_spec: Optional[TargetComputeSpec] = Field(
        default=None,
        description=(
            'How this step computes its values. Set it only when the '
            'strategy is target_compute.'
        ),
    )

    # --- Revision ---
    revision_note: Optional[str] = Field(
        default=None,
        description=(
            'Leave empty on initial planning. Populate when revising a '
            'plan after reviewer feedback — for modified steps, explain '
            'what changed and why; for newly added steps, explain why '
            'the step was added.'
        ),
    )

    @model_validator(mode='after')
    def _check_web_lookup(self) -> 'Step':
        """Check the web lookup spec against the step's target columns.

        Returns:
            The step, when the spec has one instruction per target column.
        """
        _check_extract_instruction_columns(
            self.target_columns, self.web_lookup_spec
        )
        return self

    @model_validator(mode='after')
    def _check_target_compute(self, info: ValidationInfo) -> 'Step':
        """Check the target compute spec against the step and the dataset.

        Args:
            info: Pydantic's validation info; its context is the dataset's
                columns the planner passes to model_validate, or None.

        Returns:
            The step, when a target compute step has one valid formula per
            target column and no other step has a target compute spec.
        """
        _check_compute_formulas(
            self.strategy,
            self.target_columns,
            self.target_compute_spec,
            info.context,
        )
        return self

    @model_validator(mode='after')
    def _check_columns(self, info: ValidationInfo) -> 'Step':
        """Check the step's columns against the dataset the plan is for.

        Args:
            info: Pydantic's validation info; its context is the dataset's
                columns the planner passes to model_validate, or None.

        Returns:
            The step, when its target and key columns suit the dataset.
        """
        # check that each target column is in the dataset and has missing
        # values, and that each web lookup key column is in the dataset
        _check_step_columns(
            self.target_columns, self.web_lookup_spec, info.context
        )
        return self


def _normalize_rows_covered(
    rows_covered: Optional[dict[str, list[Any]]],
) -> dict[str, set[Any]]:
    """Turn a rows_covered filter into a form that compares by meaning.

    The same filter can be written in forms Python does not see as equal.
    No filter is None when the planner leaves the field out and {} when it
    writes an empty one, and the values of a filter column can come in any
    order. This form makes both equal.

    Args:
        rows_covered: A web lookup step's filter, e.g. {"provider":
            ["Google", "Anthropic"]}, or None or {} for every row.

    Returns:
        Each filter column with its values as a set, e.g. {"provider":
        {"Anthropic", "Google"}}, and {} for no filter.
    """
    return {
        column: set(values) for column, values in (rows_covered or {}).items()
    }


def find_step_check(step: Step, plan_context: Optional[dict]) -> Optional[dict]:
    """Find the current check of a plan step, by its step id.

    Args:
        step: A plan step.
        plan_context: The plan context; its "tool_call_results" hold,
            under each check tool's name, the records of the checks the
            planner agent ran, as `_record_check_result` writes them. None
            when the plan is built without it.

    Returns:
        The step id's current check, its newest passing check that is not
        stale, as `_find_current_checks` picks it, e.g. {"step_id":
        "step_1", "depends_on": [], "args": {...}, "result": "passed",
        "columns": [...], ...}. None when the step's strategy has no check
        tool, the context is None or the step id has no current check.
    """
    if plan_context is None:
        return None
    # every supported strategy has one check tool in STEP_CHECK_TOOLS, and
    # its steps must pass that tool's check; a strategy without one has no
    # check to find
    if step.strategy not in STEP_CHECK_TOOLS:
        return None
    current_passed_checks, _ = _find_current_checks(plan_context)
    return current_passed_checks.get(step.step_id)


def _find_step_check_differences(step: Step, check: dict) -> list[str]:
    """Name the fields in which a plan step differs from its check.

    Only fields that are both in the step and in the check's args are
    compared, and depends_on and the strategy.

    Args:
        step: A plan step.
        check: The step's current check, as find_step_check returns it.

    Returns:
        One text per field that differs, with the plan's and the check's
        value, e.g. ['`depends_on`: the plan lists [] and the check lists
        ["step_1"]'], or [] when the step is written as it was checked.
    """
    # the step's value of each field the check can hold, read so that two
    # writings of the same value are equal, e.g. lists as sets, since
    # column order does not matter
    step_values = {
        'target_columns': set(step.target_columns),
        'source_handle': step.source_handle,
        'source_columns': set(step.source_columns),
    }
    # a web lookup step's check must match its whole web lookup spec, since
    # the request, keys, filter and instructions decide which values it
    # finds, e.g. a check of "{model_slug} specs" never counts for a step
    # that searches "{model_slug} pricing"
    if step.web_lookup_spec is not None:
        spec = step.web_lookup_spec
        step_values.update(
            {
                'key_columns': set(spec.key_columns),
                'source_type': spec.source_type,
                'request_template': spec.request_template,
                'extract_instructions': spec.extract_instructions,
                'rows_covered': _normalize_rows_covered(spec.rows_covered),
            }
        )
    # a target compute step's check must test exactly the step's formulas,
    # e.g. a check of "weight_kg / height_m" never counts for a step that
    # computes "weight_kg / (height_m * height_m)"
    if step.target_compute_spec is not None:
        step_values['formulas'] = step.target_compute_spec.formulas
    # web lookup steps only. A check that left out rows_covered looked up
    # every row, so it gets None, and that is compared with the step's
    # rows_covered like the other arguments
    check_args = (
        {'rows_covered': None, **check['args']}
        if step.web_lookup_spec is not None
        else check['args']
    )
    # the check's values of the arguments it shares with the step, read the
    # same way, e.g. {"target_columns": {"industry"}, "source_handle":
    # "crm_source"}
    check_values = {
        name: (
            # rows_covered is a dict of lists, which set() would cut to its
            # keys, so the helper keeps its values
            _normalize_rows_covered(value)
            if name == 'rows_covered'
            # other lists become sets, so their order does not matter
            else set(value)
            if isinstance(value, list)
            else value
        )
        for name, value in check_args.items()
        if name in step_values
    }
    # the step's parents and strategy are fields of the record, not args
    step_values['depends_on'] = set(step.depends_on)
    check_values['depends_on'] = set(check['depends_on'])
    step_values['strategy'] = step.strategy
    check_values['strategy'] = check['strategy']

    # per field that differs, the field with the plan's and the check's
    # value as written, e.g. '`depends_on`: the plan lists [] and the
    # check lists ["step_1"]'
    differences = []
    for name, check_value in check_values.items():
        if step_values[name] == check_value:
            continue
        # the value as the planner agent wrote it, from the step's own field
        # or from its web lookup or target compute spec
        if name in Step.model_fields:
            plan_value = getattr(step, name)
        elif name == 'formulas':
            plan_value = cast(
                TargetComputeSpec, step.target_compute_spec
            ).formulas
        else:
            plan_value = getattr(step.web_lookup_spec, name)
        check_raw_value = (
            check[name]
            if name in ('depends_on', 'strategy')
            else check_args[name]
        )
        differences.append(
            f'`{name}`: the plan lists {json.dumps(plan_value)} and the '
            f'check lists {json.dumps(check_raw_value)}'
        )
    return differences


def _require_passing_checks(
    steps: list[Step],
    plan_context: Optional[dict],
) -> None:
    """Check that every step whose strategy has a check tool passed it, as
    written.

    Args:
        steps: The plan's steps.
        plan_context: The plan context with the recorded check results, as
            find_step_check reads it. None when the plan is built without
            it, and then nothing is checked.

    Returns:
        None.

    Raises:
        ValueError: If one or more steps have no current passing check, or
            differ from it. The message names every such step, one after
            the other, e.g. "step_1 has no passing `check_source_join_step`
            result for `industry`, `country` from `company_directory`. ...
            step_2 differs from its passing check in `depends_on`: ...".
    """
    if plan_context is None:
        return
    problems = []
    for step in steps:
        tool_name = STEP_CHECK_TOOLS.get(step.strategy)
        if tool_name is None:
            continue
        # returns only the latest passed check tool call per step_id
        check = find_step_check(step, plan_context)
        # the step id never passed a check, or its passing check is stale
        if check is None:
            columns = ', '.join(f'`{column}`' for column in step.target_columns)
            # where the step's values come from, in words for the two handles
            # that name no file, e.g. "the target dataset itself"
            source_names = {
                TARGET_INTERNAL_HANDLE: 'the target dataset itself',
                PUBLIC_WEB_HANDLE: 'the public web',
            }
            # the source file's handle in backticks when the source is
            # neither the target itself nor the web
            source_text = ' from ' + source_names.get(
                step.source_handle, f'`{step.source_handle}`'
            )
            problems.append(
                f'{step.step_id} has no passing `{tool_name}` result for '
                f'{columns}{source_text}. If you checked this step before, '
                'write it exactly as you passed it to the check. If you did '
                'not check it before, call the check with the step as written '
                'and read its result. Plan the step only when its result is '
                'passed, or drop the step.'
            )
            continue
        # the step passed a check under its id, but is written differently
        # in the plan
        differences = _find_step_check_differences(step, check)
        if differences:
            problems.append(
                f'{step.step_id} differs from its passing check in '
                + ', and in '.join(differences)
                + '. Write the step exactly as you checked it, or check it '
                'again as written.'
            )
    if problems:
        raise ValueError(' '.join(problems))


def _find_step_input_columns(step: Step, check: Optional[dict]) -> list[str]:
    """Name the input columns of a step, the target columns it reads to
    fill its own columns.

    Args:
        step: A plan step.
        check: The step's current check, as find_step_check returns it by
            the step's step_id, or None. A join's and a lookup's key
            columns are only in its args.

    Returns:
        The step's input columns, e.g. ["unit_price", "quantity"] for a
        formula "unit_price * quantity", the key columns of a join, lookup
        or web lookup, or [] when the step has none or has no check.
    """
    if step.target_compute_spec is not None:
        # the columns each formula names, each once, e.g. "unit_price *
        # quantity" reads ["unit_price", "quantity"]
        return list(
            dict.fromkeys(
                name
                for formula in step.target_compute_spec.formulas.values()
                for name in pl.sql_expr(formula).meta.root_names()
            )
        )
    if step.web_lookup_spec is not None:
        return list(step.web_lookup_spec.key_columns)
    if check is None:
        return []
    # a join's target keys or a lookup's keys, read from the args of the
    # step id's current check, which the step must match as written
    return list(
        check['args'].get('target_key_columns')
        or check['args'].get('key_columns')
        or []
    )


def _require_dependencies(
    steps: list[Step],
    plan_context: Optional[dict],
) -> None:
    """Check that every step waits for the steps whose values it needs.

    A step must list in depends_on:
    - every other step that fills one of its input columns, e.g. a formula
      input or a key column;
    - every earlier step that fills one of its target columns too.
    Every step it lists must be in the plan. A step lists the steps it
    waits for, never the steps that wait for it.

    Args:
        steps: The plan's steps, in the order the plan lists them.
        plan_context: The plan context with the recorded check results, as
            find_step_check reads it. None when the plan is built without
            it, and then nothing is checked.

    Returns:
        None.

    Raises:
        ValueError: If a step misses one of these steps in depends_on, or
            names a step that is not in the plan. The message names every
            problem, one after the other, e.g. "step_3 reads `quantity`,
            which step_2 fills. Add step_2 to step_3's `depends_on` and
            check step_3 again."
    """
    if plan_context is None:
        return
    step_ids = [step.step_id for step in steps]
    problems = []
    # each step of the plan in plan order, with its position, so the steps
    # before it are steps[:index]
    for index, step in enumerate(steps):
        # a parent that is not in the plan never runs, so the fills this
        # step's check counted on never happen
        for parent_id in step.depends_on:
            if parent_id not in step_ids:
                problems.append(
                    f'{step.step_id} depends on {parent_id}, which is not in '
                    f'the plan. Add {parent_id} to the plan, or change '
                    f'{step.step_id} so it no longer needs {parent_id} and '
                    'check it again.'
                )
        # an input column of this step that another step fills, so this
        # step must wait for that step, e.g. a formula input
        input_columns = _find_step_input_columns(
            step, find_step_check(step, plan_context)
        )
        # every other step of the plan, before or after this one, that this
        # step does not list in depends_on yet
        for other_step in steps:
            if other_step is step or other_step.step_id in step.depends_on:
                continue
            for column in input_columns:
                if column in other_step.target_columns:
                    problems.append(
                        f'{step.step_id} reads `{column}`, which '
                        f'{other_step.step_id} fills. Add '
                        f"{other_step.step_id} to {step.step_id}'s "
                        f'`depends_on` and check {step.step_id} again.'
                    )
        # a target column an earlier step fills too, so this step must wait
        # for it and fill only what it leaves; each step before this one in
        # the plan that this step does not list in depends_on yet
        for earlier_step in steps[:index]:
            if earlier_step.step_id in step.depends_on:
                continue
            for column in step.target_columns:
                if column in earlier_step.target_columns:
                    problems.append(
                        f'{step.step_id} fills `{column}`, which '
                        f'{earlier_step.step_id} fills too. Add '
                        f"{earlier_step.step_id} to {step.step_id}'s "
                        f'`depends_on` and check {step.step_id} again.'
                    )
    if problems:
        raise ValueError(' '.join(problems))


class Plan(BaseModel):
    """Call this tool ONLY after you have finished exploring all target
    and source datasets. Every field must reflect your actual
    exploration findings.
    """

    data_understanding: str = Field(
        description=(
            'Narrative summary of what was learned during exploration. Must '
            'include: what the target dataset represents (domain, what each '
            'row is, key columns), what each source contains and how it '
            'relates to the target (joinable keys, overlapping columns, '
            'coverage), key relationships discovered between datasets, which '
            'missing values are genuinely non-existent in the real world and '
            'why, and web search applicability based on the domain. This '
            'field is the evidence base for the plan — planning decisions '
            'should trace back to observations documented here.'
        )
    )
    missing_value_summary: str = Field(
        description=(
            'Factual inventory of missing values in the target dataset. '
            'Must include: which columns have missing values and at what '
            'rates, column-level patterns (columns that go missing together), '
            'row-level patterns (contiguous row ranges or identifiable row '
            'groups where values are missing across multiple columns), and '
            'which missing values will not be recovered with a specific '
            'explanation why for each. This field describes the state of the '
            'data — recovery strategies belong in the steps.'
        )
    )
    steps: list[Step] = Field(
        description=(
            'Ordered list of recovery steps. Each step targets one or more '
            'columns with one strategy. Steps are ordered by recovery '
            'priority.'
        )
    )
    columns_not_filled: list[ColumnNotFilled] = Field(
        description=(
            "Every target column with missing values that is in no step's "
            'target_columns, each with its reason. A target column with '
            "missing values must be either in a step's target_columns or "
            'here. '
            'An empty list means every target column with missing values is '
            'in a step.'
        )
    )
    reasoning: str = Field(
        description=(
            'Explanation of why this plan is structured the way it is. '
            'Cover: why these strategies were chosen over other viable '
            'approaches, why this step ordering, why columns were grouped '
            'into steps this way, and any trade-offs or limitations '
            'acknowledged in the plan.'
        )
    )

    @model_validator(mode='after')
    def _check_steps_passed_checks(self, info: ValidationInfo) -> 'Plan':
        """Check that every step with a check tool passed its check."""
        _require_passing_checks(self.steps, info.context)
        return self

    @model_validator(mode='after')
    def _check_steps_dependencies(self, info: ValidationInfo) -> 'Plan':
        """Check that every step waits for the steps whose values it
        needs."""
        _require_dependencies(self.steps, info.context)
        return self


# ---------------------------------------------------------------------------
# The planner's plan with the fields code adds
# ---------------------------------------------------------------------------


# a subclass of Step, so it has every Step field and adds not_filled and
# the two dataset URIs below
class EnrichedStep(Step):
    """A planner step with the fields code adds once the planner agent loop
    returns the validated plan, the missing values its check tool found it
    leaves empty and the dataset URIs the dispatcher sets."""

    not_filled: list[NotFilled] = Field(
        description=(
            'One item per target column with the missing values the step '
            'leaves empty, copied from its check tool.'
        )
    )
    expected_confidence: float = Field(
        ge=0.0,
        le=1.0,
        description=(
            'How likely the values the step fills are right, from 0.0 to '
            '1.0, computed from its check tool counts.'
        ),
    )
    # the dataset the step reads and the one it writes, set by the step
    # dispatcher and added here, since the planner agent never needs to see
    # or populate them
    input_dataset_uri: Optional[str] = None
    output_dataset_uri: Optional[str] = None


# a subclass of Plan, so it has every Plan field
class EnrichedPlan(Plan):
    """The plan with every step enriched."""

    # the one field it changes, its steps are EnrichedStep instead of Step
    steps: list[EnrichedStep]  # type: ignore[assignment]


def enrich_plan(plan: Plan, plan_context: Optional[dict]) -> EnrichedPlan:
    """Build the enriched plan from the plan the planner agent loop
    returns, each step with the missing values its check found it leaves
    empty.

    Args:
        plan: The validated plan the planner wrote.
        plan_context: The plan context with the recorded check results,
            as find_step_check reads them.

    Returns:
        The plan as an EnrichedPlan, each step with its not_filled, e.g.
        [NotFilled(column="manager_name", cells_not_filled_count=13,
        causes={"target key not in source": 9, ...})].
    """
    enriched_steps = []
    for step in plan.steps:
        # the step id's current check, its newest passing one that is not
        # stale
        check = find_step_check(step, plan_context)
        # validation rejects a step without a passing check, so a step that
        # has none here is part of a forced plan, which skips validation;
        # its newest failed check, if any, gives the counts used for it
        if check is None and plan_context is not None:
            # go through the records of every check tool and keep the step
            # id's record with the highest call number, its newest check
            for records in plan_context['tool_call_results'].values():
                # skips an entry that is not a list of check records, the
                # same way _find_current_checks does
                if not isinstance(records, list):
                    continue
                for record in records:
                    # the tool's records hold the checks of every step id,
                    # so the records of other step ids are skipped
                    if record.get('step_id') != step.step_id:
                        continue
                    # this step id's first record, or a newer one than the
                    # record kept so far, becomes the kept record
                    if (
                        check is None
                        or record['call_number'] > check['call_number']
                    ):
                        check = record
        # a step with no check at all, which only a forced plan can hold,
        # counts as filling every missing value at the unverified confidence
        if check is None:
            not_filled = [
                NotFilled(column=column, cells_not_filled_count=0)
                for column in step.target_columns
            ]
            expected_confidence = UNVERIFIED_STEP_CONFIDENCE
        # one item per target column, also count 0 for a column the step
        # fills fully
        else:
            not_filled = [
                NotFilled(
                    column=column_result['column'],
                    cells_not_filled_count=column_result[
                        'cells_not_filled_count'
                    ],
                    causes=column_result.get('causes', {}),
                    # copied from the check, so the plan review page can mark
                    # this column's counts as estimates instead of exact ones
                    estimated=column_result.get('estimated', False),
                )
                for column_result in check['columns']
            ]
            # a passing check's confidence comes from how its known values
            # agree, and a failed check's values are not to be trusted at
            # all, which only happens in a forced plan that skips validation
            expected_confidence = (
                compute_check_confidence(
                    check['columns'],
                    use_rare_match_rule=step.strategy == 'source_join',
                )
                if check['result'] == 'passed'
                else 0.0
            )
        # the step's fields with not_filled and the confidence added; not
        # passing a plan context skips the validation the step already passed
        enriched_steps.append(
            EnrichedStep(
                **{
                    **step.model_dump(),
                    'not_filled': not_filled,
                    'expected_confidence': expected_confidence,
                }
            )
        )
    # the plan's fields with its steps replaced by the enriched steps, also
    # built without a plan context
    return EnrichedPlan(
        **plan.model_dump(exclude={'steps'}), steps=enriched_steps
    )
