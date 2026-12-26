"""Run Solantis on the test datasets and show its scores, cost and time."""

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import httpx
import polars as pl
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from check_evals_needed import MIN_RELEASE_RUNS
from check_release import (
    RunSpending,
    Spending,
    build_run_spread,
    load_release_thresholds,
    print_run_spread,
    read_evaluation_results,
    run_release_check,
    save_spending,
)
from compare_langsmith_with_s3 import (
    LANGSMITH_ERRORS,
    MAX_WAIT_SECONDS,
    check_and_save,
    list_warnings,
)
from dotenv import load_dotenv
from langsmith import Client
from pydantic import ValidationError
from release_status import (
    build_release_label,
    is_on_github,
    restart_release_check,
    send_verdict,
    wait_for_evaluation,
)
from solantis_adapter import (
    SolantisRunError,
    read_run_usage,
    read_tool_calls,
)
from solantis_adapter import settings as eval_settings
from solantis_evals.cli import (
    RunProgress,
    print_failed_checks,
    print_table,
    print_test_cases,
    print_verdict,
    shorten_test_case,
)
from solantis_evals.config import EvalConfig, load_config
from solantis_evals.errors import ConfigError
from solantis_evals.harness import EvalResult, evaluate
from tool_call_scores import (
    QUESTION_ACCEPTABLE,
    QUESTION_GOLD,
    GoldFileMismatchError,
    GoldToolCalls,
    JudgeRecord,
    RunToolCallScores,
    load_gold_files,
    save_judge_record,
    score_tool_calls,
)

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.helpers.llm_config import (
    get_engineer_llm,
    get_judge_llm,
    get_planner_llm,
    get_profiler_llm,
    get_summary_llm,
    get_translator_llm,
)
from solantis_mvp.worker.helpers.run_records import read_tracing_project
from solantis_operators.web_lookup.extract import EXTRACT_MODEL

BACKEND_DIR = Path(__file__).parents[1]
CONFIG_PATH = Path(__file__).with_name('config.yaml')
RELEASE_THRESHOLDS_PATH = Path(__file__).with_name('release_thresholds.yaml')
# the LangSmith dataset that groups all evaluations, so they can be compared
LANGSMITH_DATASET = 'solantis-evals'
# LangSmith rejects scores with more decimals
SCORE_DECIMALS = 4
# the columns of a run's results that are sent to LangSmith as scores
SCORE_COLUMNS = [
    'accuracy',
    'recall',
    'fabrication',
    'non_destructiveness',
    'passed',
    'adapter_seconds',
    'adapter_metadata_planning_cost_usd',
    'adapter_metadata_planning_seconds',
    'adapter_metadata_execution_cost_usd',
    'adapter_metadata_execution_seconds',
    'adapter_metadata_rejected_plans',
]
# the tool call sequence match as a score, so runs can be sorted by it
SEQUENCE_MATCH_SCORES = {'gold': 1.0, 'acceptable': 0.5, 'no_match': 0.0}
# the scores of an experiment where a lower value is better, so LangSmith
# doesn't color a cheap or fast run as bad
LOWER_IS_BETTER_SCORES = [
    'fabrication',
    'cost_usd',
    'total_cost_usd',
    'planning_cost_usd',
    'execution_cost_usd',
    'adapter_seconds',
    'planning_seconds',
    'execution_seconds',
    'judge_cost_usd',
    'rejected_plans',
    'no_match_tool_calls',
    'judge_cant_tell_answers',
]
# the run id at the start of a failed run's error, e.g.
# 'SolantisRunError: run 0b9c1f3e-...: The plan could not be carried out.'
FAILED_RUN_PATTERN = re.compile(
    rf'^{SolantisRunError.__name__}: run ([0-9a-f-]{{36}}): '
)


