"""Integration test for how a web lookup step reports its web limits.

Runs the web lookup check, the plan review data, the step's fetch and
extract, and the result summary on generated targets with more keys than a
step may look up. Web search, page opening and the LLMs are replaced with
fixed replies, so the test makes no paid call.
"""

import contextlib
import importlib
import io
import json
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

# set before the app is imported, since its settings are read on import
os.environ['LANGSMITH_TRACING'] = 'false'

import polars as pl  # noqa: E402
import pytest  # noqa: E402
from langchain_core.messages import AIMessage  # noqa: E402

from solantis_mvp.worker.helpers.cost_and_runtime import (  # noqa: E402
    find_notebook_costs,
)
from solantis_mvp.worker.helpers.missing_value_report import (  # noqa: E402
    build_null_report,
)
from solantis_mvp.worker.helpers.plan_review import (  # noqa: E402
    build_column_fills,
    build_plan_facts,
)
from solantis_mvp.worker.nodes.translator import (  # noqa: E402
    result_translator,
)
from solantis_mvp.worker.schemas.plan import (  # noqa: E402
    Plan,
    Step,
    WebLookupSpec,
    enrich_plan,
)
from solantis_mvp.worker.schemas.state import (  # noqa: E402
    FillGraphState,
    InputState,
    ScoringResult,
)
from solantis_mvp.worker.schemas.step_execution import (  # noqa: E402
    StepStatus,
)
from solantis_mvp.worker.schemas.user_plan import (  # noqa: E402
    LeftEmptyDetailDraft,
    ResultSummaryDraft,
    StepDetailDraft,
)
from solantis_mvp.worker.tools.step_checks.check_web_lookup import (  # noqa: E402
    check_web_lookup_step,
)
from solantis_operators.web_lookup.extract import extract  # noqa: E402
from solantis_operators.web_lookup.fetch import Page, fetch  # noqa: E402

# the modules themselves, whose names the package hides behind its
# functions of the same name
extract_module = importlib.import_module(
    'solantis_operators.web_lookup.extract'
)
fetch_module = importlib.import_module('solantis_operators.web_lookup.fetch')

TARGET_COLUMN = 'ceo_name'
KEY_COLUMN = 'company'
EXTRACT_INSTRUCTIONS = {TARGET_COLUMN: 'Full name of the current CEO'}
# the reasons the result summary gives for each web limit
WEB_REQUEST_LIMIT_REASON = (
    'I send at most 100 web requests per step, to keep Solantis free.'
)
PAGE_READ_LIMIT_REASON = (
    'I read at most 12 web pages per step, to keep Solantis free.'
)


def build_target_lf(row_count: int) -> pl.LazyFrame:
    """Build a target with one distinct company per row and no CEO names.

    Args:
        row_count: How many rows, and so how many keys, the target has.

    Returns:
        The target with `solantis_idx`, `company` and an empty `ceo_name`.
    """
    target_lf = pl.LazyFrame(
        {
            'solantis_idx': pl.Series(range(row_count), dtype=pl.UInt32),
            KEY_COLUMN: [
                f'Company {number:03d}' for number in range(row_count)
            ],
            TARGET_COLUMN: pl.Series([None] * row_count, dtype=pl.String),
        }
    )
    return target_lf


def search_fixed(query: str, max_results: int = 3) -> list[Page]:
    """Answer a web search with one result that names the company.

    Args:
        query: The filled search query, e.g. "Company 007 CEO".
        max_results: Ignored.

    Returns:
        One search result page.
    """
    pages: list[Page] = [
        {
            'url': 'https://companies.example.com/search',
            'text': f'Snippet: {query}',
            'has_page_text': False,
        }
    ]
    return pages


def open_page_fixed(url: str) -> list[Page]:
    """Answer a page request with a short page.

    Args:
        url: The filled page URL.

    Returns:
        One page with full text.
    """
    pages: list[Page] = [
        {'url': url, 'text': f'Page {url}', 'has_page_text': True}
    ]
    return pages


