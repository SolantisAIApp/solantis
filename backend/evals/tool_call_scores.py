"""Score a run's planner tool calls against the dataset's gold sequences."""

from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Literal, Optional, cast

import fsspec  # type: ignore[import-untyped]
import yaml
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langsmith import traceable
from pydantic import BaseModel, Field
from solantis_evals.harness import shorten_test_case

from solantis_mvp.worker.helpers.cost_and_runtime import record_llm_call
from solantis_mvp.worker.helpers.llm_config import get_judge_llm
from solantis_mvp.worker.helpers.run_records import ToolCallRecord

PROMPTS_DIR = Path(__file__).with_name('prompts')
# the repo's copies of the gold files, as gold/{dataset}/v{n}/
GOLD_DIR = Path(__file__).with_name('gold')
GOLD_FILE_NAME = 'gold_tool_calls.yaml'
# the judge sees the start of each result; enough to see what a call found,
# and a run of 45 calls stays at a few cents
MAX_RESULT_CHARS = 500
# the calls the planner agent ran; plan submissions and calls that ran no
# tool are left out
JUDGED_STATUSES = ('ran', 'failed')
QUESTION_PER_CALL = (
    'Does this call do the work of a call in a gold sequence ("gold") or '
    'in an acceptable sequence ("acceptable"), finding out something no '
    'earlier call of this run found out? Otherwise "no".'
)
QUESTION_GOLD = (
    'Does the sequence find out everything one of the gold sequences finds '
    'out, in an order that works?'
)
QUESTION_ACCEPTABLE = (
    'If not, does it do so for one of the acceptable sequences?'
)

JudgeAnswer = Literal['yes', 'no', 'cant_tell']
# the answer for one call: the kind of sequence whose work it does, or "no"
# for a call that adds nothing or repeats an earlier one
CallAnswer = Literal['gold', 'acceptable', 'no', 'cant_tell']


class GoldToolCall(BaseModel):
    """One call of a gold or acceptable sequence."""

    tool: str
    # only the arguments that matter for the match
    arguments: dict[str, Any]
    # what the call has to find out; the judge matches on it
    purpose: str


class GoldSequence(BaseModel):
    """One of the best known sequences of calls."""

    name: str
    # why no other sequence is clearly better, e.g. its cost or its calls
    why_gold: str
    calls: list[GoldToolCall]


class AcceptableSequence(BaseModel):
    """A sequence of calls that is fine, though a gold one is better."""

    name: str
    why_acceptable: str
    calls: list[GoldToolCall]


class GoldToolCalls(BaseModel):
    """A dataset's gold tool call sequences and the acceptable ones."""

    dataset: str
    version: str
    approved_on: date
    drafted_from_run: str
    # several sequences when none is clearly better than the others
    gold: list[GoldSequence] = Field(min_length=1)
    acceptable: list[AcceptableSequence] = []


class JudgeVerdict(BaseModel):
    """The judge's answer to one question."""

    answer: JudgeAnswer = Field(description='"yes", "no" or "cant_tell".')
    reason: str = Field(description='One or two sentences on why.')


class JudgedCall(BaseModel):
    """The judge's answer for one call of the agent."""

    position: int = Field(
        description="The call's position, as given in the agent's calls."
    )
    answer: CallAnswer = Field(
        description='"gold", "acceptable", "no" or "cant_tell".'
    )
    reason: str = Field(description='One or two sentences on why.')


class JudgeReply(BaseModel):
    """The judge's answers to all questions about one run."""

    tool_calls: list[JudgedCall] = Field(
        description='Question 1: one answer per call of the agent, in order.'
    )
    matches_gold: JudgeVerdict = Field(description='Question 2.')
    matches_acceptable: JudgeVerdict = Field(description='Question 3.')


@dataclass
class JudgeResponse:
    """The judge's reply with what the call used and cost."""

    reply: JudgeReply
    model: str
    input_tokens: int
    output_tokens: int
    # None when the model has no known price
    cost_usd: Optional[float]


class JudgeQuestion(BaseModel):
    """One question to the judge, with its answer."""

    question: str
    # the call the question is about; None for the questions on the sequence
    tool_call_position: Optional[int]
    answer: JudgeAnswer | CallAnswer
    reason: str


class ToolCallScores(BaseModel):
    """The scores code makes from the judge's answers."""

    tool_call_sequence_match: Literal['gold', 'acceptable', 'no_match']
    no_match_tool_calls: int
    judge_cant_tell_answers: int


class JudgeRecord(BaseModel):
    """Everything the judge said about one run, and what it cost."""

    run_id: str
    model: str
    prompt_version: str
    input_tokens: int
    output_tokens: int
    cost_usd: Optional[float]
    questions: list[JudgeQuestion]
    scores: ToolCallScores


