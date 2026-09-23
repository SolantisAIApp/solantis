from langchain_core.prompts import ChatPromptTemplate

from solantis_mvp.worker.constants import PROMPTS_DIR


def _load_prompt(node: str, version_role: str) -> ChatPromptTemplate:
    """Load a prompt template from a .md file from the prompts directory.

    Args:
        node: path under PROMPTS_DIR — single segment for simple
            nodes (e.g. 'planner'), nested for multi-step nodes
        (e.g. 'evalator/profiler')
        version_role: filename without extension, must end with
            '_system' or '_user' (e.g. 'v0_system', 'v1_user')
    """
    path = PROMPTS_DIR / node / f'{version_role}.md'
    text = path.read_text().strip()

    role = version_role.rsplit('_', 1)[-1]
    if role not in ('system', 'user'):
        raise ValueError(
            f"Cannot infer role from filename '{version_role}'. "
            "Expected suffix '_system' or '_user'."
        )

    return ChatPromptTemplate.from_messages([(role, text)])


# define system prompt template for source naming
PROFILER_SOURCE_NAMING_SYSTEM = ChatPromptTemplate.from_messages(
    [
        (
            'system',
            """<role>
You assign short semantic names and descriptions to source datasets.
</role>
<objective>
For each source, generate one unique snake_case identifier that
describes what the source most likely contains in the real world,
and a one-sentence prose description of its contents.
</objective>
<naming_rules>
- Use valid Python-style snake_case.
- Use at most 4 words.
- Prefer concrete, content-based names such as customer_orders,
  employee_payroll, support_tickets, or product_catalog.
- Choose names based on this priority:
  1. the real-world entities or documents represented
  2. the domain or business concept
- Avoid vague or structural terms such as data, dataset, file, table,
  source, records, content, raw, info, or misc.
- Do not name the source by file format, storage location, or
  technical structure unless that is the only meaningful signal.
- Base the name only on the provided preview.
- Names must be unique across all sources shown.
</naming_rules>
<ambiguity_handling>
If a source is ambiguous, choose the broadest accurate name supported
by the preview. If two sources appear very similar, keep the names
semantically consistent and distinguish them using the smallest
meaningful difference.
</ambiguity_handling>
<output>Return the generated name and a one-sentence description for each
source. The description should summarise the real-world content of the
source (e.g. "Customer order records with order dates, amounts, and
product IDs").</output>""".strip(),
        )
    ]
)

# define user prompt template for source naming
PROFILER_SOURCE_NAMING_USER = ChatPromptTemplate.from_messages(
    [
        (
            'user',
            '{source_preview}',
        )
    ]
)


# step summary prompt for graph_output_handler — the LLM
# receives a structured list of plan steps and produces a
# concise bullet list for data engineers
STEP_SUMMARY_SYSTEM = ChatPromptTemplate.from_messages(
    [
        (
            'system',
            'You summarize data imputation steps into a concise '
            'bullet list for data engineers. Return only the '
            'bullet list in markdown, no headers, no introduction.',
        )
    ]
)

STEP_SUMMARY_USER = ChatPromptTemplate.from_messages(
    [
        (
            'user',
            'Summarize what these imputation steps do '
            'in a bullet list:\n\n{step_rules}',
        )
    ]
)


# plan summary prompt for graph_output_handler — the LLM
# receives an ordered list of labeled plan sections and produces a
# concise narrative for end users, capped at {char_cap} characters
PLAN_SUMMARY_SYSTEM = ChatPromptTemplate.from_messages(
    [
        (
            'system',
            'You summarize sections of a data imputation plan '
            'into a clear narrative for end users. Preserve the '
            'input section order. Write each section as a short '
            'paragraph with no headers, labels, or introduction. '
            'Every input section must be covered with at least '
            'one sentence — if a section is trivial or empty '
            '(e.g. "No changes"), include a brief sentence '
            'acknowledging that rather than omitting the section. '
            'Total output must not exceed {char_cap} characters — '
            'this is a hard limit, count and stay under.',
        )
    ]
)

PLAN_SUMMARY_USER = ChatPromptTemplate.from_messages(
    [
        (
            'user',
            'Summarize the following sections in order. Total '
            'output must not exceed {char_cap} characters — this '
            'is a hard limit, do not exceed it:\n\n{sections}',
        )
    ]
)


PROMPT_TEMPLATES: dict[str, ChatPromptTemplate] = {
    # planner
    'v0_planner_system': _load_prompt('planner', 'v0_planner_system'),
    'v1_planner_system': _load_prompt('planner', 'v1_planner_system'),
    'v2_planner_system': _load_prompt('planner', 'v2_planner_system'),
    'v3_planner_system': _load_prompt('planner', 'v3_planner_system'),
    'v4_planner_system': _load_prompt('planner', 'v4_planner_system'),
    'v5_planner_system': _load_prompt('planner', 'v5_planner_system'),
    'v6_planner_system': _load_prompt('planner', 'v6_planner_system'),
    'v7_planner_system': _load_prompt('planner', 'v7_planner_system'),
    'v8_planner_system': _load_prompt('planner', 'v8_planner_system'),
    'v0_planner_sample_initial_user': _load_prompt(
        'planner', 'v0_planner_sample_initial_user'
    ),
    'v0_planner_sample_initial_fix_user': _load_prompt(
        'planner', 'v0_planner_sample_initial_fix_user'
    ),
    'v0_planner_full_dataset_system': _load_prompt(
        'planner', 'v0_planner_full_dataset_system'
    ),
    'v1_planner_full_dataset_system': _load_prompt(
        'planner', 'v1_planner_full_dataset_system'
    ),
    'v2_planner_full_dataset_system': _load_prompt(
        'planner', 'v2_planner_full_dataset_system'
    ),
    'v0_planner_full_dataset_user': _load_prompt(
        'planner', 'v0_planner_full_dataset_user'
    ),
    # templating engineer
    'v0_templating_engineer_system': _load_prompt(
        'templating_engineer', 'v0_templating_engineer_system'
    ),
    'v1_templating_engineer_system': _load_prompt(
        'templating_engineer', 'v1_templating_engineer_system'
    ),
    'v0_templating_engineer_user': _load_prompt(
        'templating_engineer', 'v0_templating_engineer_user'
    ),
    'v0_templating_engineer_adapt_system': _load_prompt(
        'templating_engineer', 'v0_templating_engineer_adapt_system'
    ),
    'v0_templating_engineer_adapt_user': _load_prompt(
        'templating_engineer', 'v0_templating_engineer_adapt_user'
    ),
    # engineer
    'v0_engineer_system': _load_prompt('engineer', 'v0_engineer_system'),
    'v1_engineer_system': _load_prompt('engineer', 'v1_engineer_system'),
    'v2_engineer_system': _load_prompt('engineer', 'v2_engineer_system'),
    'v0_engineer_user': _load_prompt('engineer', 'v0_engineer_user'),
    'v0_engineer_correction_user': _load_prompt(
        'engineer', 'v0_engineer_correction_user'
    ),
    # profiler / source naming — inline
    # TODO: adapt as new versions are added
    'profiler_source_naming_system': PROFILER_SOURCE_NAMING_SYSTEM,
    'profiler_source_naming_user': PROFILER_SOURCE_NAMING_USER,
    # graph output handler / step summary — inline
    'step_summary_system': STEP_SUMMARY_SYSTEM,
    'step_summary_user': STEP_SUMMARY_USER,
    # graph output handler / plan summary — inline
    'plan_summary_system': PLAN_SUMMARY_SYSTEM,
    'plan_summary_user': PLAN_SUMMARY_USER,
}
