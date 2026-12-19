"""Integration test for the files a run saves for the evals.

Runs the real planner node through stream_run with scripted LLM replies, so it
makes no paid call. Redis is real, and a store in memory replaces S3.
"""

import json
import logging
import os
import tempfile
import uuid
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Optional
from unittest.mock import patch

# set before the app is imported, since its settings are read on import; no
# test run is traced, and CI has one Redis for everything
os.environ['LANGSMITH_TRACING'] = 'false'
os.environ.setdefault('REDIS_CHECKPOINT_URL', 'redis://localhost:6379/0')

import polars as pl  # noqa: E402
from langchain_core.language_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessageChunk, ToolMessage  # noqa: E402
from langchain_core.outputs import (  # noqa: E402
    ChatGenerationChunk,
    ChatResult,
)
from langgraph.checkpoint.memory import InMemorySaver  # noqa: E402
from langgraph.graph import END, StateGraph  # noqa: E402
from langgraph.types import Command, interrupt  # noqa: E402

from solantis_mvp.worker.config import settings  # noqa: E402
from solantis_mvp.worker.graph.fill_graph.stream_graph import (  # noqa: E402
    stream_run,
)
from solantis_mvp.worker.helpers import run_records  # noqa: E402
from solantis_mvp.worker.helpers.cost_and_runtime import (  # noqa: E402
    RunCosts,
    load_run_costs,
    record_llm_call,
)
from solantis_mvp.worker.helpers.missing_value_report import (  # noqa: E402
    build_null_report,
)
from solantis_mvp.worker.nodes.planner import planner  # noqa: E402
from solantis_mvp.worker.schemas.state import (  # noqa: E402
    PipelineBuilderState,
)

DATASET = (
    Path(__file__).parents[1] / 'data' / 'rental_listings_typed_nulls.parquet'
)
RECORDS_URI = 's3://test-evals-bucket/offline/runs'
USER_ID = 'test-user'
MODEL = 'claude-sonnet-4-6'
USAGE = {'input_tokens': 1000, 'output_tokens': 100, 'total_tokens': 1100}

EXPLORE_ARGS = {'n_rows': 5, 'columns': ['state']}
CHECK_ARGS = {
    'step_id': 'step_1',
    'depends_on': [],
    'target_columns': ['state'],
    'key_columns': ['zip'],
}
PLAN_ARGS = {
    'data_understanding': 'Each row is one rental listing.',
    'missing_value_summary': 'state misses 2 values, listed_rent_usd 2.',
    'steps': [
        {
            'step_id': 'step_1',
            'depends_on': [],
            'target_columns': ['state'],
            'target_observations': 'L003 and L004 have no state.',
            'source_observations': 'Other rows with zip 10001 say NY.',
            'rule': 'Each zip lies in one state.',
            'source_handle': 'target_internal',
            'source_columns': ['state'],
            'strategy': 'target_lookup',
            'retrieval_procedure': 'Copy state from rows with the same zip.',
        }
    ],
    'columns_not_filled': [
        {'column': 'listed_rent_usd', 'reason': 'No source file is given.'}
    ],
    'reasoning': 'The zip decides the state.',
}
# the same plan with a column the dataset does not have
WRONG_PLAN_ARGS = {
    **PLAN_ARGS,
    'steps': [{**PLAN_ARGS['steps'][0], 'target_columns': ['province']}],  # type: ignore[index]
}
# what the scripted LLM sends, one tool call per reply: name and arguments as
# the JSON text an LLM streams
SCRIPTED_CALLS = [
    ('explore_target_rows', json.dumps(EXPLORE_ARGS)),
    ('explore_target_rows', json.dumps(EXPLORE_ARGS)),
    ('explore_target_rows', json.dumps(EXPLORE_ARGS)),
    ('explore_target_columns', '{"columns": ["state"}'),
    ('check_target_lookup_step', json.dumps(CHECK_ARGS)),
    ('Plan', json.dumps(WRONG_PLAN_ARGS)),
    ('Plan', json.dumps(PLAN_ARGS)),
]
EXPECTED_STATUSES = [
    'ran',
    'ran',
    'blocked',
    'unreadable',
    'ran',
    'rejected_plan',
    'accepted_plan',
]


