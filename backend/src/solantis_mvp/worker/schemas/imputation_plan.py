from typing import Literal, Optional

from pydantic import BaseModel, Field


class ImputationStep(BaseModel):
    """A single imputation task: one strategy applied to one set of columns
    that share the same source relationship and can be filled independently
    of each other."""

    step_id: str = Field(
        description=(
            "Unique identifier for this step, e.g. 'step_1', 'step_2'. "
            'Must be referenced in depends_on by downstream steps.'
        )
    )
    description: str = Field(
        description=(
            'Clear, specific description of what this step does — what values '
            'are being recovered, from where, and how. A data engineer '
            "who reads only this field should understand the step's objective "
            'without needing other context. '
            'Describe the transformation rule — the columns, source, and '
            'matching logic — without referencing specific row IDs, expected '
            'values, or counts observed in the sample.'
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
    # TODO: Description must be edited once parallel steps are supported
    # [post MVP]
    depends_on: list[str] = Field(
        description=(
            'List of step_ids that must complete before this step can run. '
            'Steps are sequential — each step depends on the previous one. '
            'First step has an empty list.'
        )
    )
    source_context: str = Field(
        description=(
            'Specifies where the values come from and how to access them. '
            'For source-based strategies: name the source by its handle, '
            'the join key (target column and source column), and the source '
            'columns that contain the values to fill. '
            'For target-internal strategies: describe the deterministic '
            'pattern or column relationship used to derive values. '
            'For web-based strategies: name the entity to look up (e.g., a '
            'company), the target column that identifies each entity '
            'instance (e.g., company_name), and the query to retrieve '
            'information about the entity (e.g., headquarters country). '
            'This field must contain enough detail to fully specify the '
            'data access — a reader should be able to implement the step '
            'from this field alone. '
            'Observations about the source itself can be concrete; the '
            'source-to-target relationship must be described as a rule, '
            'not by enumerating specific row IDs or expected values from '
            'the sample.'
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
            'Example: for a step imputing column X from source column Y, '
            "'at least 90% of nulls in X on this step's input dataset are "
            'filled; every imputed value in X appears in source.Y; values '
            "non-null in X on this step's input dataset remain unchanged; "
            "column X dtype is unchanged'."
        )
    )

    revision_note: Optional[str] = Field(
        default=None,
        description=(
            'Leave empty on initial planning. Required when revising a plan '
            'after feedback — for modified steps explain what changed and why; '
            'for newly added steps explain why the step was added. Must '
            "reference the reviewer's feedback."
        ),
    )
    # TODO: change the description, this should be populated in full dataset
    # mode, but not in sample mode
    reuse_status: Optional[Literal['reuse', 'adapt', 'new']] = Field(
        default=None,
        description='Do not populate.',
    )
    input_dataset_uri: Optional[str] = Field(
        default=None,
        description='Do not populate.',
    )
    output_dataset_uri: Optional[str] = Field(
        default=None,
        description='Do not populate.',
    )
    existing_notebook_uri: Optional[str] = Field(
        default=None,
        description='Do not populate.',
    )


class ImputationPlan(BaseModel):
    """Call this tool ONLY after you have finished exploring all target and
    source datasets. Every field must reflect your actual exploration
    findings."""

    plan_mode: Literal['initial', 'fix', 'full_dataset'] = Field(
        default='initial',
        description='Do not populate.',
    )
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
    steps: list[ImputationStep] = Field(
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
    # TODO: change the description, this should be populated in full dataset
    # mode, but not in sample mode
    sample_plan_diff: Optional[str] = Field(
        default=None,
        description='Do not populate.',
    )