def find_run_id(run: dict[str, Any]) -> str | None:
    """Find the id of a Solantis run in its evaluation results.

    Args:
        run: The run's row of results.

    Returns:
        The run's id, or None when the API started no run.
    """
    run_id = run.get('adapter_metadata_run_id')
    if run_id is None and run['errors']:
        # a failed run has its id only in its error
        match = FAILED_RUN_PATTERN.match(run['errors'][0])
        run_id = match.group(1) if match else None
    return run_id


def evaluate_and_save_spending(
    config: EvalConfig, resume_dir: str | None = None
) -> tuple[EvalResult, Spending]:
    """Run and score the system, and save what the evaluation cost.

    Args:
        config: The evaluation's settings.
        resume_dir: The results folder of an interrupted evaluation to
            continue; None starts a new one.

    Returns:
        The evaluation's result, and the cost of each run and in total.
    """
    progress = RunProgress(len(config.test_cases) * config.runs_per_test_case)
    with progress.progress:
        result = evaluate(
            config,
            resume_dir=resume_dir,
            on_run_started=progress.on_run_started,
            on_run_finished=progress.on_run_finished,
        )

    runs = []
    for run in result.run_results_df.to_dicts():
        run_id = find_run_id(run)
        usage = None
        # the runs are paid for, so an S3 error costs only this run's cost,
        # not the whole spending record
        try:
            usage = None if run_id is None else read_run_usage(run_id)
        except ClientError as error:
            print(f'⚠️  The cost of run {run_id} could not be read: {error}')
        cost_usd = (
            None
            if usage is None or usage.cost_usd is None
            else round(usage.cost_usd, SCORE_DECIMALS)
        )
        runs.append(
            RunSpending(
                test_case=run['test_case'],
                run_number=run['run_number'],
                run_id=run_id,
                cost_usd=cost_usd,
                cost_is_complete=(
                    usage is not None
                    and usage.run_ended
                    and cost_usd is not None
                ),
            )
        )
    total_cost_usd = sum(run.cost_usd or 0.0 for run in runs)
    spending = Spending(
        evaluation_id=result.evaluation_id,
        total_cost_usd=round(total_cost_usd, SCORE_DECIMALS),
        runs=runs,
    )
    save_spending(result.evaluation_dir, spending)
    return result, spending


def score_runs_tool_calls(
    result: EvalResult,
    spending: Spending,
    gold_files: dict[str, GoldToolCalls | None],
    prompt_version: str,
) -> list[RunToolCallScores | None]:
    """Score the tool calls of every run, save the judge's file in each run's
    folder, and add the judge's cost to the spending record.

    Args:
        result: The evaluation's result.
        spending: What the evaluation cost; the judge's costs are added.
        gold_files: Per test case folder its gold file, or None.
        prompt_version: The version of the judge's prompt, e.g. '0'.

    Returns:
        Per run its tool call scores, in the order of the runs; None for a
        run the API never started or whose tool calls were not saved.
    """
    all_scores: list[RunToolCallScores | None] = []
    for run, run_spending in zip(
        result.run_results_df.to_dicts(), spending.runs, strict=True
    ):
        tool_calls = None
        # the runs are paid for, so an S3 error costs only this run's scores
        try:
            if run_spending.run_id is not None:
                tool_calls = read_tool_calls(run_spending.run_id)
        except ClientError as error:
            print(
                f'⚠️  The tool calls of run {run_spending.run_id} could '
                f'not be read: {error}'
            )
        if run_spending.run_id is None or tool_calls is None:
            all_scores.append(None)
            continue
        scores = score_tool_calls(
            run_spending.run_id,
            tool_calls,
            gold_files[run['test_case']],
            prompt_version,
        )
        if scores.judge is not None:
            # the folder solantis-evals saved the run's results in, e.g.
            # <evaluation_dir>/runs/rental_listings/v0/run_1; a saved
            # evaluation read from S3 brings the folder it found
            run_dir = run.get('run_dir') or (
                f'{result.evaluation_dir}/runs/'
                f'{shorten_test_case(run["test_case"])}/'
                f'run_{run["run_number"]}'
            )
            save_judge_record(run_dir, scores.judge)
            # a run scored again, e.g. by a new prompt version, adds the new
            # judge call's cost to what was already paid
            if scores.judge.cost_usd is not None:
                run_spending.judge_cost_usd = round(
                    (run_spending.judge_cost_usd or 0.0)
                    + scores.judge.cost_usd,
                    SCORE_DECIMALS,
                )
        all_scores.append(scores)
    total_cost_usd = sum(
        (run.cost_usd or 0.0) + (run.judge_cost_usd or 0.0)
        for run in spending.runs
    )
    spending.total_cost_usd = round(total_cost_usd, SCORE_DECIMALS)
    return all_scores