class ScriptedLLM(BaseChatModel):
    """A chat model that streams SCRIPTED_CALLS, one per reply."""

    # the messages the planner sent with its last request
    last_messages: list = []
    replies_sent: int = 0

    @property
    def _llm_type(self) -> str:
        return 'scripted'

    def bind_tools(self, tools: Any, **kwargs: Any) -> Any:
        return self

    def _generate(self, *args: Any, **kwargs: Any) -> ChatResult:
        raise NotImplementedError('the planner streams its replies')

    def _stream(
        self, messages: list, *args: Any, **kwargs: Any
    ) -> Iterator[ChatGenerationChunk]:
        name, args_text = SCRIPTED_CALLS[self.replies_sent]
        self.last_messages = messages
        self.replies_sent += 1
        yield ChatGenerationChunk(
            message=AIMessageChunk(
                content='',
                tool_call_chunks=[
                    {
                        'name': name,
                        'args': args_text,
                        'id': f'call_{self.replies_sent}',
                        'index': 0,
                    }
                ],
                usage_metadata=USAGE,  # type: ignore[arg-type]
                response_metadata={'model_name': MODEL},
            )
        )


class MemoryStore:
    """Stands in for the S3 client, with its files in a dictionary."""

    def __init__(self, fails: bool = False) -> None:
        self.fails = fails
        self.files: dict[str, Any] = {}

    def put_object(self, Bucket: str, Key: str, Body: bytes, **_: Any) -> None:
        if self.fails:
            raise ConnectionError('S3 is down')
        self.files[f's3://{Bucket}/{Key}'] = json.loads(Body)


class LogLines(logging.Handler):
    """Collects the log lines of a run."""

    def __init__(self) -> None:
        super().__init__()
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


class SmallRunState(PipelineBuilderState):
    """The planner's state plus the run's result."""

    final_response: Optional[dict] = None


def ask_for_approval(state: SmallRunState) -> dict:
    """Pause the run like the gate node does."""
    interrupt(
        {
            'gate_kind': 'plan_approval',
            'interrupt_id': f'{state.run_id}:plan_approval:1',
            'message': 'Approve the plan?',
        }
    )
    return {}


def finish_run(state: SmallRunState) -> dict:
    """Stand in for the filling, with one LLM call."""
    record_llm_call('step_dispatcher', MODEL, USAGE)
    return {'final_response': {'text_summary_md': 'done'}}


def run_planning_and_filling(
    store: MemoryStore, records_uri: str
) -> tuple[str, dict, ScriptedLLM, list[logging.LogRecord]]:
    """Run the planner, approve its plan and finish the run.

    Args:
        store: Where the run's files are saved instead of S3.
        records_uri: The value of the EVAL_STORAGE_URI setting.

    Returns:
        The run's id, its final response, the scripted LLM and the log
        records of the run.
    """
    run_id = str(uuid.uuid4())
    user_id = USER_ID
    builder = StateGraph(SmallRunState)
    builder.add_node('planner', planner)
    builder.add_node('gate', ask_for_approval)
    builder.add_node('finish', finish_run)
    builder.set_entry_point('planner')
    builder.add_edge('planner', 'gate')
    builder.add_edge('gate', 'finish')
    builder.add_edge('finish', END)
    graph = builder.compile(checkpointer=InMemorySaver())
    llm = ScriptedLLM()
    log_lines = LogLines()
    logger = logging.getLogger('solantis.graph')
    logger.setLevel(logging.INFO)
    logger.addHandler(log_lines)
    with ExitStack() as stack:
        stack.callback(logger.removeHandler, log_lines)
        # the prepared target a run plans on, with the row id the app adds
        folder = stack.enter_context(tempfile.TemporaryDirectory())
        target_path = f'{folder}/target.parquet'
        pl.scan_parquet(DATASET).select(
            pl.int_range(pl.len()).alias('solantis_idx'), pl.all()
        ).sink_parquet(target_path)
        state = {
            'run_id': run_id,
            'user_id': user_id,
            'target_dataset_uri': target_path,
            'missing_value_report': build_null_report(
                pl.scan_parquet(target_path)
            ),
            'sample_json': '[]',
        }
        stack.enter_context(
            patch(
                'solantis_mvp.worker.nodes.planner.get_planner_llm',
                return_value=llm,
            )
        )
        stack.enter_context(patch.object(run_records, 's3', store))
        stack.enter_context(
            patch.object(settings, 'eval_storage_uri', records_uri)
        )
        paused = stream_run(
            graph=graph,
            graph_input=state,
            cfg={'configurable': {'thread_id': run_id}},
            run_id=run_id,
            user_id=user_id,
            costs=RunCosts(),
        )
        assert paused['gate'] is not None, f'planning failed: {paused}'
        ended = stream_run(
            graph=graph,
            graph_input=Command(resume={'decision': 'approve'}),
            cfg={'configurable': {'thread_id': run_id}},
            run_id=run_id,
            user_id=user_id,
            costs=load_run_costs(run_id),
        )
    return run_id, ended, llm, log_lines.records


