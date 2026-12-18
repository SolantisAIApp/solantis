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

import fsspec  # type: ignore[import-untyped]
import httpx
import polars as pl
from botocore.exceptions import ClientError  # type: ignore[import-untyped]
from compare_langsmith_with_s3 import (
    LANGSMITH_ERRORS,
    MAX_WAIT_SECONDS,
    check_and_save,
    list_warnings,
)
from dotenv import load_dotenv
from langsmith import Client
from pydantic import BaseModel
from solantis_adapter import SolantisRunError, read_run_usage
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

from solantis_mvp.worker.config import settings

BACKEND_DIR = Path(__file__).parents[1]
CONFIG_PATH = Path(__file__).with_name('config.yaml')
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
]
# the scores of an experiment where a lower value is better, so LangSmith
# doesn't color a cheap or fast run as bad
LOWER_IS_BETTER_SCORES = [
    'cost_usd',
    'total_cost_usd',
    'planning_cost_usd',
    'execution_cost_usd',
    'adapter_seconds',
    'planning_seconds',
    'execution_seconds',
]
# the run id at the start of a failed run's error, e.g.
# 'SolantisRunError: run 0b9c1f3e-...: The plan could not be carried out.'
FAILED_RUN_PATTERN = re.compile(
    rf'^{SolantisRunError.__name__}: run ([0-9a-f-]{{36}}): '
)


class RunSpending(BaseModel):
    """What one run of an evaluation cost."""

    test_case: str
    run_number: int
    # None when the API started no run
    run_id: str | None
    # with the decimals LangSmith can store; None when the worker saved no
    # cost, or an LLM call had no known price
    cost_usd: float | None
    # False when the run cost more than cost_usd says
    cost_is_complete: bool


class Spending(BaseModel):
    """What an evaluation cost, failed runs included."""

    evaluation_id: str
    # the known costs of all runs, with the decimals LangSmith can store
    total_cost_usd: float
    runs: list[RunSpending]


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
    with fsspec.open(f'{result.evaluation_dir}/spending.json', 'w') as file:
        file.write(spending.model_dump_json(indent=2))
    return result, spending


def build_experiment(
    result: EvalResult, spending: Spending, label: dict[str, str]
) -> dict[str, Any]:
    """Build what LangSmith stores as one experiment.

    Args:
        result: The evaluation's result.
        spending: What the evaluation cost.
        label: The versions that were evaluated, e.g. {'commit': '18df5ca'}.

    Returns:
        The body of LangSmith's request to upload an experiment.
    """
    rows = []
    for run, run_spending in zip(
        result.run_results_df.to_dicts(), spending.runs, strict=True
    ):
        values = {
            name.removeprefix('adapter_metadata_'): run.get(name)
            for name in SCORE_COLUMNS
        }
        values['cost_usd'] = run_spending.cost_usd
        test_case = shorten_test_case(run['test_case'])
        rows.append(
            {
                # all runs of a test case share a row, in every experiment
                'row_id': str(uuid5(NAMESPACE_URL, run['test_case'])),
                'run_name': f'{test_case} run {run["run_number"]}',
                'inputs': {'test_case': test_case},
                'actual_outputs': {'run_id': run_spending.run_id},
                'evaluation_scores': [
                    {'key': name, 'score': round(float(value), SCORE_DECIMALS)}
                    for name, value in values.items()
                    if value is not None
                ],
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


def parse_arguments() -> argparse.Namespace:
    """Read the command line.

    Returns:
        The arguments dataset, runs and resume, each None when not given.
    """
    parser = argparse.ArgumentParser(description=__doc__)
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


def main() -> None:
    """Run one evaluation from the command line and show its results.

    Returns:
        None; the exit code is 0 when the evaluation passed, 1 when it
        failed and 2 when it could not start.
    """
    load_dotenv()
    arguments = parse_arguments()

    # the commit in the label has to be the code behind the numbers
    changes = run_git('status', '--porcelain', '--', '.')
    if changes:
        print(f'Commit the changes in backend/ first:\n{changes}')
        sys.exit(2)
    missing_settings = [
        name
        for name in ('LANGSMITH_ENDPOINT', 'LANGSMITH_API_KEY')
        if not os.environ.get(name)
    ]
    if not settings.eval_records_uri:
        missing_settings.append('EVAL_RECORDS_URI')
    if missing_settings:
        print(f'Set in backend/.env first: {", ".join(missing_settings)}')
        sys.exit(2)

    label = {
        'app_version': settings.app_version,
        'planner_prompt_version': settings.planner_system_prompt_version,
        'commit': run_git('rev-parse', '--short', 'HEAD'),
    }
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
        result, spending = evaluate_and_save_spending(
            config, resume_dir=arguments.resume
        )
    except ConfigError as error:
        print(f'The evaluation could not start: {error}')
        sys.exit(2)

    # all runs share the time to wait for their traces
    deadline = time.monotonic() + MAX_WAIT_SECONDS
    for run in spending.runs:
        if run.run_id is not None:
            for warning in list_warnings(check_and_save(run.run_id, deadline)):
                print(warning)
    try:
        experiment_url = upload_experiment(
            build_experiment(result, spending, label)
        )
        print(f'\nLangSmith: {experiment_url}')
    except (httpx.HTTPError, *LANGSMITH_ERRORS) as error:
        print(f'⚠️  The scores were not uploaded to LangSmith: {error}')

    print_test_cases(result)
    print_failed_checks(result, config.thresholds)
    print_runs(result, spending)
    print_verdict(result, config.min_generalization_rate)
    incomplete_runs = [run for run in spending.runs if not run.cost_is_complete]
    if incomplete_runs:
        print(
            f'⚠️  The full cost of {len(incomplete_runs)} runs is not known, '
            'so the total is higher'
        )
    print(f'Total cost: ${spending.total_cost_usd:.4f}')
    sys.exit(0 if result.passed else 1)


if __name__ == '__main__':
    main()
