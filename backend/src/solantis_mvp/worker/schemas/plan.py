"""Recovery plan and step schemas, one class per planning mode,
joined in Pydantic discriminated unions.

- BaseRecoveryPlan: shared base of the two plans.
- SampleRecoveryStep / SampleRecoveryPlan: emitted by the sample
  planner.
- FullDatasetRecoveryStep / FullDatasetRecoveryPlan: emitted by
  the full-dataset planner after adapting a SampleRecoveryPlan.

StepUnion / PlanUnion are Annotated discriminated unions keyed by
the `step_type` and `plan_type` literals on each subclass.
"""

from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field, ValidationInfo, model_validator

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


# ---------------------------------------------------------------------------
# Plan base
# ---------------------------------------------------------------------------


class BaseRecoveryPlan(BaseModel):
    """Shared base for recovery plan variants."""

    pass


# ---------------------------------------------------------------------------
# Shared step fields
# ---------------------------------------------------------------------------

# --- Identification ---
StepId = Annotated[
    str,
    Field(
        description=(
            "Unique identifier for this step, e.g. 'step_1', 'step_2'. "
            'Must be referenced in depends_on by downstream steps.'
        )
    ),
]

# --- Dependency (DAG) ---
DependsOn = Annotated[
    list[str],
    Field(
        description=(
            'List of step_ids that must complete before this step can run. '
            'Root steps (no prerequisites) have an empty list, and a step '
            'with prerequisites lists exactly one step_id. Steps whose '
            'dependency lists do not overlap run in parallel. '
            'When two steps do not need to run in sequence, do not chain '
            'them: either give them the same predecessor so they run in '
            'parallel after it, or leave both with no predecessor so they '
            'run in parallel from the start.'
        )
    ),
]

# --- Scope ---
TargetColumns = Annotated[
    list[str],
    Field(
        description=(
            'Exact column names in the target dataset that this step will '
            'fill. A column may appear in multiple steps if different subsets '
            'of its missing values require different strategies — later steps '
            'handle what earlier steps could not fill. If two columns require '
            'different strategies, they belong in separate steps.'
        )
    ),
]

# --- Observation ---
SampleObservations = Annotated[
    str,
    Field(
        description=(
            'What you observed in the sample about the missing values '
            'this step will fill: which rows, IDs, specific values, '
            'counts, patterns you noticed. Record facts, not rules.'
        )
    ),
]
SourceObservations = Annotated[
    str,
    Field(
        description=(
            'Evidence from exploration that the source can supply the '
            'values this step needs — the concrete facts that justify '
            'your choice of source and method. Record facts, not rules.'
        )
    ),
]

# --- Sources ---
SourceHandle = Annotated[
    str,
    Field(
        description=(
            'Identifies the data source for this step. For source-based '
            'strategies: use the semantic handle of the source dataset. '
            'For target-internal strategies: "target_internal". '
            'For web-based strategies: "public_web".'
        )
    ),
]
SourceColumns = Annotated[
    list[str],
    Field(
        description=(
            'Where the recovered values come from. For a join with a '
            'source table, name the columns of that table holding the '
            'values to recover. For a fill from within the target itself, '
            'name the target columns the values are copied from. Do not '
            'list the columns used to match rows, those belong in '
            'retrieval_procedure. Leave empty only for web lookup.'
        ),
    ),
]

# --- Web lookup ---
WebLookup = Annotated[
    Optional[WebLookupSpec],
    Field(
        description=(
            'How this step retrieves its values from the web. Set it only '
            'when the strategy is web_lookup. One web lookup step fills all '
            'its target columns from the same lookup, meaning the same key '
            'columns, source and request. The target columns differ only '
            'in what is read from the response, and extract_instructions '
            'says that for each column. Put target columns that need a '
            'different key, source or request in separate steps.'
        )
    ),
]

# --- Revision (optional on sample steps; required on full dataset steps) ---
SampleRevisionNote = Annotated[
    Optional[str],
    Field(
        description=(
            'Leave empty on initial sample planning. Populate when '
            'revising a sample plan after reviewer feedback — for '
            'modified steps, explain what changed and why; for newly '
            'added steps, explain why the step was added.'
        ),
    ),
]