def extract_values_fixed(
    llm: Any,
    key_columns: list[str],
    key_values: list[dict[str, Any]],
    pages: list[Page],
    extract_instructions: dict[str, str],
    use_windows: bool = True,
) -> list[dict[str, Any]]:
    """Find a CEO name for every key value, as the extract LLM would.

    Args:
        llm: Ignored.
        key_columns: The key column names.
        key_values: The key values asked for.
        pages: The pages read.
        extract_instructions: What to find per target column.
        use_windows: Ignored.

    Returns:
        One row per key value with a found name and the first page's URL.
    """
    rows = [
        {
            **key_value,
            TARGET_COLUMN: f'CEO of {key_value[KEY_COLUMN]}',
            f'{TARGET_COLUMN}_url': pages[0]['url'],
        }
        for key_value in key_values
    ]
    return rows


@pytest.fixture
def fixed_web() -> Iterator[None]:
    """Replace web search, page opening and the extract LLM."""
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(fetch_module, 'search', search_fixed))
        stack.enter_context(
            patch.object(fetch_module, 'open_page', open_page_fixed)
        )
        stack.enter_context(
            patch.object(
                extract_module,
                '_extract_values_from_pages',
                extract_values_fixed,
            )
        )
        stack.enter_context(
            patch.object(extract_module, 'ChatAnthropic', MagicMock())
        )
        stack.enter_context(patch.object(fetch_module.time, 'sleep'))
        yield


def run_check(
    target_lf: pl.LazyFrame,
    source_type: str,
    request_template: str,
    plan_context: dict[str, Any],
) -> dict[str, Any]:
    """Run the web lookup check of one step as the planner agent does.

    Args:
        target_lf: The target dataset.
        source_type: "search" or "page".
        request_template: The step's query or URL.
        plan_context: The planner agent's plan context, where the check is
            recorded.

    Returns:
        The check's reply.
    """
    reply = check_web_lookup_step.func(  # type: ignore[attr-defined]
        step_id='step_1',
        depends_on=[],
        target_columns=[TARGET_COLUMN],
        key_columns=[KEY_COLUMN],
        source_type=source_type,
        request_template=request_template,
        extract_instructions=EXTRACT_INSTRUCTIONS,
        target_lf=target_lf,
        plan_context=plan_context,
    )
    check_reply: dict[str, Any] = json.loads(reply)
    return check_reply


def build_plan(source_type: str, request_template: str) -> Plan:
    """Build a one-step web lookup plan for the target.

    Args:
        source_type: "search" or "page".
        request_template: The step's query or URL.

    Returns:
        The plan the planner agent would return.
    """
    step = Step(
        step_id='step_1',
        depends_on=[],
        target_columns=[TARGET_COLUMN],
        target_observations='Every CEO name is missing.',
        source_observations='The web names the CEO of each company.',
        rule='Look up each company on the web.',
        source_handle='web_lookup',
        source_columns=[],
        strategy='web_lookup',
        retrieval_procedure='Search each company and read its CEO.',
        web_lookup_spec=WebLookupSpec(
            key_columns=[KEY_COLUMN],
            source_type=source_type,  # type: ignore[arg-type]
            request_template=request_template,
            extract_instructions=EXTRACT_INSTRUCTIONS,
        ),
    )
    plan = Plan(
        data_understanding='A list of companies.',
        missing_value_summary='Every CEO name is missing.',
        steps=[step],
        columns_not_filled=[],
        reasoning='The web names every CEO.',
    )
    return plan