def find_trace_urls(spending: Spending) -> list[dict[str, str]]:
    """Find the LangSmith links to each run's planning and execution traces.

    Args:
        spending: What the evaluation cost, with each run's id.

    Returns:
        Per run, in the order of the runs, its links by trace name, e.g.
        {'planning_trace': 'https://...'}; empty without tracing.
    """
    project = read_tracing_project(Client())
    all_urls = []
    for run in spending.runs:
        usage = None if run.run_id is None else read_run_usage(run.run_id)
        urls = {}
        if project is not None and usage is not None:
            for name, trace_id in (
                ('planning_trace', usage.planning_trace_id),
                ('execution_trace', usage.execution_trace_id),
            ):
                if trace_id is not None:
                    urls[name] = (
                        f'{project.url}/r/{trace_id}?trace_id={trace_id}'
                    )
        all_urls.append(urls)
    return all_urls


def list_judge_reasons(judge: JudgeRecord) -> list[str]:
    """List each "no" and "cant_tell" of the judge with its reason.

    Args:
        judge: The judge's record of one run.

    Returns:
        One line per answer, e.g. 'call 3: no, repeats call 1'.
    """
    covers_gold = any(
        question.question == QUESTION_GOLD and question.answer == 'yes'
        for question in judge.questions
    )
    lines = []
    for question in judge.questions:
        # question 3 is answered "no" on purpose when a gold sequence is
        # covered, so its "no" says nothing then
        skipped = question.answer in ('yes', 'gold', 'acceptable') or (
            question.question == QUESTION_ACCEPTABLE and covers_gold
        )
        if skipped:
            continue
        subject = (
            'sequence'
            if question.tool_call_position is None
            else f'call {question.tool_call_position}'
        )
        lines.append(f'{subject}: {question.answer}, {question.reason}')
    return lines


def build_tool_call_score_rows(
    scores: RunToolCallScores | None,
) -> list[dict[str, Any]]:
    """Build a run's tool call scores as LangSmith scores.

    Args:
        scores: The run's tool call scores, or None.

    Returns:
        The scores in the form of an experiment row, the judge's reasons
        for a "no" or "cant_tell" as the comments; empty for None.
    """
    rows: list[dict[str, Any]] = []
    if scores is None:
        return rows
    rows.append({'key': 'rejected_plans', 'score': scores.rejected_plans})
    judge = scores.judge
    if judge is None:
        return rows
    # each "no" and "cant_tell" with its reason, e.g. 'call 3: no, repeats
    # call 1'
    reasons = '\n'.join(list_judge_reasons(judge))
    match = judge.scores.tool_call_sequence_match
    rows += [
        {
            'key': 'tool_call_sequence_match',
            'score': SEQUENCE_MATCH_SCORES[match],
            'value': match,
            'comment': reasons or None,
        },
        {
            'key': 'no_match_tool_calls',
            'score': judge.scores.no_match_tool_calls,
            'comment': reasons or None,
        },
        {
            'key': 'judge_cant_tell_answers',
            'score': judge.scores.judge_cant_tell_answers,
        },
    ]
    if judge.cost_usd is not None:
        rows.append(
            {
                'key': 'judge_cost_usd',
                'score': round(judge.cost_usd, SCORE_DECIMALS),
            }
        )
    return rows


