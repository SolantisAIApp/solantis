"""Recovery plan and step schemas.

Steps vary along two axes. The planning mode is the class itself: a
sample step is written from the representative sample, and a full
dataset step adapts one for the full run. `step_kind` is how the step
runs: a novel step is prose an engineer implements, an operator step
is parameters an operator runs.

- BaseRecoveryPlan: shared base of the two plans.
- SampleNovelStep / FullDatasetNovelStep: prose steps.
- SampleOperatorStep / FullDatasetOperatorStep: operator steps.
- SampleRecoveryPlan / FullDatasetRecoveryPlan: the plans, holding
  novel steps.

StepUnion is a plain union of the novel steps, resolved by the fields
each class requires. PlanUnion is an Annotated discriminated union
keyed by the `plan_type` literal on each plan.
"""

from typing import Annotated, Literal, Optional, Union

from pydantic import BaseModel, Field, model_validator

from solantis_mvp.worker.constants import PUBLIC_WEB_HANDLE

# TODO(#575): re-import OperatorName with the RelatedOperators type
from solantis_operators.registry import OperatorParams
from solantis_operators.shared.row_filter import RowCondition
from solantis_operators.target_inference.params import MIN_SUPPORT_ROWS
from solantis_operators.web_lookup.params import WebAccessMethod

# ---------------------------------------------------------------------------
# Plan base
# ---------------------------------------------------------------------------


class BaseRecoveryPlan(BaseModel):
    """Shared base for the sample and full dataset recovery plans."""

    pass


# ---------------------------------------------------------------------------
# Web source
# ---------------------------------------------------------------------------


class WebSource(BaseModel):
    """A website or API a step retrieves values from.

    Each must be a full URL that returns the data itself over HTTP and
    is reachable without a login. Give the address the answer sits at,
    not the homepage of the site holding it.
    """

    url: Optional[str] = Field(
        default=None,
        description=(
            'A fixed address, fetched once and in full so that '
            'everything it returns is available to every missing row. '
            'Give the address of the resource itself, not a page '
            'linking to it, and no placeholders — those belong in '
            'url_template. Set either url or url_template, never both.'
        ),
    )
    url_template: Optional[str] = Field(
        default=None,
        description=(
            'A URL with target column names in braces, used when the '
            'address depends on values in the row, for example '
            "'https://api.postcodes.io/postcodes?q={address_line}'. "
            'Each name in braces must match a target column exactly, '
            'because the engineer substitutes the column values by '
            'name. One URL is built per distinct combination of those '
            'values, never one per row. Only if the source needs a '
            'key, which should be rare, write {api_key} where it '
            'expects it. That is the one placeholder that is not a '
            'column. Set either url_template or url, never both.'
        ),
    )
    access_method: WebAccessMethod = Field(
        description=(
            'How the source is read. download fetches a file and loads '
            'it as a table, so the URL must return the file itself. '
            'api_query fetches a URL that answers with json. page '
            'fetches a web page and reads the value out of its text. '
            'Prefer download or api_query whenever a source offers '
            'structured data, because reading text is the least '
            'precise of the three.'
        )
    )
    purpose: str = Field(
        description=(
            'What this source provides and which target columns it '
            'helps fill. An engineer who has never seen this source '
            'must be able to tell from it what to look for in the '
            "response to fill the step's missing values."
        )
    )
    api_key_env: Optional[str] = Field(
        default=None,
        description=(
            'Normally this is empty. A source that needs a key is the '
            'last resort, reached only after checking that no source '
            'without one publishes the value and that no other '
            'strategy can recover it, because a key the run does not '
            'provide makes the step fail. Then give the name of the '
            'environment variable holding it, for example '
            "'OPENCAGE_API_KEY', never the key itself, and only a name "
            'the run provides. Write {api_key} into url_template where '
            'the key belongs.'
        ),
    )


# ---------------------------------------------------------------------------
# Shared step fields
# ---------------------------------------------------------------------------

