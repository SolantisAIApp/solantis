"""Score the tool calls of an evaluation's saved runs with the judge."""

import argparse
import sys
from datetime import datetime, timezone

import fsspec  # type: ignore[import-untyped]
import httpx
import polars as pl
from compare_langsmith_with_s3 import LANGSMITH_ERRORS
from dotenv import load_dotenv
from run_evaluation import (
    CONFIG_PATH,
    Spending,
    build_experiment,
    find_trace_urls,
    print_tool_call_scores,
    save_spending,
    score_runs_tool_calls,
    upload_experiment,
)
from solantis_adapter import settings as eval_settings
from solantis_evals.config import load_config
from solantis_evals.harness import EvalResult
from tool_call_scores import GoldFileMismatchError, load_gold_files

from solantis_mvp.worker.helpers.llm_config import get_judge_llm


def load_saved_evaluation(evaluation_dir: str) -> tuple[EvalResult, Spending]:
    """Read an evaluation's run results and spending record.

    Args:
        evaluation_dir: The evaluation's results folder.

    Returns:
        The evaluation as a result with its runs, in the order of the
        spending record, and what it cost.
    """
    with fsspec.open(f'{evaluation_dir}/spending.json', 'r') as file:
        spending = Spending.model_validate_json(file.read())
    file_system, folder = fsspec.core.url_to_fs(evaluation_dir)
    run_paths = sorted(file_system.glob(f'{folder}/runs/**/run.parquet'))
    # each run keeps the folder its results are in, so the judge's file goes
    # next to them, also in an evaluation saved under longer folder names
    runs_df = pl.concat(
        [
            pl.read_parquet(file_system.unstrip_protocol(path)).with_columns(
                run_dir=pl.lit(
                    file_system.unstrip_protocol(path.rsplit('/', 1)[0])
                )
            )
            for path in run_paths
        ],
        how='diagonal_relaxed',
    )
    # the runs in the order of the spending record, which is the order
    # solantis-evals ran them in
    order_df = pl.DataFrame(
        {
            'test_case': [run.test_case for run in spending.runs],
            'run_number': [run.run_number for run in spending.runs],
        }
    )
    runs_df = order_df.join(
        runs_df,
        on=['test_case', 'run_number'],
        how='left',
        maintain_order='left',
    )
    result = EvalResult(
        evaluation_id=spending.evaluation_id,
        evaluation_dir=evaluation_dir,
        run_results_df=runs_df,
        column_results_df=pl.DataFrame(),
        test_cases_df=pl.DataFrame(),
        generalization_rate=0.0,
        passed=False,
    )
    return result, spending


def main() -> None:
    """Score one saved evaluation from the command line.

    Returns:
        None; the exit code is 2 when the scoring could not start.
    """
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        'evaluation_id', help='e.g. 2026-12-18_0652_0.4.2_planner13_34fb7f6'
    )
    arguments = parser.parse_args()

    config = load_config(CONFIG_PATH)
    evaluation_dir = (
        f'{config.results_dir.rstrip("/")}/{arguments.evaluation_id}'
    )
    result, spending = load_saved_evaluation(evaluation_dir)
    prompt_version = eval_settings.eval_judge_prompt_version
    try:
        gold_files = load_gold_files(
            sorted(set(result.run_results_df['test_case'].to_list()))
        )
    except GoldFileMismatchError as error:
        print(f'The scoring could not start: {error}')
        sys.exit(2)

    all_tool_call_scores = score_runs_tool_calls(
        result, spending, gold_files, prompt_version
    )
    save_spending(evaluation_dir, spending)

    judge_model = get_judge_llm().model
    label = {
        'scored_evaluation': arguments.evaluation_id,
        'judge_model': judge_model,
        'judge_prompt_version': prompt_version,
    }
    experiment = build_experiment(
        result,
        spending,
        label,
        all_tool_call_scores,
        find_trace_urls(spending),
    )
    # a new experiment per judge prompt version, next to the evaluation's own
    experiment['experiment_name'] = (
        f'{arguments.evaluation_id}_judge_v{prompt_version}_'
        f'{datetime.now(timezone.utc):%H%M%S}'
    )
    try:
        print(f'\nLangSmith: {upload_experiment(experiment)}')
    except (httpx.HTTPError, *LANGSMITH_ERRORS) as error:
        print(f'⚠️  The scores were not uploaded to LangSmith: {error}')

    print_tool_call_scores(result, all_tool_call_scores)
    judge_cost_usd = sum(run.judge_cost_usd or 0.0 for run in spending.runs)
    print(f'Judge cost: ${judge_cost_usd:.4f}')
    print(f'Total cost: ${spending.total_cost_usd:.4f}')


if __name__ == '__main__':
    main()