def build_experiment(
    result: EvalResult,
    spending: Spending,
    label: dict[str, str],
    all_tool_call_scores: list[RunToolCallScores | None],
    trace_urls: list[dict[str, str]],
) -> dict[str, Any]:
    """Build what LangSmith stores as one experiment.

    Args:
        result: The evaluation's result.
        spending: What the evaluation cost.
        label: The versions that were evaluated, e.g. {'commit': '18df5ca'}.
        all_tool_call_scores: Per run its tool call scores, or None.
        trace_urls: Per run the links to its traces, e.g.
            {'planning_trace': 'https://...'}.

    Returns:
        The body of LangSmith's request to upload an experiment.
    """
    rows = []
    for run, run_spending, run_scores, run_trace_urls in zip(
        result.run_results_df.to_dicts(),
        spending.runs,
        all_tool_call_scores,
        trace_urls,
        strict=True,
    ):
        values = {
            name.removeprefix('adapter_metadata_'): run.get(name)
            for name in SCORE_COLUMNS
        }
        values['cost_usd'] = run_spending.cost_usd
        test_case = shorten_test_case(run['test_case'])
        scores = [
            {'key': name, 'score': round(float(value), SCORE_DECIMALS)}
            for name, value in values.items()
            if value is not None
        ]
        # the judge's scores, and the rejected plans counted again from the
        # saved tool calls, which replace the adapter's count
        tool_call_rows = build_tool_call_score_rows(run_scores)
        tool_call_keys = {row['key'] for row in tool_call_rows}
        scores = [
            score for score in scores if score['key'] not in tool_call_keys
        ] + tool_call_rows
        rows.append(
            {
                # all runs of a test case share a row, in every experiment
                'row_id': str(uuid5(NAMESPACE_URL, run['test_case'])),
                'run_name': f'{test_case} run {run["run_number"]}',
                'inputs': {'test_case': test_case},
                'actual_outputs': {
                    'run_id': run_spending.run_id,
                    **run_trace_urls,
                },
                'evaluation_scores': scores,
                'start_time': run['harness_started_at'].isoformat(),
                'end_time': run['harness_finished_at'].isoformat(),
                'error': '; '.join(run['errors']) or None,
            }
        )
    experiment = {
        'experiment_name': result.evaluation_id,
        'dataset_name': LANGSMITH_DATASET,
        'experiment_start_time': min(row['start_time'] for row in rows),
        'experiment_end_time': max(row['end_time'] for row in rows),
        'experiment_metadata': label,
        'summary_experiment_scores': [
            {'key': 'total_cost_usd', 'score': spending.total_cost_usd}
        ],
        'results': rows,
    }
    return experiment


def upload_experiment(experiment: dict[str, Any]) -> str:
    """Upload an evaluation to LangSmith as one experiment.

    LangSmith creates a setting for each new score on upload. Afterwards,
    the cost and time scores are set to lower is better.

    Args:
        experiment: The request's body.

    Returns:
        The experiment's address in LangSmith.

    Raises:
        httpx.HTTPError: LangSmith rejected the upload or did not answer.
    """
    response = httpx.post(
        f'{os.environ["LANGSMITH_ENDPOINT"]}/api/v1/datasets/upload-experiment',
        headers={'x-api-key': os.environ['LANGSMITH_API_KEY']},
        json=experiment,
        timeout=60.0,
    )
    if response.is_error:
        raise httpx.HTTPStatusError(
            f'HTTP {response.status_code}: {response.text}',
            request=response.request,
            response=response,
        )
    client = Client()
    for setting in client.list_feedback_configs(
        feedback_key=LOWER_IS_BETTER_SCORES
    ):
        if not setting.is_lower_score_better:
            client.update_feedback_config(
                setting.feedback_key, is_lower_score_better=True
            )
    project = client.read_project(
        project_id=response.json()['experiment']['id']
    )
    return str(project.url)