# --- All step classes ---
StepId = Annotated[
    str,
    Field(
        description=(
            "Unique identifier for this step, e.g. 'step_1', 'step_2'. "
            'Must be referenced in depends_on by downstream steps.'
        )
    ),
]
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
RowFilter = Annotated[
    list[RowCondition],
    Field(
        description=(
            'Conditions that narrow which rows this step fills, all of '
            'which must hold for a row to be in scope. Usually it is '
            'empty, because a step applies to every row where its '
            'target columns are missing. Add conditions when the step '
            'only works on part of those rows. For example, a tax rate '
            'that can be recovered for business accounts but not for '
            'private ones needs a condition on account_type, and a '
            'lookup that matches rows on their postcode needs one on '
            'postcode being present.'
        ),
    ),
]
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
SourceHandles = Annotated[
    list[str],
    Field(
        min_length=1,
        description=(
            'Identifies the data sources for this step. For source-based '
            'strategies: use the semantic handles of the source datasets. '
            'For target-internal strategies: "target_internal". '
            'For web-based strategies: "public_web".'
        ),
    ),
]
InputDatasetUri = Annotated[
    Optional[str], Field(description='Do not populate.')
]
OutputDatasetUri = Annotated[
    Optional[str], Field(description='Do not populate.')
]

# --- Novel steps, both modes ---
SourceColumns = Annotated[
    list[str],
    Field(
        description=(
            'Where the recovered values come from. For a join with a '
            'source table, name the columns of that table holding the '
            'values to recover. For a fill from within the target itself, '
            'name the target columns the values are copied from. Do not '
            'list the columns used to match rows, those belong in '
            'retrieval_procedure. Leave empty when no column holds the '
            'value, as for a web lookup or a value computed from a '
            'formula.'
        ),
    ),
]
WebSources = Annotated[
    list[WebSource],
    Field(
        description=(
            'The web sources this step reads from. Required when '
            '"public_web" is in source_handles and empty otherwise. '
            'One entry is usual. Add more only when a single address '
            'does not cover every missing row but others must be used '
            'in addition to it.'
        ),
    ),
]
# TODO(#575): commented out until the operator catalog reaches the
# planner. Without it the planner cannot tell what an operator does
# beyond the glosses in strategy, so listing them adds no judgment.
# Uncomment, with its description, once #575 is implemented.
# RelatedOperators = Annotated[
#     list[OperatorName],
#     Field(
#         description=(
#             'The operators this step adapts or combines, if any. An '
#             'operator is a tested function in the operator library that '
#             'implements one known recovery strategy. An engineer '
#             'implementing this step starts from the code of the '
#             'operators listed here, follows the strategy field for how '
#             'to adapt or combine them, and follows retrieval_procedure '
#             'for how the values are retrieved and written into the '
#             'target. Every operator listed here is also named in the '
#             'strategy field, and every operator named there is listed '
#             'here. Each operator recovers values in one way. '
#             'source_join matches target rows to rows of one or more '
#             'uploaded sources on equal key columns and copies a source '
#             'column. target_lookup copies the value from other target '
#             'rows holding the same key. target_inference fills with the '
#             'value most target rows sharing the same feature values '
#             'hold. target_compute calculates the value from other '
#             'columns of the same row with a formula. web_lookup fetches '
#             'a URL, fixed or built from row values, and selects the '
#             'value out of the response. Check these before writing a '
#             'step from scratch, because starting from an operator saves '
#             'work. '
#             'A step adapts one operator when it recovers values the way '
#             'that operator does, from the same kind of source and '
#             'matching a missing row to its value in the same way, and '
#             "differs only in a detail the operator's parameters cannot "
#             'express. For example, a step that joins the customers '
#             'source onto the target on customer_id, where the target '
#             "writes the id as 'C-00042' and the source as 42, adapts "
#             'source_join: it is still an equality join that copies a '
#             'source column, and only the key has to be normalized '
#             'before matching. strategy names the operator and the '
#             'detail that differs. retrieval_procedure gives the full '
#             'mechanics for this step — the join keys, the columns '
#             'copied, and the extra step the adaptation needs, such as '
#             'normalizing the key before matching. '
#             'A step combines several operators when it runs them one '
#             'after another, each on the output of the one before. For '
#             'example, source_join brings an exchange rate beside each '
#             'row and target_compute multiplies the amount by it. List '
#             'them in the order they run. strategy names the operators '
#             'in order and how they connect. retrieval_procedure gives '
#             'the mechanics of each stage in that order. '
#             'Leave the list empty when no operator recovers values the '
#             'way this step does. The engineer then implements the step '
#             'from strategy and retrieval_procedure alone.'
#         ),
#     ),
# ]

# --- Operator steps, both modes ---
StepParams = Annotated[
    OperatorParams,
    Field(
        description=(
            'The operator to run and the parameters it needs to run this '
            'step. params.operator picks the operator, and each '
            'operator defines the parameters that go with it.'
        )
    ),
]