def run_step(
    target_lf: pl.LazyFrame, source_type: str, request_template: str
) -> str:
    """Run the step's fetch and extract as its notebook does.

    Args:
        target_lf: The target dataset.
        source_type: "search" or "page".
        request_template: The step's query or URL.

    Returns:
        Everything the two calls printed.
    """
    printed = io.StringIO()
    with contextlib.redirect_stdout(printed):
        fetched = fetch(
            target_lf,
            [TARGET_COLUMN],
            [KEY_COLUMN],
            source_type,  # type: ignore[arg-type]
            request_template,
        )
        extract(fetched, EXTRACT_INSTRUCTIONS).collect()
    output = printed.getvalue()
    return output


def build_scored_state(
    plan: Any,
    notebook_output: str,
    target_lf: pl.LazyFrame,
    tmp_path: Path,
) -> FillGraphState:
    """Build the fill graph state after the scorer of a run with one step.

    The step fills the CEO of every company its limit let it look up, the
    first rows of the target, and leaves the rest empty.

    Args:
        plan: The enriched plan.
        notebook_output: What the step's notebook printed.
        target_lf: The target dataset.
        tmp_path: A folder for the scored dataset.

    Returns:
        The state the result translator reads.
    """
    costs = find_notebook_costs(notebook_output)
    step_status = StepStatus(
        step_id='step_1',
        status='completed',
        cells_over_limit=costs['cells_over_limit'],
        limit=costs['limit'],
    )
    target_df = target_lf.collect()
    filled_rows = target_df.height - costs['cells_over_limit']
    is_filled = pl.int_range(pl.len()) < filled_rows
    fill_entry = pl.struct(
        pl.lit(TARGET_COLUMN).alias('column'),
        pl.lit(plan.steps[0].source_handle).alias('provenance'),
    )
    score_entry = pl.struct(
        pl.lit(TARGET_COLUMN).alias('column'), pl.lit(0.6).alias('score')
    )
    scored_df = target_df.with_columns(
        pl.when(is_filled)
        .then(pl.lit('CEO of ') + pl.col(KEY_COLUMN))
        .alias(TARGET_COLUMN),
        pl.when(is_filled)
        .then(pl.concat_list(fill_entry))
        .otherwise(None)
        .alias('source'),
        pl.when(is_filled)
        .then(pl.concat_list(score_entry))
        .otherwise(pl.concat_list(score_entry).list.head(0))
        .alias('confidence_evidence'),
    )
    scored_path = tmp_path / 'scored_target.parquet'
    scored_df.write_parquet(scored_path)
    state = FillGraphState(
        input_state=InputState(
            user_id='user-1',
            target_uri='s3://bucket/target.parquet',
            source_uris=[],
            run_id='run-1',
        ),
        user_id='user-1',
        run_id='run-1',
        plan=plan,
        step_statuses=[step_status],
        missing_value_report=build_null_report(target_lf),
        sources_metadata=[],
        scoring_result=ScoringResult(
            scored_dataset_uri=str(scored_path), postprocess={}
        ),
    )
    return state


def build_summaries(state: FillGraphState) -> tuple[str, str, str]:
    """Run the result translator with a fixed reply and with a failing call.

    Args:
        state: The state after the scorer.

    Returns:
        The summary with the fixed reply, the user prompt the LLM got, and
        the summary the fallback writes when the LLM call fails.
    """
    draft = ResultSummaryDraft(
        steps=[
            StepDetailDraft(
                step_id='step_1',
                detail='I looked up each company on the web.',
            )
        ],
        left_empty=[
            LeftEmptyDetailDraft(
                left_empty_id='empty_1',
                detail='Step 1 reached its limit.',
            )
        ],
    )
    summary_llm = MagicMock()
    structured_llm = summary_llm.with_structured_output.return_value
    structured_llm.invoke.return_value = {
        'raw': AIMessage(content=''),
        'parsed': draft,
        'parsing_error': None,
    }
    with patch(
        'solantis_mvp.worker.nodes.translator.get_summary_llm',
        return_value=summary_llm,
    ):
        summary = result_translator(state)['text_summary_md']
    messages = structured_llm.invoke.call_args.args[0]
    user_prompt = str(messages[-1].content)
    with patch(
        'solantis_mvp.worker.nodes.translator.get_summary_llm',
        side_effect=RuntimeError('LLM down'),
    ):
        fallback_summary = result_translator(state)['text_summary_md']
    return summary, user_prompt, fallback_summary