def print_runs(result: EvalResult, spending: Spending) -> None:
    """Print the cost and time of each run, and why a run failed.

    Args:
        result: The evaluation's result.
        spending: What the evaluation cost.

    Returns:
        None.
    """
    rows = []
    reasons = []
    for run, run_spending in zip(
        result.run_results_df.to_dicts(), spending.runs, strict=True
    ):
        name = f'{shorten_test_case(run["test_case"])} run {run["run_number"]}'
        cells = {'Run': name, 'Run id': run_spending.run_id or 'not started'}
        for title, cost in (
            ('Cost', run_spending.cost_usd),
            ('Planning cost', run.get('adapter_metadata_planning_cost_usd')),
            ('Execution cost', run.get('adapter_metadata_execution_cost_usd')),
        ):
            cells[title] = '?' if cost is None else f'${cost:.4f}'
        for title, seconds in (
            ('Planning time', run.get('adapter_metadata_planning_seconds')),
            ('Execution time', run.get('adapter_metadata_execution_seconds')),
        ):
            cells[title] = '?' if seconds is None else f'{seconds:.0f}s'
        rows.append(cells)
        reasons += [f'❌ {name} failed: {error}' for error in run['errors']]
    print_table(pl.DataFrame(rows))
    for reason in reasons:
        print(reason)


def print_tool_call_scores(
    result: EvalResult,
    all_tool_call_scores: list[RunToolCallScores | None],
) -> None:
    """Print each run's tool call scores, every "no" and "cant_tell" of the
    judge with its reason, and why a run has no judge scores.

    Args:
        result: The evaluation's result.
        all_tool_call_scores: Per run its tool call scores, or None.

    Returns:
        None.
    """
    rows = []
    lines = []
    for run, scores in zip(
        result.run_results_df.to_dicts(), all_tool_call_scores, strict=True
    ):
        name = f'{shorten_test_case(run["test_case"])} run {run["run_number"]}'
        if scores is None:
            lines.append(f'⚠️  {name}: its tool calls were not saved')
            continue
        judge = scores.judge
        cells: dict[str, str] = {
            'Run': name,
            'Sequence match': '?',
            'No match calls': '?',
            "Can't tell": '?',
            'Rejected plans': str(scores.rejected_plans),
            'Judge cost': '?',
        }
        if judge is not None:
            cells['Sequence match'] = judge.scores.tool_call_sequence_match
            cells['No match calls'] = str(judge.scores.no_match_tool_calls)
            cells["Can't tell"] = str(judge.scores.judge_cant_tell_answers)
            if judge.cost_usd is not None:
                cells['Judge cost'] = f'${judge.cost_usd:.4f}'
            lines += [f'{name}, {line}' for line in list_judge_reasons(judge)]
        if scores.warning is not None:
            lines.append(f'⚠️  {name}: {scores.warning}')
        rows.append(cells)
    if rows:
        print_table(pl.DataFrame(rows))
    for line in lines:
        print(line)