class RunToolCallScores(BaseModel):
    """A run's tool call scores, with the judge's record if it answered."""

    rejected_plans: int
    # None when the dataset has no gold file or the judge call failed
    judge: Optional[JudgeRecord] = None
    # why the judge scores are missing
    warning: Optional[str] = None


def count_rejected_plans(tool_calls: list[ToolCallRecord]) -> int:
    """Count the plans the planner agent submitted that broke a rule.

    Args:
        tool_calls: The run's tool calls, as the worker saved them.

    Returns:
        The number of rejected plans.
    """
    rejected_plans = sum(
        1 for call in tool_calls if call.status == 'rejected_plan'
    )
    return rejected_plans


class GoldFileMismatchError(Exception):
    """The repo's copy of a gold file differs from the one in S3."""


def read_file_if_present(path: str) -> bytes | None:
    """Read a local or S3 file that may not exist.

    Args:
        path: The file's local path or S3 address.

    Returns:
        The file's content, or None when it doesn't exist.
    """
    file_system, file_path = fsspec.core.url_to_fs(path)
    content = (
        file_system.cat_file(file_path)
        if file_system.exists(file_path)
        else None
    )
    return content


def load_gold_files(
    test_case_paths: list[str],
) -> dict[str, Optional[GoldToolCalls]]:
    """Read the gold file of each test case, after checking that the
    repo's copy is the same as the one in S3.

    Args:
        test_case_paths: The test cases' S3 folders, e.g.
            's3://bucket/offline/test_cases/rental_listings/v0'.

    Returns:
        Per test case folder its gold file, or None when neither the repo
        nor S3 has one.

    Raises:
        GoldFileMismatchError: One of the two copies is missing or they
            differ, so the evaluation must not start.
    """
    gold_files: dict[str, Optional[GoldToolCalls]] = {}
    for test_case_path in test_case_paths:
        name = shorten_test_case(test_case_path)
        repo_path = GOLD_DIR / name / GOLD_FILE_NAME
        s3_path = f'{test_case_path.rstrip("/")}/{GOLD_FILE_NAME}'
        repo_content = read_file_if_present(str(repo_path))
        s3_content = read_file_if_present(s3_path)
        if repo_content != s3_content:
            raise GoldFileMismatchError(
                f'{repo_path} and {s3_path} differ; upload the approved '
                'file to S3 or copy it into the repo'
            )
        gold_files[test_case_path] = (
            None
            if repo_content is None
            else GoldToolCalls.model_validate(yaml.safe_load(repo_content))
        )
    return gold_files


def write_judge_input(
    gold: GoldToolCalls, judged_calls: list[ToolCallRecord]
) -> str:
    """Write the judge's input: the gold sequences, the acceptable ones and
    the agent's calls.

    Args:
        gold: The dataset's gold file.
        judged_calls: The calls the judge answers for, each with its
            position among all the run's calls.

    Returns:
        The text of the judge's message.
    """
    gold_text = yaml.safe_dump(
        [sequence.model_dump() for sequence in gold.gold], sort_keys=False
    )
    acceptable_text = (
        yaml.safe_dump(
            [sequence.model_dump() for sequence in gold.acceptable],
            sort_keys=False,
        )
        if gold.acceptable
        else 'None.'
    )
    calls_text = yaml.safe_dump(
        [
            {
                'position': call.position,
                'tool': call.name,
                'arguments': call.arguments,
                'result_start': call.result[:MAX_RESULT_CHARS],
            }
            for call in judged_calls
        ],
        sort_keys=False,
        allow_unicode=True,
    )
    judge_input = (
        f'## The gold sequences\n\n{gold_text}\n'
        f'## The acceptable sequences\n\n{acceptable_text}\n'
        f"## The agent's calls\n\n{calls_text}"
    )
    return judge_input


@traceable(name='tool_call_judge', run_type='chain')
def call_judge_llm(messages: list[BaseMessage]) -> JudgeResponse:
    """Ask the judge's LLM the questions about one run.

    Args:
        messages: The judge's prompt and its input.

    Returns:
        The judge's answers, its model, tokens and cost.
    """
    llm = get_judge_llm()
    # json_schema, because the judge's model doesn't support forced tool
    # calling
    structured_llm = llm.with_structured_output(
        JudgeReply, method='json_schema', include_raw=True
    )
    # with include_raw, the reply is a dict of 'raw', 'parsed' and
    # 'parsing_error'
    response = cast(dict[str, Any], structured_llm.invoke(messages))
    if response['parsed'] is None:
        raise ValueError(f'unreadable judge reply: {response["parsing_error"]}')
    usage = response['raw'].usage_metadata or {}
    judge_response = JudgeResponse(
        reply=response['parsed'],
        model=llm.model,
        input_tokens=usage.get('input_tokens', 0),
        output_tokens=usage.get('output_tokens', 0),
        cost_usd=record_llm_call('tool_call_judge', llm.model, usage),
    )
    return judge_response