# --- System-populated URIs (do not populate) ---
InputDatasetUri = Annotated[
    Optional[str], Field(description='Do not populate.')
]
OutputDatasetUri = Annotated[
    Optional[str], Field(description='Do not populate.')
]


def _check_extract_instruction_columns(
    target_columns: list[str], web_lookup: Optional[WebLookupSpec]
) -> None:
    """Check that a web lookup step has one instruction per target column.

    Args:
        target_columns: The step's target columns, e.g. ["city"].
        web_lookup: The step's web lookup spec, or None for other steps.

    Returns:
        None.

    Raises:
        ValueError: If the keys of `extract_instructions` differ from
            `target_columns`, in any order, e.g. an instruction for
            "town" in a step that fills "city".
    """
    if web_lookup is None:
        return
    # compared as sets, so the order of the columns does not matter
    if set(web_lookup.extract_instructions) != set(target_columns):
        raise ValueError(
            'web_lookup.extract_instructions holds one instruction per '
            'target column, keyed by the column name. target_columns is '
            f'{sorted(target_columns)}, but extract_instructions has keys '
            f'{sorted(web_lookup.extract_instructions)}.'
        )


def _check_step_columns(
    target_columns: list[str],
    web_lookup: Optional[WebLookupSpec],
    plan_context: Optional[dict],
) -> None:
    """Check a step's columns against the dataset the plan is for.

    Args:
        target_columns: The step's target columns, e.g. ["city"].
        web_lookup: The step's web lookup spec, or None for other steps.
        plan_context: The dataset's columns and its columns with missing
            values, e.g. {"dataset_columns": ["name", "city"],
            "columns_with_missing_values": ["city"]}; None when the plan
            is built without it, e.g. in code, and then nothing is checked.

    Returns:
        None.

    Raises:
        ValueError: If a target column is not in the dataset or has no
            missing values, or a key column is not in the dataset, e.g.
            "target column 'founded_year' is not in the dataset. The
            dataset has the columns ['name', 'city']."
    """
    if plan_context is None:
        return
    dataset_columns = plan_context['dataset_columns']
    columns_with_missing_values = plan_context['columns_with_missing_values']
    key_columns = web_lookup.key_columns if web_lookup else []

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
    if problems:
        raise ValueError(' '.join(problems))


# ---------------------------------------------------------------------------
# Sample variants
# ---------------------------------------------------------------------------