# --- Reuse decision ---
# how a full dataset step relates to the sample step it came from
ReuseStatus = Literal['reuse', 'adapt', 'new']

# --- Sample steps, novel and operator ---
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


# ---------------------------------------------------------------------------
# Sample variants
# ---------------------------------------------------------------------------


def _check_web_sources(
    source_handles: list[str],
    web_sources: list[WebSource],
) -> None:
    """Check the web sources of a step against the handles it names.

    Args:
        source_handles: Handles the step draws its values from.
        web_sources: Web sources the step declares.

    Raises:
        ValueError: When the step names public_web without a web
            source, or declares one without naming public_web.
    """
    names_web = PUBLIC_WEB_HANDLE in source_handles
    if names_web and not web_sources:
        raise ValueError(
            f'a step naming {PUBLIC_WEB_HANDLE!r} in source_handles '
            'must declare the web sources it reads from'
        )
    if web_sources and not names_web:
        raise ValueError(
            'a step declaring web_sources must name '
            f'{PUBLIC_WEB_HANDLE!r} in source_handles'
        )


class SampleNovelStep(BaseModel):
    """Recovery step produced by the planning agent from the sample.

    Describes a single recovery task — one strategy applied to one
    set of columns sharing the same source relationship — based on
    exploration of the representative sample. An engineer implements
    it from the prose fields.
    """

    # --- Identification ---
    step_id: StepId

    # --- Dependency (DAG) ---
    depends_on: DependsOn

    # TODO(#576): describe this field once a plan accepts both kinds and
    # the planner has to choose between them
    step_kind: Literal['novel'] = 'novel'

    # --- Scope ---
    target_columns: TargetColumns
    row_filter: RowFilter = Field(default_factory=list)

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
    source_handles: SourceHandles
    source_columns: SourceColumns = Field(default_factory=list)

    # --- Mechanics ---
    # TODO(#577): once the planner sees the operator catalog and can plan
    # operator steps, have strategy state how the listed operators are
    # adapted or combined, or first why none fits and then the approach
    strategy: str = Field(
        description=(
            'The recovery approach for this step. Must be a deterministic '
            'value recovery method — never statistical estimation. Examples: '
            "'source_join' (join source data on a shared key), "
            "'target_lookup' (copy values from matching rows "
            "within the target), 'target_compute' (derive from other "
            "columns via known relationship), 'target_inference' (fill with "
            'the value most rows sharing the same feature values hold, only '
            f'when at least {MIN_SUPPORT_ROWS} of them hold a value and 80% '
            'of those agree), '
            "'web_lookup' (retrieve factual "
            'data from the web). Name the approach specifically enough that '
            'an engineer knows what to implement.'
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
            'For web-based strategies: on a high level, which source is '
            'queried and what is looked up there, how to parse the fill '
            'value from the response, and how the parsed value is '
            'written into the target column. Name the source; do not '
            'write a URL or URL template here, those belong in '
            'web_sources. '
            'Do not cite sample values or restate the rule — describe '
            'the retrieval strategy.'
        )
    )
    # TODO(#575): uncomment with the RelatedOperators type above
    # related_operators: RelatedOperators = Field(default_factory=list)

    # --- Web sources ---
    web_sources: WebSources = Field(default_factory=list)

    # --- Verification ---
    # TODO(#573): render the globally applied checks into the planner
    # user prompt, so this description can drop its copy of them
    validation_criteria: list[str] = Field(
        min_length=1,
        description=(
            "Concrete validation checks for this step's output, written as "
            'conditions that can be directly translated into assert statements '
            'in Python. One entry per check, each a single statement. Each '
            'check must reference specific column names and expected '
            'outcomes. '
            'Include at minimum: '
            '(1) completeness — the proportion of the nulls in the target '
            "column on the step's input dataset that should end up non-null, "
            '(2) correctness — a structural property filled values must '
            'satisfy (e.g. membership in a source column, a deterministic '
            'relationship). '
            'Use proportions in any quantitative check, never absolute counts '
            "— e.g. '≥90% of nulls in X filled', not 'at least 45 rows of X "
            "filled'. "
            'Proportions are measured per target column, against the nulls in '
            "that column on the step's input dataset. "
            'Five checks are applied automatically to every step, so do not '
            'write them: values that were not missing are unchanged, column '
            'types and the row count are unchanged, the null count does not '
            'increase, and every filled cell carries a source annotation. '
            'List only the checks specific to this step. Do not cite sample '
            'values or restate the rule. '
            'Example: for a step filling column X from source column Y, '
            '["at least 90% of nulls in X on this step\'s input dataset are '
            'filled", "every filled value in X appears in source.Y"].'
        ),
    )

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
    def _web_sources_match_handles(self) -> 'SampleNovelStep':
        """Check the web sources against the handles the step names.

        Returns:
            The step, when the two agree.
        """
        _check_web_sources(self.source_handles, self.web_sources)
        return self