def test_a_finished_run_leaves_its_plan_tool_calls_and_usage() -> None:
    store = MemoryStore()
    run_id, _, llm, log_records = run_planning_and_filling(store, RECORDS_URI)

    folder = f'{RECORDS_URI}/{USER_ID}/{run_id}'
    assert sorted(store.files) == [
        f'{folder}/plan.json',
        f'{folder}/run_usage.json',
        f'{folder}/tool_calls.json',
    ]

    plan = store.files[f'{folder}/plan.json']
    assert [step['target_columns'] for step in plan['steps']] == [['state']]
    assert plan['data_understanding'] == PLAN_ARGS['data_understanding']

    calls = store.files[f'{folder}/tool_calls.json']
    assert [call['status'] for call in calls] == EXPECTED_STATUSES
    assert [call['position'] for call in calls] == [1, 2, 3, 4, 5, 6, 7]
    assert [call['turn'] for call in calls] == [1, 2, 3, 4, 5, 6, 7]
    assert [call['name'] for call in calls] == [
        name for name, _ in SCRIPTED_CALLS
    ]
    assert calls[0]['arguments'] == EXPLORE_ARGS
    assert calls[3]['arguments'] == '{"columns": ["state"}'
    assert calls[5]['arguments'] == WRONG_PLAN_ARGS
    # the second call used up the limit, so only it carries the notice
    assert [bool(call['notice']) for call in calls] == [
        False,
        True,
        False,
        False,
        False,
        False,
        False,
    ]
    # each saved text is exactly what the planner agent got back; the last
    # request holds the replies to every call but the accepted plan
    replies = [
        message.content
        for message in llm.last_messages
        if isinstance(message, ToolMessage)
    ]
    assert replies == [
        '\n\n'.join(filter(None, [call['result'], call['notice']]))
        for call in calls[:-1]
    ]
    assert all(call['seconds'] >= 0 for call in calls)

    usage = store.files[f'{folder}/run_usage.json']
    assert usage['run_id'] == run_id
    assert usage['cost_usd'] > 0
    assert (
        abs(
            usage['planning_cost_usd']
            + usage['execution_cost_usd']
            - usage['cost_usd']
        )
        < 1e-6
    )
    # 7 planner replies and 1 call while filling
    assert usage['input_tokens'] == 8 * USAGE['input_tokens']
    assert usage['output_tokens'] == 8 * USAGE['output_tokens']
    assert usage['unmeasured_calls'] == 0
    assert usage['nodes']['planner']['llm_calls'] == 7
    assert usage['prompt_versions']['planner_system_prompt_version']

    usage_lines = [
        record.getMessage()
        for record in log_records
        if 'RUN USAGE' in record.getMessage()
    ]
    assert len(usage_lines) == 1
    assert f'cost=${usage["cost_usd"]:.4f}' in usage_lines[0]
    assert f'runtime={usage["runtime_seconds"]:.0f}s' in usage_lines[0]


def test_a_failing_save_or_no_setting_does_not_change_the_run() -> None:
    _, expected, _, _ = run_planning_and_filling(MemoryStore(), RECORDS_URI)

    # run_usage.json is saved twice, at plan review and at the end
    for store, records_uri, warning_count in (
        (MemoryStore(fails=True), RECORDS_URI, 4),
        (MemoryStore(), '', 0),
    ):
        run_id, response, _, log_records = run_planning_and_filling(
            store, records_uri
        )
        assert store.files == {}
        assert response == {**expected, 'run_id': run_id}
        warnings = [
            record
            for record in log_records
            if 'not saved for the evals' in record.getMessage()
        ]
        assert len(warnings) == warning_count


if __name__ == '__main__':
    test_a_finished_run_leaves_its_plan_tool_calls_and_usage()
    print('✅ A finished run leaves its plan, tool calls and usage')
    test_a_failing_save_or_no_setting_does_not_change_the_run()
    print('✅ A failing save or no setting does not change the run')