class SampleRecoveryStep(BaseModel):
    """Recovery step produced by the sample planner.

    Describes a single recovery task — one strategy applied to one
    set of columns sharing the same source relationship — based on
    exploration of the representative sample.
    """

    # --- Identification ---
    step_id: StepId

    # --- Dependency (DAG) ---
    depends_on: DependsOn

    step_type: Literal['sample'] = 'sample'

    # --- Scope ---
    target_columns: TargetColumns

    # --- Observation ---
    sample_observations: SampleObservations
    source_observations: SourceObservations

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
            'specific facts from the sample. '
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
    source_handle: SourceHandle
    source_columns: SourceColumns = Field(default_factory=list)

    # --- Mechanics ---
    strategy: str = Field(
        description=(
            'The recovery approach for this step. Must be a deterministic '
            'value recovery method — never statistical estimation. Examples: '
            "'key_join_source' (join source data on a shared key), "
            "'target_internal_propagation' (copy values from matching rows "
            "within the target), 'column_derivation' (derive from other "
            "columns via known relationship), 'web_lookup' (retrieve factual "
            'data from the web). Name the approach specifically enough that '
            'a data engineer knows what to implement.'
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
            'web_lookup field holds the details of how the lookup is '
            'performed and is required for every web-based step. '
            'Do not cite sample values or restate the rule — describe '
            'the retrieval strategy.'
        )
    )

    # --- Web lookup ---
    web_lookup: WebLookup = None

    # --- Judgment ---
    expected_confidence: float = Field(
        ge=0.0,
        le=1.0,
        description=(
            'Probability the recovered values will be correct, on a 0.0–1.0 '
            'scale. Assess two factors and take the lower of the two: '
            'determinism — how unambiguous is the mapping from source '
            'information to recovered value? Is there exactly one correct '
            'answer, or does it require interpretation? '
            'and coverage — does the method produce correct results '
            'consistently across all observable cases in the data, or are '
            'there known gaps or exceptions? '
            'Anchor your value to the rubric: '
            '0.95+ when one correct answer is derivable with certainty and '
            'the method is verified across all observable cases; '
            '0.80–0.95 when sound but with some ambiguity, assumptions, or '
            'incomplete coverage; '
            '0.60–0.80 when relying on inference or patterns with known '
            'exceptions; '
            '0.40–0.60 when largely speculative but still grounded in some '
            'observable signal. '
            'Be honest — inflated confidence misleads downstream evaluation.'
        ),
    )

    # --- Revision ---
    revision_note: SampleRevisionNote = None

    # --- System-populated URIs (do not populate) ---
    input_dataset_uri: InputDatasetUri = None
    output_dataset_uri: OutputDatasetUri = None

    @model_validator(mode='after')
    def _check_web_lookup(self) -> 'SampleRecoveryStep':
        """Check the web lookup spec against the step's target columns.

        Returns:
            The step, when the spec has one instruction per target column.
        """
        _check_extract_instruction_columns(self.target_columns, self.web_lookup)
        return self

    @model_validator(mode='after')
    def _check_columns(self, info: ValidationInfo) -> 'SampleRecoveryStep':
        """Check the step's columns against the dataset the plan is for.

        Args:
            info: Pydantic's validation info; its context is the dataset's
                columns the planner passes to model_validate, or None.

        Returns:
            The step, when its target and key columns suit the dataset.
        """
        # check that each target column is in the dataset and has missing
        # values, and that each web lookup key column is in the dataset
        _check_step_columns(self.target_columns, self.web_lookup, info.context)
        return self


