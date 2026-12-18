"""The registry of prompt templates the agents load by key.

To add a prompt version, copy the prompt file in prompts/<node>/ to the
next version (e.g. v10_planner_system.md to v11_planner_system.md), edit
the copy, add its entry to PROMPT_TEMPLATES (the key is the file name
without .md) and set the version in the env, e.g.
PLANNER_SYSTEM_PROMPT_VERSION=11. Literal braces in a prompt file are
doubled, {{ and }}.
"""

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


PROMPT_TEMPLATES: dict[str, ChatPromptTemplate] = {
    # planner
    'v10_planner_system': _load_prompt('planner', 'v10_planner_system'),
    'v11_planner_system': _load_prompt('planner', 'v11_planner_system'),
    'v12_planner_system': _load_prompt('planner', 'v12_planner_system'),
    # TODO: in the next planner prompt version, let 20 or fewer web keys use
    # a search per key or one list page, both is fine gold, and replace the
    # S&P 500 page example with positions test case,which resembles the
    # positions test case too closely.
    'v13_planner_system': _load_prompt('planner', 'v13_planner_system'),
    'v0_planner_initial_user': _load_prompt(
        'planner', 'v0_planner_initial_user'
    ),
    'v0_planner_initial_fix_user': _load_prompt(
        'planner', 'v0_planner_initial_fix_user'
    ),
    # engineer
    'v4_engineer_system': _load_prompt('engineer', 'v4_engineer_system'),
    'v0_engineer_user': _load_prompt('engineer', 'v0_engineer_user'),
    'v1_engineer_operator_system': _load_prompt(
        'engineer', 'v1_engineer_operator_system'
    ),
    'v0_engineer_operator_fix_user': _load_prompt(
        'engineer', 'v0_engineer_operator_fix_user'
    ),
    'v0_engineer_correction_user': _load_prompt(
        'engineer', 'v0_engineer_correction_user'
    ),
    # profiler / source naming — inline
    # TODO: adapt as new versions are added
    'profiler_source_naming_system': PROFILER_SOURCE_NAMING_SYSTEM,
    'profiler_source_naming_user': PROFILER_SOURCE_NAMING_USER,
    # graph output handler / step summary: a bullet list of the plan's
    # steps for the text summary
    'v1_step_summary_system': _load_prompt('summary', 'v1_step_summary_system'),
    'v1_step_summary_user': _load_prompt('summary', 'v1_step_summary_user'),
    # graph output handler / plan summary: the Dataset Understanding
    # section of the text summary
    'v1_plan_summary_system': _load_prompt('summary', 'v1_plan_summary_system'),
    'v0_plan_summary_user': _load_prompt('summary', 'v0_plan_summary_user'),
    # translator / plan review: the plan in the user's version
    'v0_translator_plan_review_system': _load_prompt(
        'translator', 'v0_translator_plan_review_system'
    ),
    'v1_translator_plan_review_system': _load_prompt(
        'translator', 'v1_translator_plan_review_system'
    ),
    'v0_translator_plan_review_user': _load_prompt(
        'translator', 'v0_translator_plan_review_user'
    ),
}