def check_left_empty_reported(
    state: FillGraphState, count: int, reason: str
) -> None:
    """Check both summaries give the limit's count and reason under Left
    empty, and the LLM got both in its facts.

    Args:
        state: The state after the scorer.
        count: The values the step left empty at its limit.
        reason: The agreed sentence for the limit.
    """
    summary, user_prompt, fallback_summary = build_summaries(state)
    print('user prompt:', user_prompt)
    print('summary:', summary)
    print('fallback summary:', fallback_summary)
    assert f'"{count}"' in user_prompt
    assert reason in user_prompt
    for written in (summary, fallback_summary):
        left_empty_section = written.split('## Left empty')[1]
        assert f'**`{TARGET_COLUMN}` · {count}**' in left_empty_section
        assert reason in left_empty_section


def test_search_step_over_web_request_limit_is_reported(
    fixed_web: None, tmp_path: Path
) -> None:
    """A search step with 150 keys leaves the 50 past 100 requests empty,
    and the check, plan review, the run and the summary all say so."""
    target_lf = build_target_lf(150)
    request_template = '{company} CEO'
    plan_context: dict[str, Any] = {'tool_call_results': {}}

    check_reply = run_check(target_lf, 'search', request_template, plan_context)
    column_result = check_reply['columns'][0]
    print('check columns:', json.dumps(check_reply['columns']))
    print('check summary:', check_reply['summary'])
    assert check_reply['result'] == 'passed'
    assert column_result['causes']['over web request limit'] == 50
    assert column_result['filled'] <= 100
    assert (
        '50 cells are over the limit of 100 web requests and will stay empty.'
        in check_reply['summary']
    )

    plan = enrich_plan(build_plan('search', request_template), plan_context)
    facts = build_plan_facts(plan, build_null_report(target_lf), [])
    column_fills = build_column_fills(facts.steps[0], {TARGET_COLUMN: 150})
    print('column fills:', [fill.model_dump() for fill in column_fills])
    assert column_fills[0].over_limit == 50
    assert column_fills[0].limit == 'web_requests'
    assert column_fills[0].filled <= 100

    notebook_output = run_step(target_lf, 'search', request_template)
    print('notebook output:', notebook_output)
    assert (
        '📏 [web lookup] limit=web_requests cells_over_limit=50'
        in notebook_output
    )

    state = build_scored_state(plan, notebook_output, target_lf, tmp_path)
    check_left_empty_reported(state, 50, WEB_REQUEST_LIMIT_REASON)


def test_page_step_over_page_read_limit_is_reported(
    fixed_web: None, tmp_path: Path
) -> None:
    """A page step with 20 keys reads 12 pages and leaves the other 8 keys
    empty, and the check, the run and the summary all say so."""
    target_lf = build_target_lf(20)
    request_template = 'https://companies.example.com/{company}'
    plan_context: dict[str, Any] = {'tool_call_results': {}}

    check_reply = run_check(target_lf, 'page', request_template, plan_context)
    print('check columns:', json.dumps(check_reply['columns']))
    assert check_reply['columns'][0]['causes']['over page read limit'] == 8

    notebook_output = run_step(target_lf, 'page', request_template)
    print('notebook output:', notebook_output)
    assert (
        '📏 [web lookup] limit=page_reads cells_over_limit=8' in notebook_output
    )

    plan = enrich_plan(build_plan('page', request_template), plan_context)
    state = build_scored_state(plan, notebook_output, target_lf, tmp_path)
    check_left_empty_reported(state, 8, PAGE_READ_LIMIT_REASON)
