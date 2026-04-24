"""Imputation plan and step schemas, split into base + mode-specific
subclasses with Pydantic discriminated unions.

- BaseImputationStep / BaseImputationPlan: shared fields.
- SampleImputationStep / SampleImputationPlan: emitted by the sample
  planner.
- FullDatasetImputationStep / FullDatasetImputationPlan: emitted by
  the full-dataset planner after adapting a SampleImputationPlan.

StepUnion / PlanUnion are Annotated discriminated unions keyed by
the `step_type` and `plan_type` literals on each subclass.
"""

from typing import Literal, Optional

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Base classes (shared fields)
# ---------------------------------------------------------------------------


class BaseImputationStep(BaseModel):
    """Shared fields for an imputation step across planning modes."""

    # --- Identification ---
    step_id: str = Field(
        description=(
            "Unique identifier for this step, e.g. 'step_1', 'step_2'. "
            'Must be referenced in depends_on by downstream steps.'
        )
    )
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
    sample_observations: str = Field(
        description=(
            'What you observed in the sample about the missing values '
            'this step will fill: which rows, IDs, specific values, '
            'counts, patterns you noticed. Record facts, not rules.'
        )
    )
    source_observations: str = Field(
        description=(
            'Evidence from exploration that the source can supply the '
            'values this step needs — the concrete facts that justify '
            'your choice of source and method. Record facts, not rules.'
        )
    )

    source_handle: str = Field(
        description=(
            'Identifies the data source for this step. For source-based '
            'strategies: use the semantic handle of the source dataset. '
            'For target-internal strategies: "target_internal". '
            'For web-based strategies: "web_lookup".'
        )
    )

    # --- Dependency (DAG) ---
    depends_on: list[str] = Field(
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
    )

    # --- Revision (optional on base; required on FullDatasetImputationStep) ---
    revision_note: Optional[str] = Field(
        default=None,
        description=(
            'Leave empty on initial sample planning. Populate when '
            'revising a sample plan after reviewer feedback — for '
            'modified steps, explain what changed and why; for newly '
            'added steps, explain why the step was added.'
        ),
    )

    # --- System-populated URIs (do not populate) ---
    input_dataset_uri: Optional[str] = Field(
        default=None,
        description='Do not populate.',
    )
    output_dataset_uri: Optional[str] = Field(
        default=None,
        description='Do not populate.',
    )


class BaseImputationPlan(BaseModel):
    """Shared base for imputation plan variants."""

    pass


# ---------------------------------------------------------------------------
# Sample variants
# ---------------------------------------------------------------------------


class SampleImputationStep(BaseImputationStep):
    """Imputation step produced by the sample planner.

    Describes a single imputation task — one strategy applied to one
    set of columns sharing the same source relationship — based on
    exploration of the representative sample.
    """

    step_type: Literal['sample'] = 'sample'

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

    # --- Mechanics ---
    strategy: str = Field(
        description=(
            'The imputation approach for this step. Must be a deterministic '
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
            'For web-based strategies: the search query constructed '
            'from an identifier column in the target, how to parse the '
            'fill value from the result, and how the parsed value is '
            'written into the target column. '
            'Do not cite sample values or restate the rule — describe '
            'the retrieval strategy.'
        )
    )

    # --- Judgment ---
    expected_confidence: Literal['high', 'medium', 'low'] = Field(
        description=(
            'How certain the recovered values will be correct. Assess two '
            'factors and take the lower of the two: '
            '(1) Determinism — how unambiguous is the mapping from source '
            'information to imputed value? Is there exactly one correct '
            'answer, or does it require interpretation? '
            '(2) Coverage — does the method produce correct results '
            'consistently across all observable cases in the data, or are '
            'there known gaps or exceptions? '
            "'high': one correct answer derivable with certainty, method "
            'verified against all observable cases. '
            "'medium': method is sound but involves some ambiguity, "
            'assumptions, or incomplete coverage. '
            "'low': method relies on inference, external data of uncertain "
            'quality, or patterns with known exceptions. '
            'Be honest — inflated confidence misleads downstream evaluation.'
        )
    )

    # --- Verification ---
    validation_criteria: str = Field(
        description=(
            "Concrete validation checks for this step's output, written as "
            'conditions that can be directly translated into assert statements '
            'in Python. Each check must reference specific column names and '
            'expected outcomes. '
            'Use proportions in any quantitative check, never absolute counts '
            "— e.g. '≥90% of nulls in X filled', not 'at least 45 rows of X "
            "filled'. "
            'Proportions are measured per target column, against the nulls in '
            "that column on the step's input dataset. "
            'Include at minimum: '
            '(1) completeness — the proportion of the nulls in the target '
            "column on the step's input dataset that should end up non-null, "
            '(2) correctness — a structural property imputed values must '
            'satisfy (e.g. membership in a source column, a deterministic '
            'relationship), '
            "(3) safety — values non-null in the target column on the step's "
            'input dataset remain unchanged, and column types are unchanged. '
            'Do not cite sample values or restate the rule. '
            'Example: for a step imputing column X from source column Y, '
            "'at least 90% of nulls in X on this step's input dataset are "
            'filled; every imputed value in X appears in source.Y; values '
            "non-null in X on this step's input dataset remain unchanged; "
            "column X dtype is unchanged'."
        )
    )


class SampleImputationPlan(BaseImputationPlan):
    """Plan emitted by the sample planner.

    Call this tool ONLY after you have finished exploring all target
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
            'which missing values will not be imputed with a specific '
            'explanation why for each. This field describes the state of the '
            'data — recovery strategies belong in the steps.'
        )
    )
    steps: list[SampleImputationStep] = Field(
        description=(
            'Ordered list of imputation steps. Each step targets one or more '
            'columns with one strategy. Steps are ordered by imputation '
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