# TODO(#576): once the registry renders the operator catalog into
# the planner's user prompt, replace the criterion above with a pointer to
# it, since each operator's docstring states what it is and when to use it.
# for now this model is not yet in use so no need.


class SampleOperatorStep(BaseModel):
    """Recovery step that runs an operator.

    An operator is a tested function implementing one known recovery
    strategy. This step names one and supplies its parameters.
    Use one whenever an operator's parameters can express the step
    exactly.
    """

    # --- Identification ---
    step_id: StepId

    # --- Dependency (DAG) ---
    depends_on: DependsOn

    # TODO(#576): describe this field once a plan accepts both kinds and
    # the planner has to choose between them
    step_kind: Literal['operator'] = 'operator'

    # --- Scope ---
    target_columns: TargetColumns
    row_filter: RowFilter = Field(default_factory=list)

    # --- Observation ---
    sample_observations: SampleObservations
    source_observations: SourceObservations

    # --- Sources ---
    source_handles: SourceHandles

    # --- Operator ---
    params: StepParams

    # --- Revision ---
    revision_note: SampleRevisionNote = None

    # --- System-populated URIs (do not populate) ---
    input_dataset_uri: InputDatasetUri = None
    output_dataset_uri: OutputDatasetUri = None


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
    # TODO(#577): widen to a union discriminated on step_kind once
    # operator steps can be planned. Novel-only for now, so the planner
    # cannot reach SampleOperatorStep
    steps: list[SampleNovelStep] = Field(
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


class FullDatasetNovelStep(BaseModel):
    """Recovery step in a full dataset plan.

    One recovery step applied to the full target dataset, adapted
    from a step in the sample plan. Rewrite a field only when the full
    dataset exploration results invalidate it, or when the sample
    version contains values, IDs, or counts that do not generalize.
    Otherwise leave it as it is. Every step must declare a
    reuse_status and a revision_note explaining the reuse decision.
    """

    # --- Identification ---
    step_id: StepId

    # --- Revision (required on this variant) ---
    reuse_status: ReuseStatus = Field(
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
            'changes in this step and why, referencing the full dataset '
            'evidence that triggered the change. '
            'For reuse_status="new": one or two sentences stating why the '
            'step was added, what null pattern it addresses, and why no '
            'existing step could be adapted to cover it.'
        )
    )

    # --- Dependency (DAG) ---
    depends_on: DependsOn

    # TODO(#576): describe this field once a plan accepts both kinds and
    # the planner has to choose between them
    step_kind: Literal['novel'] = 'novel'

    # --- Scope ---
    target_columns: TargetColumns
    row_filter: RowFilter = Field(default_factory=list)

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
    source_handles: SourceHandles
    source_columns: SourceColumns = Field(default_factory=list)

    # --- Mechanics ---
    strategy: str = Field(
        description=(
            'A strategy names the deterministic value recovery method for '
            'this step (never statistical estimation). Name it specifically '
            'enough that an engineer would know how to implement it. '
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
            'web-based retrieval: on a high level, which source is '
            'queried and what is looked up there, how to parse the '
            'result, and how to write it back. Name the source; do not '
            'write a URL or URL template here, those belong in '
            'web_sources. Do not restate the rule. '
            "Rewrite the step's retrieval_procedure only when full dataset "
            'exploration shows the procedure no longer works as written, '
            'or when the procedure text contains row IDs, counts, or '
            'specific values from the sample; otherwise keep it as is.'
        )
    )
    # TODO(#575): uncomment with the RelatedOperators type above
    # related_operators: RelatedOperators = Field(default_factory=list)

    # --- Web sources ---
    web_sources: WebSources = Field(default_factory=list)

    # --- Verification ---
    validation_criteria: list[str] = Field(
        min_length=1,
        description=(
            "Rewrite the step's validation_criteria only when the checks "
            "no longer match this step's rule, strategy, "
            'retrieval_procedure, or expected_confidence, when the '
            'criteria text contains specific values from the sample, for '
            'example row IDs or counts, or when the proportion of nulls '
            'this step can fill at full scale differs from the sample '
            'plan; otherwise keep it as is. '
            "Concrete validation checks for this step's output, written as "
            'conditions that can be directly translated into assert statements '
            'in Python. One entry per check, each a single statement. Each '
            'check must reference specific column names and expected '
            'outcomes. '
            'Include at minimum: '
            '(1) completeness — the proportion of the nulls in the target '
            "column on the step's input dataset that should end up non-null, "
            '(2) correctness — a structural property filled values must '
            'satisfy (e.g. membership in a source column, a deterministic '
            'relationship). '
            'Use proportions in any quantitative check, never absolute counts '
            "— e.g. '≥90% of nulls in X filled', not 'at least 45 rows of X "
            "filled'. "
            'Proportions are measured per target column, against the nulls in '
            "that column on the step's input dataset. "
            'Five checks are applied automatically to every step, so do not '
            'write them: values that were not missing are unchanged, column '
            'types and the row count are unchanged, the null count does not '
            'increase, and every filled cell carries a source annotation. '
            'List only the checks specific to this step. Do not cite sample '
            'values or restate the rule. '
            'Example: for a step filling column X from source column Y, '
            '["at least 90% of nulls in X on this step\'s input dataset are '
            'filled", "every filled value in X appears in source.Y"].'
        ),
    )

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

    # --- System-populated URIs (do not populate) ---
    input_dataset_uri: InputDatasetUri = None
    output_dataset_uri: OutputDatasetUri = None

    @model_validator(mode='after')
    def _web_sources_match_handles(self) -> 'FullDatasetNovelStep':
        """Check the web sources against the handles the step names.

        Returns:
            The step, when the two agree.
        """
        _check_web_sources(self.source_handles, self.web_sources)
        return self


