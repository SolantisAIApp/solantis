"""Test of the tool call scores on a fixed example run.

The run's tool calls, the gold sequence and the judge's reply are made up,
because a real run and a real judge cost money, and real tool calls would
put test dataset rows into the repo.
"""

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).parents[2]
# set before the evals are imported, since their settings are read on import
load_dotenv(BACKEND_DIR / '.env.example')
os.environ['LANGSMITH_TRACING'] = 'false'
os.environ['EVAL_API_URL'] = 'http://127.0.0.1:1'
os.environ['EVAL_USER_ID'] = '11111111-2222-4333-8444-555555555555'
# the evaluation script is started from its own folder's path
sys.path.insert(0, str(BACKEND_DIR / 'evals'))

import tool_call_scores  # noqa: E402
from tool_call_scores import (  # noqa: E402
    GoldToolCalls,
    JudgeReply,
    JudgeResponse,
    save_judge_record,
    score_tool_calls,
)

from solantis_mvp.worker.helpers.run_records import (  # noqa: E402
    ToolCallRecord,
)

RUN_ID = 'c0ffee00-0000-4000-8000-000000000001'
PROMPT_VERSION = '0'

GOLD = GoldToolCalls.model_validate(
    {
        'dataset': 'shop_orders',
        'version': 'v0',
        'approved_on': '2026-12-18',
        'drafted_from_run': RUN_ID,
        'gold': [
            {
                'name': 'joins the price from the source',
                'why_gold': 'The fewest calls that prove both steps.',
                'calls': [
                    {
                        'tool': 'explore_missing_cells',
                        'arguments': {'columns': ['city', 'price']},
                        'purpose': 'See which rows miss a value.',
                    },
                    {
                        'tool': 'list_sources',
                        'arguments': {},
                        'purpose': 'Learn which source files exist.',
                    },
                    {
                        'tool': 'check_target_lookup_step',
                        'arguments': {'target_columns': ['city']},
                        'purpose': (
                            'Prove that city can be copied from the same zip.'
                        ),
                    },
                    {
                        'tool': 'check_source_join_step',
                        'arguments': {'target_columns': ['price']},
                        'purpose': (
                            'Prove that the price can be joined from a source.'
                        ),
                    },
                ],
            }
        ],
        'acceptable': [],
    }
)

# (name, arguments, status) of every record of the example run
CALLS = [
    ('explore_missing_cells', {'columns': ['city', 'price']}, 'ran'),
    ('list_sources', {}, 'ran'),
    # repeats the first call for one of its columns
    ('explore_missing_cells', {'columns': ['city']}, 'ran'),
    ('check_target_lookup_step', {'target_columns': ['city']}, 'ran'),
    # finds out nothing the gold sequence needs
    ('explore_target_rows', {'n_rows': 5}, 'ran'),
    ('check_source_join_step', {'target_columns': ['price']}, 'ran'),
    ('Plan', {'steps': []}, 'rejected_plan'),
    ('Plan', {'steps': ['step_1', 'step_2']}, 'accepted_plan'),
]
REPEATED_POSITION = 3
EXTRA_POSITION = 5


def build_tool_calls(skipped_positions: set[int]) -> list[ToolCallRecord]:
    """Build the example run's records, without the skipped calls."""
    kept_calls = [
        call
        for position, call in enumerate(CALLS, 1)
        if position not in skipped_positions
    ]
    tool_calls = [
        ToolCallRecord(
            position=position,
            turn=position,
            name=name,
            arguments=arguments,
            status=status,
            result=f'result of {name}',
        )
        for position, (name, arguments, status) in enumerate(kept_calls, 1)
    ]
    return tool_calls