def parse_arguments() -> argparse.Namespace:
    """Read the command line.

    Returns:
        The arguments dataset, runs and resume, each None when not given,
        and release, False when not given.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--release',
        action='store_true',
        help=(
            'check a release: run every dataset 3 times and say GO or NO-GO; '
            'allows --resume only'
        ),
    )
    parser.add_argument(
        '--dataset', help='run only this dataset, e.g. rental_listings'
    )
    parser.add_argument(
        '--runs', type=int, help='the number of runs per dataset'
    )
    parser.add_argument(
        '--resume',
        metavar='EVALUATION_DIR',
        help=(
            'continue an interrupted evaluation in its results folder; give '
            'the same --dataset and --runs it was started with'
        ),
    )
    arguments = parser.parse_args()
    # a release is checked on every dataset, with every run, no shortcut
    for option, value in (
        ('--dataset', arguments.dataset),
        ('--runs', arguments.runs),
    ):
        if arguments.release and value is not None:
            parser.error(
                f'--release checks every dataset {MIN_RELEASE_RUNS} times, '
                f'so it does not allow {option}'
            )
    return arguments


def run_git(*arguments: str) -> str:
    """Run a git command in the backend folder.

    Args:
        arguments: The command's parts, e.g. 'status', '--porcelain'.

    Returns:
        What the command printed.
    """
    output = subprocess.run(
        ['git', *arguments],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    return output


def build_label(commit: str, judge_prompt_version: str) -> dict[str, str]:
    """Name the versions, prompts and models that an evaluation runs.

    Args:
        commit: The evaluated commit's short SHA.
        judge_prompt_version: The version of the judge's prompt, e.g. '0'.

    Returns:
        The names and their values, e.g. {'commit': '18df5ca',
        'planner_model': '...'}.
    """
    label = {
        'app_version': settings.app_version,
        'planner_prompt_version': settings.planner_system_prompt_version,
        'commit': commit,
        # only evaluations scored by the same judge can be compared
        'judge_model': get_judge_llm().model,
        'judge_prompt_version': judge_prompt_version,
        'planner_model': get_planner_llm().model,
        'engineer_model': get_engineer_llm().model,
        'profiler_model': get_profiler_llm().model,
        'summary_model': get_summary_llm().model,
        'translator_model': get_translator_llm().model,
        'web_value_extraction_model': EXTRACT_MODEL,
        **settings.prompt_versions,
    }
    return label


def main() -> None:
    """Run one evaluation from the command line and show its results.

    Returns:
        None; the exit code is 0 when the evaluation passed, or with
        --release when the release check says GO; 1 otherwise; 2 when it
        could not start.
    """
    load_dotenv()
    arguments = parse_arguments()

    # check that all is committed in backend/; should be empty to make sure
    # evals get indexed with a commit that matches the current code in the repo
    changes = run_git('status', '--porcelain', '--', '.')
    if changes:
        print(f'Commit the changes in backend/ first:\n{changes}')
        sys.exit(2)
    missing_settings = [
        name
        for name in ('LANGSMITH_ENDPOINT', 'LANGSMITH_API_KEY')
        if not os.environ.get(name)
    ]
    if not settings.eval_storage_uri:
        missing_settings.append('EVAL_STORAGE_URI')
    if missing_settings:
        print(f'Set in backend/.env first: {", ".join(missing_settings)}')
        sys.exit(2)

    # read before the runs, since the branch may get new commits meanwhile
    commit = run_git('rev-parse', 'HEAD')
    if arguments.release:
        try:
            commit_is_on_github = is_on_github(commit)
        except (subprocess.CalledProcessError, OSError) as error:
            print(f'GitHub could not be asked for commit {commit}: {error}')
            sys.exit(2)
        if not commit_is_on_github:
            print(
                f'Push commit {commit} first, so the verdict can be attached '
                'to it on GitHub'
            )
            sys.exit(2)

    prompt_version = eval_settings.eval_judge_prompt_version
    label = build_label(run_git('rev-parse', '--short', 'HEAD'), prompt_version)
    try:
        config = load_config(CONFIG_PATH)
        changed_settings: dict[str, Any] = {
            'system_version': (
                f'{label["app_version"]}_planner'
                f'{label["planner_prompt_version"]}_{label["commit"]}'
            )
        }
        if arguments.runs is not None:
            changed_settings['runs_per_test_case'] = arguments.runs
        if arguments.dataset is not None:
            # the dataset's name is the folder above its version
            changed_settings['test_cases'] = [
                path
                for path in config.test_cases
                if path.split('/')[-2] == arguments.dataset
            ]
            if not changed_settings['test_cases']:
                names = [path.split('/')[-2] for path in config.test_cases]
                print(
                    f'No dataset {arguments.dataset} in evals/config.yaml. '
                    f'Its datasets: {", ".join(names)}'
                )
                sys.exit(2)
        config = EvalConfig.model_validate(
            config.model_dump() | changed_settings
        )
        # checked before the first paid run, as the thresholds file is
        try:
            release_thresholds = load_release_thresholds(
                RELEASE_THRESHOLDS_PATH
            )
        except ValidationError as error:
            print(f'The evaluation could not start: {error}')
            sys.exit(2)
        if arguments.release and config.runs_per_test_case < MIN_RELEASE_RUNS:
            print(
                f'--release needs runs_per_test_case of at least '
                f'{MIN_RELEASE_RUNS} in evals/config.yaml'
            )
            sys.exit(2)
        gold_files = load_gold_files(config.test_cases)
        result, spending = evaluate_and_save_spending(
            config, resume_dir=arguments.resume
        )
    except (ConfigError, GoldFileMismatchError) as error:
        print(f'The evaluation could not start: {error}')
        sys.exit(2)

    all_tool_call_scores = score_runs_tool_calls(
        result, spending, gold_files, prompt_version
    )
    save_spending(result.evaluation_dir, spending)

    # all runs share the time to wait for their traces
    deadline = time.monotonic() + MAX_WAIT_SECONDS
    for run in spending.runs:
        if run.run_id is not None:
            check = check_and_save(
                str(eval_settings.eval_user_id), run.run_id, deadline
            )
            for warning in list_warnings(check):
                print(warning)

    print_test_cases(result)
    print_failed_checks(result, config.thresholds)
    print_runs(result, spending)
    print_tool_call_scores(result, all_tool_call_scores)
    print_verdict(result, config.min_generalization_rate)
    incomplete_runs = [run for run in spending.runs if not run.cost_is_complete]
    if incomplete_runs:
        print(
            f'⚠️  The full cost of {len(incomplete_runs)} runs is not known, '
            'so the total is higher'
        )
    print(f'Total cost: ${spending.total_cost_usd:.4f}')

    verdict = None
    if arguments.release:
        verdict = run_release_check(
            result.evaluation_dir,
            str(config.results_dir),
            config.thresholds,
            release_thresholds,
        ).verdict
        label |= build_release_label(verdict, config.test_cases, commit)
    else:
        print_run_spread(
            build_run_spread(
                read_evaluation_results(result.evaluation_dir), None
            )
        )

    # uploaded last, so that the evaluation in LangSmith names the verdict
    experiment_url = None
    try:
        experiment_url = upload_experiment(
            build_experiment(
                result,
                spending,
                label,
                all_tool_call_scores,
                find_trace_urls(spending),
            )
        )
        print(f'\nLangSmith: {experiment_url}')
    except (httpx.HTTPError, *LANGSMITH_ERRORS) as error:
        print(f'⚠️  The scores were not uploaded to LangSmith: {error}')

    if verdict is None:
        sys.exit(0 if result.passed else 1)
    if experiment_url is None:
        print(
            'The verdict does not count without the upload. Upload it again, '
            'without new runs: poetry run python evals/run_evaluation.py '
            f'--release --resume {result.evaluation_dir}'
        )
        sys.exit(1)
    send_verdict(
        verdict,
        config.test_cases,
        config.runs_per_test_case,
        commit,
        experiment_url,
    )
    try:
        if not wait_for_evaluation(commit, result.evaluation_id):
            print('⚠️  LangSmith has not counted all runs yet')
    except (OSError, ValueError) as error:
        print(f'⚠️  LangSmith could not be asked for the runs: {error}')
    restart_release_check(commit)
    sys.exit(0 if verdict == 'GO' else 1)


if __name__ == '__main__':
    main()