class FullDatasetOperatorStep(BaseModel):
    """Operator step in a full dataset plan.

    One operator step applied to the full target dataset, adapted
    from a step in the sample plan. Rewrite params only when they do
    not generalize to the full dataset. Every step must declare a
    reuse_status and a revision_note explaining your reuse decision.
    """

    # --- Identification ---
    step_id: StepId

    # --- Revision (required on this variant) ---
    reuse_status: ReuseStatus = Field(
        description=(
            'Whether this step is kept from the sample plan, adapted from '
            'a sample-plan step, or newly added. '
            '"reuse": the sample step applies as-is to the full dataset; '
            'its params did not change. '
            '"adapt": one or more params were rewritten because they did '
            'not generalize to the full dataset. '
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
            'For reuse_status="adapt": one or two sentences stating which '
            'params change and why, referencing the full dataset '
            'evidence that triggered the change. '
            'For reuse_status="new": one or two sentences stating why the '
            'step was added, what null pattern it addresses, and why no '
            'existing step could be adapted to cover it.'
        )
    )

    # --- Dependency (DAG) ---
    depends_on: DependsOn

    # TODO(#576): describe this field once a plan accepts both kinds and
    # the planner has to choose between them
    step_kind: Literal['operator'] = 'operator'

    # --- Scope ---
    target_columns: TargetColumns
    row_filter: RowFilter = Field(default_factory=list)

    # --- Observation ---
    sample_observations: SampleObservations
    source_observations: SourceObservations

    # --- Sources ---
    source_handles: SourceHandles

    # --- Operator ---
    params: StepParams

    # --- System-populated URIs (do not populate) ---
    input_dataset_uri: InputDatasetUri = None
    output_dataset_uri: OutputDatasetUri = None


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
    # TODO(#577): widen to a union discriminated on step_kind once
    # operator steps can be planned. Novel-only for now, so the planner
    # cannot reach FullDatasetOperatorStep
    steps: list[FullDatasetNovelStep] = Field(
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


StepUnion = Union[SampleNovelStep, FullDatasetNovelStep]


def reuse_status_of(step: StepUnion) -> Optional[ReuseStatus]:
    """Read the reuse decision a full dataset step carries.

    Args:
        step: Step from either plan.

    Returns:
        The step's reuse_status, or None for a sample step, which
        makes no reuse decision.
    """
    return step.reuse_status if isinstance(step, FullDatasetNovelStep) else None


PlanUnion = Annotated[
    Union[SampleRecoveryPlan, FullDatasetRecoveryPlan],
    Field(discriminator='plan_type'),
]