def score_judge_reply(
    reply: JudgeReply, judged_positions: list[int]
) -> tuple[list[JudgeQuestion], ToolCallScores]:
    """Turn the judge's answers into the questions and the scores.

    Args:
        reply: The judge's answers.
        judged_positions: The positions of the calls the judge was asked
            about, in order.

    Returns:
        Every question with its answer and reason, and the scores.

    Raises:
        ValueError: The judge did not answer once for every call, in order.
    """
    positions = [call.position for call in reply.tool_calls]
    if positions != judged_positions:
        raise ValueError(
            f'the judge answered for calls {positions}, '
            f'not for calls {judged_positions}'
        )
    questions = [
        JudgeQuestion(
            question=QUESTION_PER_CALL,
            tool_call_position=call.position,
            answer=call.answer,
            reason=call.reason,
        )
        for call in reply.tool_calls
    ] + [
        JudgeQuestion(
            question=question,
            tool_call_position=None,
            answer=verdict.answer,
            reason=verdict.reason,
        )
        for question, verdict in (
            (QUESTION_GOLD, reply.matches_gold),
            (QUESTION_ACCEPTABLE, reply.matches_acceptable),
        )
    ]
    # a "cant_tell" counts as no match
    no_match_tool_calls = sum(
        1 for call in reply.tool_calls if call.answer in ('no', 'cant_tell')
    )
    only_gold_calls = all(call.answer == 'gold' for call in reply.tool_calls)
    covers_gold = reply.matches_gold.answer == 'yes'
    covers_acceptable = reply.matches_acceptable.answer == 'yes'
    # gold: only gold calls; acceptable: no call that adds nothing, with a
    # gold or an acceptable sequence covered; any wasted call is no_match
    sequence_match: Literal['gold', 'acceptable', 'no_match'] = 'no_match'
    if covers_gold and only_gold_calls:
        sequence_match = 'gold'
    elif (covers_gold or covers_acceptable) and no_match_tool_calls == 0:
        sequence_match = 'acceptable'
    scores = ToolCallScores(
        tool_call_sequence_match=sequence_match,
        no_match_tool_calls=no_match_tool_calls,
        judge_cant_tell_answers=sum(
            1 for question in questions if question.answer == 'cant_tell'
        ),
    )
    return questions, scores


def score_tool_calls(
    run_id: str,
    tool_calls: list[ToolCallRecord],
    gold: Optional[GoldToolCalls],
    prompt_version: str,
) -> RunToolCallScores:
    """Score a run's tool calls: count its rejected plans, and ask the judge
    how they compare with the gold sequences.

    Args:
        run_id: The run's id.
        tool_calls: The run's tool calls, as the worker saved them.
        gold: The dataset's gold file; None when the dataset has none.
        prompt_version: The version of the judge's prompt, e.g. '0'.

    Returns:
        The rejected plans, and the judge's record or why it is missing. A
        failed judge call never raises, so the run keeps its other scores.
    """
    scores = RunToolCallScores(rejected_plans=count_rejected_plans(tool_calls))
    if gold is None:
        scores.warning = 'the dataset has no gold_tool_calls.yaml'
        return scores
    judged_calls = [
        call for call in tool_calls if call.status in JUDGED_STATUSES
    ]
    prompt = (PROMPTS_DIR / f'tool_call_judge_v{prompt_version}.md').read_text()
    messages: list[BaseMessage] = [
        SystemMessage(content=prompt),
        HumanMessage(content=write_judge_input(gold, judged_calls)),
    ]
    try:
        response = call_judge_llm(messages)
        questions, judge_scores = score_judge_reply(
            response.reply, [call.position for call in judged_calls]
        )
    except Exception as error:
        scores.warning = f'the judge call failed: {error!r}'
        return scores
    scores.judge = JudgeRecord(
        run_id=run_id,
        model=response.model,
        prompt_version=prompt_version,
        input_tokens=response.input_tokens,
        output_tokens=response.output_tokens,
        cost_usd=response.cost_usd,
        questions=questions,
        scores=judge_scores,
    )
    return scores


def save_judge_record(run_dir: str, record: JudgeRecord) -> str:
    """Save the judge's record in a run's folder of an evaluation.

    Args:
        run_dir: The run's results folder, local or in S3.
        record: The judge's record.

    Returns:
        The file's path; a new prompt version gets a new file.
    """
    path = f'{run_dir.rstrip("/")}/judge_v{record.prompt_version}.json'
    with fsspec.open(path, 'w') as file:
        file.write(record.model_dump_json(indent=2))
    return path