class SampleRecoveryPlan(BaseRecoveryPlan):
    """Call this tool ONLY after you have finished exploring all target
    and source datasets. Every field must reflect your actual
    exploration findings.
    """

    plan_type: Literal['sample'] = 'sample'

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
    steps: list[SampleRecoveryStep] = Field(
        description=(
            'Ordered list of recovery steps. Each step targets one or more '
            'columns with one strategy. Steps are ordered by recovery '
            'priority.'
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


# ---------------------------------------------------------------------------
# Full dataset variants
# ---------------------------------------------------------------------------


class FullDatasetRecoveryStep(BaseModel):
    """Recovery step in a full dataset plan.

    One recovery step applied to the full target dataset, adapted
    from a step in the sample plan. Rewrite rule, strategy,
    retrieval_procedure, validation_criteria, and expected_confidence
    only when the full dataset exploration results invalidate the step
    as written, or when the sample version contains values, IDs, or
    counts that do not generalize. Otherwise leave them as they are.
    Every step must declare a reuse_status and a revision_note
    explaining the reuse decision.
    """

    # --- Identification ---
    step_id: StepId

    # --- Revision (required on this variant) ---
    reuse_status: Literal['reuse', 'adapt', 'new'] = Field(
        description=(
            'Whether this step is kept from the sample plan, adapted from '
            'a sample-plan step, or newly added. '
            '"reuse": the sample step applies as-is to the full dataset; '
            'no content fields were changed. '
            '"adapt": one or more content fields were rewritten because '
            'full dataset evidence required it, or to strip sample '
            'specifics from the text. '
            '"new": no sample step addresses the null pattern this step '
            'fills, so a step had to be added to cover it. '
            'Keep the step_id from the sample plan for "reuse" and "adapt"; '
            'assign a fresh step_id for "new". '
            'Prefer "adapt" over "new" when both are viable — adding a new '
            'step is more expensive than adapting one.'
        )
    )
    revision_note: str = Field(
        description=(
            'Required for every step. A short explanation of the reuse '
            'decision for this step. '
            'For reuse_status="reuse": one sentence stating why the step '
            'can be reused on the full dataset, referencing the full '
            'dataset evidence that confirmed the step. '
            'For reuse_status="adapt": one or two sentences stating what '
            'changed in this step and why, referencing the full dataset '
            'evidence that triggered the change. '
            'For reuse_status="new": one or two sentences stating why the '
            'step was added, what null pattern it addresses, and why no '
            'existing step could be adapted to cover it.'
        )
    )

    # --- Dependency (DAG) ---
    depends_on: DependsOn

    step_type: Literal['full_dataset'] = 'full_dataset'

    # --- Scope ---
    target_columns: TargetColumns

    # --- Observation ---
    sample_observations: SampleObservations
    source_observations: SourceObservations

    # --- Generalization ---
    rule: str = Field(
        description=(
            'A rule names the target column with missing values, where the '
            'correct values can be found, and what connects the two '
            '(shared key, matching value, formula, identifier). It states '
            'the general relationship and does not include specific facts. '
            "Rewrite the step's rule only when full dataset "
            'exploration shows the rule no longer holds on the '
            'full dataset, or when the rule text contains row IDs, counts, '
            'or specific values from the sample; otherwise keep it as is.'
        )
    )

    # --- Sources ---
    source_handle: SourceHandle
    source_columns: SourceColumns = Field(default_factory=list)

    # --- Mechanics ---
    strategy: str = Field(
        description=(
            'A strategy names the deterministic value recovery method for '
            'this step (never statistical estimation). Name it specifically '
            'enough that a data engineer would know how to implement it. '
            "Rewrite the step's strategy only when full dataset exploration "
            'shows the original strategy no longer fits, or when the '
            'strategy text contains row IDs, counts, or specific values '
            'from the sample; otherwise keep it as is.'
        )
    )
    retrieval_procedure: str = Field(
        description=(
            'How to retrieve the fill values from the source and apply '
            'them to the target. For source-based retrieval: the join '
            'type, keys, and fill columns. For target-internal retrieval: '
            'the match column and the column copied (or the formula). For '
            'web-based retrieval: one high-level sentence that names the '
            'source, what is looked up there and by which key. For '
            'example, "Query the REST Countries API for each country\'s '
            'capital by its country code.", "Open each species\' Wikipedia '
            'page for its conservation status by its scientific name." or '
            '"Search the web for the city each airport serves by its '
            'airport code." Give only this one sentence here. The '
            'web_lookup field holds the details of how the lookup is '
            'performed and is required for every web-based step. '
            'Do not restate the rule. '
            "Rewrite the step's retrieval_procedure only when full dataset "
            'exploration shows the procedure no longer works as written, '
            'or when the procedure text contains row IDs, counts, or '
            'specific values from the sample; otherwise keep it as is.'
        )
    )

    # --- Web lookup ---
    web_lookup: WebLookup = None

    # --- Judgment ---
    expected_confidence: float = Field(
        ge=0.0,
        le=1.0,
        description=(
            'Probability the recovered values will be correct, on a 0.0–1.0 '
            'scale. Assess two factors and take the lower of the two: '
            'determinism — how unambiguous is the mapping from source '
            'information to recovered value? Is there exactly one correct '
            'answer, or does it require interpretation? '
            'and coverage — does the method produce correct results '
            'consistently across all observable cases in the data, or are '
            'there known gaps or exceptions? '
            'Anchor your value to the rubric: '
            '0.95+ when one correct answer is derivable with certainty and '
            'the method is verified across all observable cases; '
            '0.80–0.95 when sound but with some ambiguity, assumptions, or '
            'incomplete coverage; '
            '0.60–0.80 when relying on inference or patterns with known '
            'exceptions; '
            '0.40–0.60 when largely speculative but still grounded in some '
            'observable signal. '
            'Be honest — inflated confidence misleads downstream evaluation. '
            "Rewrite the step's expected_confidence only when full dataset "
            'exploration shifts determinism or coverage into a different '
            'rubric band; otherwise keep it as is.'
        ),
    )

    # --- Verification ---
    validation_criteria: str = Field(
        description=(
            "Concrete checks for this step's output, written as conditions "
            'that translate directly to Python asserts. Use proportions '
            'never absolute counts — measured per target column against '
            'the nulls remaining in that column when this step starts, '
            'after earlier dependent steps have run. Include at minimum: '
            'completeness (proportion filled), correctness (a structural '
            'property filled values must satisfy), and safety (non-null '
            'values and column types unchanged). '
            "Rewrite the step's validation_criteria only when the checks "
            "no longer match this step's rule, strategy, "
            'retrieval_procedure, or expected_confidence, when the '
            'criteria text contains specific values from the sample, for '
            'example row IDs or counts, or when the proportion of nulls '
            'this step can fill at full scale differs from the sample '
            'plan; otherwise keep it as is.'
        )
    )

    # --- System-populated URIs (do not populate) ---
    input_dataset_uri: InputDatasetUri = None
    output_dataset_uri: OutputDatasetUri = None

    @model_validator(mode='after')
    def _check_web_lookup(self) -> 'FullDatasetRecoveryStep':
        """Check the web lookup spec against the step's target columns.

        Returns:
            The step, when the spec has one instruction per target column.
        """
        _check_extract_instruction_columns(self.target_columns, self.web_lookup)
        return self


class FullDatasetRecoveryPlan(BaseRecoveryPlan):
    """Call this tool ONLY after you have finished exploring the full
    dataset and reviewing each field of the sample plan against what
    exploration showed. Every field must reflect your actual findings
    and decisions.
    """

    plan_type: Literal['full_dataset'] = 'full_dataset'

    data_understanding: str = Field(
        description=(
            "Adapt the sample plan's data_understanding rather than "
            'rewriting it from scratch. Keep what the sample plan got '
            'right. Where the full dataset shows something different, '
            'rewrite what is wrong, extend what is incomplete, and add '
            'what the sample plan did not surface. Remove specific values '
            'from the sample that do not generalize to the full dataset, '
            'for example row IDs or counts.'
        )
    )
    missing_value_summary: str = Field(
        description=(
            "Adapt the sample plan's missing_value_summary rather than "
            'rewriting it from scratch. Keep what the sample plan got '
            'right. Where the full dataset shows different null patterns, '
            'rewrite what is wrong, extend what is incomplete, and add '
            'what the sample plan did not surface. Remove specific values '
            'from the sample that do not generalize to the full dataset, '
            'for example row IDs or counts.'
        )
    )
    steps: list[FullDatasetRecoveryStep] = Field(
        description=(
            'List of recovery steps, each applying one strategy to one or '
            'more columns. Every sample step must appear in the list, either '
            'reused or adapted. If the full dataset shows a null pattern that '
            'no sample step covers, add a new step for it.'
        )
    )
    reasoning: str = Field(
        description=(
            "Adapt the sample plan's reasoning to justify the plan you "
            'have written. Keep what still holds; revise where the plan '
            'changed; add justification for any new steps. Remove '
            'sample-specific details, for example row IDs or counts.'
        )
    )
    sample_plan_diff: str = Field(
        description=(
            'Summary of how this plan differs from the sample plan. '
            'First list substantive changes to data_understanding, '
            'missing_value_summary, or reasoning, then list all step '
            'changes (adapted and new). If nothing changed substantively, '
            'write "No changes" followed by a short justification of why '
            'the sample plan applied to the full dataset unchanged.'
        )
    )


# ---------------------------------------------------------------------------
# Discriminated unions
# ---------------------------------------------------------------------------


StepUnion = Annotated[
    Union[SampleRecoveryStep, FullDatasetRecoveryStep],
    Field(discriminator='step_type'),
]

PlanUnion = Annotated[
    Union[SampleRecoveryPlan, FullDatasetRecoveryPlan],
    Field(discriminator='plan_type'),
]