def build_judge_reply(no_positions: set[int], call_count: int) -> JudgeReply:
    """Build the judge's fixed reply: no for the given calls, yes for the
    rest, and yes for the gold sequence."""
    reply = JudgeReply.model_validate(
        {
            'tool_calls': [
                {
                    'position': position,
                    'answer': 'no' if position in no_positions else 'yes',
                    'reason': f'reason for call {position}',
                }
                for position in range(1, call_count + 1)
            ],
            'matches_gold': {'answer': 'yes', 'reason': 'all gold calls ran'},
            'matches_acceptable': {
                'answer': 'no',
                'reason': 'the file lists no acceptable sequence',
            },
        }
    )
    return reply


def judge_with(reply: JudgeReply) -> Any:
    """Patch the judge's LLM call to give a fixed reply."""
    response = JudgeResponse(
        reply=reply,
        model='judge-model',
        input_tokens=5000,
        output_tokens=800,
        cost_usd=0.027,
    )
    patched = patch.object(
        tool_call_scores, 'call_judge_llm', return_value=response
    )
    return patched


def test_a_repeated_and_an_extra_call_count_as_no_match() -> None:
    tool_calls = build_tool_calls(skipped_positions=set())
    reply = build_judge_reply({REPEATED_POSITION, EXTRA_POSITION}, 6)
    with judge_with(reply), tempfile.TemporaryDirectory() as run_dir:
        scores = score_tool_calls(RUN_ID, tool_calls, GOLD, PROMPT_VERSION)
        assert scores.judge is not None, scores.warning
        path = save_judge_record(run_dir, scores.judge)
        saved = json.loads(Path(path).read_text())
    print('scores:', scores.model_dump_json(indent=2))
    print('judge file:', json.dumps(saved, indent=2))

    assert scores.rejected_plans == 1
    assert scores.warning is None
    assert scores.judge.scores.model_dump() == {
        'tool_call_sequence_match': 'acceptable',
        'no_match_tool_calls': 2,
        'judge_cant_tell_answers': 0,
    }

    assert Path(path).name == f'judge_v{PROMPT_VERSION}.json'
    assert len(saved['questions']) == 8
    assert all(
        question['question'] and question['answer'] and question['reason']
        for question in saved['questions']
    )
    no_positions = [
        question['tool_call_position']
        for question in saved['questions']
        if question['answer'] == 'no'
    ]
    assert no_positions == [REPEATED_POSITION, EXTRA_POSITION, None]
    assert saved['scores'] == scores.judge.scores.model_dump()
    assert saved['model'] == 'judge-model'
    assert saved['prompt_version'] == PROMPT_VERSION
    assert saved['input_tokens'] == 5000
    assert saved['output_tokens'] == 800
    assert saved['cost_usd'] == 0.027


def test_a_run_of_only_gold_calls_matches_gold() -> None:
    tool_calls = build_tool_calls({REPEATED_POSITION, EXTRA_POSITION})
    reply = build_judge_reply(set(), 4)
    with judge_with(reply):
        scores = score_tool_calls(RUN_ID, tool_calls, GOLD, PROMPT_VERSION)
    print('scores:', scores.model_dump_json(indent=2))

    assert scores.judge is not None, scores.warning
    assert scores.judge.scores.no_match_tool_calls == 0
    assert scores.judge.scores.tool_call_sequence_match == 'gold'


def test_a_failed_judge_call_keeps_the_rejected_plans() -> None:
    tool_calls = build_tool_calls(skipped_positions=set())
    with patch.object(
        tool_call_scores,
        'call_judge_llm',
        side_effect=TimeoutError('the judge did not answer'),
    ):
        scores = score_tool_calls(RUN_ID, tool_calls, GOLD, PROMPT_VERSION)
    print('scores:', scores.model_dump_json(indent=2))

    assert scores.rejected_plans == 1
    assert scores.judge is None
    assert scores.warning is not None
    assert 'the judge did not answer' in scores.warning


if __name__ == '__main__':
    test_a_repeated_and_an_extra_call_count_as_no_match()
    print('✅ A repeated and an extra call count as no match')
    test_a_run_of_only_gold_calls_matches_gold()
    print('✅ A run of only gold calls matches gold')
    test_a_failed_judge_call_keeps_the_rejected_plans()
    print('✅ A failed judge call keeps the rejected plans')
