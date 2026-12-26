"""An evaluation's saved results, and the release check that compares them
with the thresholds and with the last evaluation that got a GO."""

import posixpath
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

import fsspec  # type: ignore[import-untyped]
import polars as pl
import yaml
from pydantic import BaseModel, ConfigDict, Field
from solantis_evals.cli import print_table, shorten_test_case
from solantis_evals.config import ThresholdsConfig

# goes up when a number two evaluations compare changes its meaning: a
# score's formula, what a run's cost includes, or where planning ends
SCHEMA_VERSION = 1
SPENDING_FILENAME = 'spending.json'
RELEASE_CHECK_FILENAME = 'release_check.json'
RUN_RESULTS_FILENAME = 'run.parquet'
COLUMN_RESULTS_FILENAME = 'columns.parquet'
# the comparisons with the last GO, the score's name in columns.parquet or
# the metric's name in run.parquet without its adapter_metadata_ prefix
SCORE_COMPARISONS = ('accuracy', 'recall')
RUN_COMPARISONS = (
    'planning_cost_usd',
    'execution_cost_usd',
    'planning_seconds',
    'execution_seconds',
)
# how each metric is shown in the terminal
METRIC_UNITS = {
    'accuracy': 'share',
    'recall': 'share',
    'fabrication': 'share',
    'non_destructiveness': 'share',
    'cost_usd': 'usd',
    'planning_cost_usd': 'usd',
    'execution_cost_usd': 'usd',
    'planning_seconds': 'seconds',
    'execution_seconds': 'seconds',
}

# the plain label of each score threshold: when it allows no deviation
# (e.g. fabrication = 0), and otherwise
SCORE_LABELS = {
    'fabrication': ('No invented values', 'Few invented values'),
    'non_destructiveness': (
        'No original value changed',
        'Original values mostly unchanged',
    ),
    'accuracy': ('Correct fills', 'Correct fills'),
    'recall': ('Fillable cells filled', 'Fillable cells filled'),
}
# {tolerance} is a percentage, e.g. '25%'
COMPARISON_LABELS = {
    'accuracy': 'Correct fills no worse than the last release',
    'recall': 'Fillable cells filled no worse than the last release',
    'planning_cost_usd': (
        'Planning at most {tolerance} more expensive than the last release'
    ),
    'execution_cost_usd': (
        'Filling at most {tolerance} more expensive than the last release'
    ),
    'planning_seconds': (
        'Planning at most {tolerance} slower than the last release'
    ),
    'execution_seconds': (
        'Filling at most {tolerance} slower than the last release'
    ),
}

Severity = Literal['no_go', 'warning']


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
    # what the tool call judge cost for this run; None when it wasn't asked
    # or its model has no known price
    judge_cost_usd: float | None = None


class Spending(BaseModel):
    """What an evaluation cost, failed runs included."""

    evaluation_id: str
    # the known costs of all runs and of their judge calls, with the
    # decimals LangSmith can store
    total_cost_usd: float
    runs: list[RunSpending]


class LastGoComparisons(BaseModel):
    """Per metric, what a middle run beyond the limit from the last GO's
    worst run means for the release."""

    model_config = ConfigDict(extra='forbid')

    accuracy: Severity
    recall: Severity
    planning_cost_usd: Severity
    execution_cost_usd: Severity
    planning_seconds: Severity
    execution_seconds: Severity


class ReleaseThresholds(BaseModel):
    """The release check's thresholds that solantis-evals doesn't know."""

    model_config = ConfigDict(extra='forbid')

    max_run_cost_usd: float = Field(gt=0)
    # how far a cost or time may be above the last GO's worst run, 0.25 = 25%
    cost_and_time_tolerance: float = Field(ge=0)
    compared_with_last_go: LastGoComparisons


class ColumnScores(BaseModel):
    """One column's scores in one run; None when there was nothing to
    measure, e.g. accuracy in a column where no cell was filled."""

    column: str
    accuracy: float | None
    recall: float | None
    fabrication: float | None
    non_destructiveness: float | None


class RunResult(BaseModel):
    """What the release check needs of one run."""

    # the dataset's name and version, e.g. 'crm_accounts/v0'
    test_case: str
    run_number: int
    errors: list[str]
    # without the judges; None when the worker saved no cost
    cost_usd: float | None
    cost_is_complete: bool
    planning_cost_usd: float | None
    execution_cost_usd: float | None
    planning_seconds: float | None
    execution_seconds: float | None
    # empty for a run that failed before it was scored
    columns: list[ColumnScores]


class EvaluationResults(BaseModel):
    """The runs of one evaluation."""

    evaluation_id: str
    runs: list[RunResult]


class NotMetResult(BaseModel):
    """One result that missed a threshold."""

    test_case: str
    # None for the middle run of a comparison with the last GO
    run_number: int | None
    # None for a threshold on the whole run
    column: str | None
    value: float | None
    # the threshold; in a comparison the last GO's worst run, for costs and
    # times with the tolerance added
    threshold_value: float | None
    # in a comparison: the new runs' and the last GO's values, lowest first,
    # and how many new runs failed and have no value
    values: list[float] = []
    failed_runs: int = 0
    last_go_values: list[float] = []
    # for a run that failed: the first line of its first error
    reason: str | None = None


class ThresholdOutcome(BaseModel):
    """One threshold's outcome."""

    # the name in config.yaml or release_thresholds.yaml, e.g. min_recall,
    # or {metric}_against_last_go
    threshold: str
    description: str
    outcome: Literal['met', 'not_met', 'not_checked']
    when_not_met: Severity
    not_met_results: list[NotMetResult] = []


class RunSpread(BaseModel):
    """How far the runs of one dataset are apart for one metric."""

    test_case: str
    # a metric of run.parquet, or lowest_column_accuracy and
    # lowest_column_recall: each run's lowest score among its columns
    metric: str
    runs: int
    lowest: float
    middle: float
    highest: float
    last_go_lowest: float | None = None
    last_go_middle: float | None = None
    last_go_highest: float | None = None


class ReleaseCheck(BaseModel):
    """The release check's result, as saved in release_check.json."""

    schema_version: int
    evaluation_id: str
    checked_at: datetime
    verdict: Literal['GO', 'NO-GO']
    # the last GO's evaluation id; None when only the fixed thresholds
    # were checked
    compared_with: str | None
    # the datasets the last GO doesn't hold, checked against the fixed
    # thresholds only
    datasets_without_last_go: list[str]
    # the datasets none of whose runs finished, so nothing to compare
    datasets_without_finished_runs: list[str]
    thresholds: list[ThresholdOutcome]
    run_spread: list[RunSpread]


class SavedVerdict(BaseModel):
    """The part of a saved release_check.json that finds the last GO."""

    schema_version: int
    verdict: str


def save_spending(evaluation_dir: str, spending: Spending) -> None:
    """Save what an evaluation cost in its results folder.

    Args:
        evaluation_dir: The evaluation's results folder.
        spending: What the evaluation cost.

    Returns:
        None.
    """
    with fsspec.open(f'{evaluation_dir}/{SPENDING_FILENAME}', 'w') as file:
        file.write(spending.model_dump_json(indent=2))


def read_spending(evaluation_dir: str) -> Spending:
    """Read what an evaluation cost from its results folder.

    Args:
        evaluation_dir: The evaluation's results folder.

    Returns:
        The evaluation's spending record.
    """
    with fsspec.open(f'{evaluation_dir}/{SPENDING_FILENAME}', 'r') as file:
        spending = Spending.model_validate_json(file.read())
    return spending


def read_saved_runs(evaluation_dir: str) -> pl.DataFrame:
    """Read the run.parquet of every run an evaluation saved.

    The folders are searched, not built from the dataset's name, since
    evaluations saved their runs under different folder names.

    Args:
        evaluation_dir: The evaluation's results folder.

    Returns:
        One row per run, with run_dir, the folder its results are in.
    """
    file_system, folder = fsspec.core.url_to_fs(evaluation_dir)
    # Polars refuses a local path with '..' in it, e.g. from --resume
    folder = posixpath.normpath(folder)
    run_paths = sorted(
        file_system.glob(f'{folder}/runs/**/{RUN_RESULTS_FILENAME}')
    )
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
    return runs_df


def read_column_scores(run_dir: str) -> list[ColumnScores]:
    """Read one run's scores per column.

    Args:
        run_dir: The run's results folder.

    Returns:
        The scores of each column; empty for a run that wasn't scored.
    """
    path = f'{run_dir}/{COLUMN_RESULTS_FILENAME}'
    file_system, file_path = fsspec.core.url_to_fs(path)
    if not file_system.exists(file_path):
        return []
    columns_df = pl.read_parquet(path).select(
        'column', 'accuracy', 'recall', 'fabrication', 'non_destructiveness'
    )
    scores = [ColumnScores(**row) for row in columns_df.to_dicts()]
    return scores


def read_evaluation_results(evaluation_dir: str) -> EvaluationResults:
    """Read what the release check needs of an evaluation's saved runs.

    Args:
        evaluation_dir: The evaluation's results folder.

    Returns:
        Every run of the evaluation, in the order of its spending record.
    """
    spending = read_spending(evaluation_dir)
    runs_df = read_saved_runs(evaluation_dir)
    run_rows = {
        (row['test_case'], row['run_number']): row for row in runs_df.to_dicts()
    }
    missing_runs = [
        f'{run.test_case} run {run.run_number}'
        for run in spending.runs
        if (run.test_case, run.run_number) not in run_rows
    ]
    if missing_runs:
        raise FileNotFoundError(
            f'No {RUN_RESULTS_FILENAME} in {evaluation_dir} for: '
            f'{", ".join(missing_runs)}'
        )
    runs = []
    for run_spending in spending.runs:
        row = run_rows[(run_spending.test_case, run_spending.run_number)]
        runs.append(
            RunResult(
                test_case=shorten_test_case(run_spending.test_case),
                run_number=run_spending.run_number,
                errors=row['errors'] or [],
                cost_usd=run_spending.cost_usd,
                cost_is_complete=run_spending.cost_is_complete,
                **{
                    metric: row.get(f'adapter_metadata_{metric}')
                    for metric in RUN_COMPARISONS
                },
                columns=read_column_scores(row['run_dir']),
            )
        )
    results = EvaluationResults(evaluation_id=spending.evaluation_id, runs=runs)
    return results


def load_release_thresholds(path: Path) -> ReleaseThresholds:
    """Read the release check's own thresholds.

    Args:
        path: The thresholds file.

    Returns:
        The thresholds; an unknown or missing key raises an error.
    """
    thresholds = ReleaseThresholds.model_validate(
        yaml.safe_load(path.read_text())
    )
    return thresholds


def pick_middle(values: list[float], higher_is_better: bool) -> float:
    """Pick the middle of some runs' values of one metric.

    It is one run's exact value, never an average. With an even number of
    values, the worse of the two middle ones counts.

    Args:
        values: The runs' values, at least one.
        higher_is_better: True for scores, False for costs and times.

    Returns:
        The middle value.
    """
    best_first = sorted(values, reverse=higher_is_better)
    middle = best_first[len(best_first) // 2]
    return middle


def list_run_values(runs: list[RunResult], metric: str) -> list[float]:
    """List the runs' values of one metric of run.parquet.

    Args:
        runs: The runs of one dataset.
        metric: E.g. 'planning_cost_usd'.

    Returns:
        The values of the runs that have one.
    """
    values = [
        value for run in runs if (value := getattr(run, metric)) is not None
    ]
    return values


def list_column_values(
    runs: list[RunResult], column: str, score: str
) -> list[float]:
    """List the runs' values of one score in one column.

    Args:
        runs: The runs of one dataset.
        column: The column's name.
        score: E.g. 'recall'.

    Returns:
        The values of the runs that have one.
    """
    values = [
        value
        for run in runs
        for scores in run.columns
        if scores.column == column
        and (value := getattr(scores, score)) is not None
    ]
    return values


def group_runs(evaluation: EvaluationResults) -> dict[str, list[RunResult]]:
    """Group an evaluation's runs by dataset.

    Args:
        evaluation: The evaluation.

    Returns:
        Per dataset, e.g. 'crm_accounts/v0', its runs.
    """
    groups: dict[str, list[RunResult]] = {}
    for run in evaluation.runs:
        groups.setdefault(run.test_case, []).append(run)
    return groups


def check_fixed_score(
    evaluation: EvaluationResults,
    score: str,
    threshold_value: float | None,
    is_minimum: bool,
) -> ThresholdOutcome:
    """Check one score of every column of every run against its threshold.

    A score that doesn't exist meets its threshold, as in solantis-evals.

    Args:
        evaluation: The evaluation.
        score: E.g. 'recall'.
        threshold_value: The threshold; None is not checked.
        is_minimum: True when the score must not be below the threshold.

    Returns:
        The threshold's outcome.
    """
    name = f'{"min" if is_minimum else "max"}_{score}'
    is_exact = threshold_value == (1.0 if is_minimum else 0.0)
    exact_label, general_label = SCORE_LABELS[score]
    if is_exact:
        rule = f'{exact_label} ({score} ='
    else:
        rule = f'{general_label} ({score} {"≥" if is_minimum else "≤"}'
    description = (
        f'{rule} {format_value(threshold_value, "share")} '
        'in every column of every run)'
    )
    if threshold_value is None:
        return ThresholdOutcome(
            threshold=name,
            description=description,
            outcome='not_checked',
            when_not_met='no_go',
        )
    missed = [
        NotMetResult(
            test_case=run.test_case,
            run_number=run.run_number,
            column=scores.column,
            value=value,
            threshold_value=threshold_value,
        )
        for run in evaluation.runs
        for scores in run.columns
        if (value := getattr(scores, score)) is not None
        and (value < threshold_value if is_minimum else value > threshold_value)
    ]
    outcome = ThresholdOutcome(
        threshold=name,
        description=description,
        outcome='not_met' if missed else 'met',
        when_not_met='no_go',
        not_met_results=missed,
    )
    return outcome


def compare_with_last_go(
    new_groups: dict[str, list[RunResult]],
    last_go_groups: dict[str, list[RunResult]] | None,
    metric: str,
    severity: Severity,
    tolerance: float,
) -> ThresholdOutcome:
    """Compare each dataset's middle run with the last GO's worst run.

    Scores are compared per column and may not be lower. Costs and times are
    compared per dataset and may be higher by the tolerance. A comparison is
    skipped where either side has no value.

    Args:
        new_groups: Per dataset the new runs.
        last_go_groups: Per dataset the last GO's runs; None without one.
        metric: A score of columns.parquet or a metric of run.parquet.
        severity: What a worse middle run means for the release.
        tolerance: How far a cost or time may be above the last GO's worst
            run, e.g. 0.25 for 25%.

    Returns:
        The comparison's outcome.
    """
    name = f'{metric}_against_last_go'
    label = COMPARISON_LABELS[metric].format(tolerance=f'{tolerance:.0%}')
    description = f'{label} ({metric})'
    if last_go_groups is None:
        return ThresholdOutcome(
            threshold=name,
            description=description,
            outcome='not_checked',
            when_not_met=severity,
        )
    higher_is_better = metric in SCORE_COMPARISONS
    missed = []
    for test_case, runs in new_groups.items():
        last_go_runs = last_go_groups.get(test_case)
        if last_go_runs is None:
            continue
        if higher_is_better:
            columns = sorted({s.column for run in runs for s in run.columns})
            pairs = [
                (
                    column,
                    list_column_values(runs, column, metric),
                    list_column_values(last_go_runs, column, metric),
                )
                for column in columns
            ]
        else:
            pairs = [
                (
                    None,
                    list_run_values(runs, metric),
                    list_run_values(last_go_runs, metric),
                )
            ]
        for column, new_values, last_go_values in pairs:
            if not new_values or not last_go_values:
                continue
            middle = pick_middle(new_values, higher_is_better)
            limit = (
                min(last_go_values)
                if higher_is_better
                else max(last_go_values) * (1 + tolerance)
            )
            is_worse = middle < limit if higher_is_better else middle > limit
            if is_worse:
                missed.append(
                    NotMetResult(
                        test_case=test_case,
                        run_number=None,
                        column=column,
                        value=middle,
                        threshold_value=limit,
                        values=sorted(new_values),
                        failed_runs=sum(1 for run in runs if run.errors),
                        last_go_values=sorted(last_go_values),
                    )
                )
    outcome = ThresholdOutcome(
        threshold=name,
        description=description,
        outcome='not_met' if missed else 'met',
        when_not_met=severity,
        not_met_results=missed,
    )
    return outcome


def list_spread_values(runs: list[RunResult], metric: str) -> list[float]:
    """List the runs' values of one metric of the spread table.

    Args:
        runs: The runs of one dataset.
        metric: A metric of run.parquet, or lowest_column_accuracy or
            lowest_column_recall.

    Returns:
        The values of the runs that have one.
    """
    if metric in RUN_COMPARISONS:
        return list_run_values(runs, metric)
    score = metric.removeprefix('lowest_column_')
    values = []
    for run in runs:
        scores = [
            value
            for column in run.columns
            if (value := getattr(column, score)) is not None
        ]
        if scores:
            values.append(min(scores))
    return values


def build_run_spread(
    evaluation: EvaluationResults, last_go: EvaluationResults | None
) -> list[RunSpread]:
    """Build how far the runs of each dataset are apart, per metric.

    Args:
        evaluation: The evaluation.
        last_go: The last GO, to show its values next to them; or None.

    Returns:
        One row per dataset and metric that has values.
    """
    last_go_groups = group_runs(last_go) if last_go is not None else {}
    metrics = [
        *RUN_COMPARISONS,
        *(f'lowest_column_{score}' for score in SCORE_COMPARISONS),
    ]
    rows = []
    for test_case, runs in group_runs(evaluation).items():
        for metric in metrics:
            values = list_spread_values(runs, metric)
            if not values:
                continue
            higher_is_better = metric.startswith('lowest_column_')
            row = RunSpread(
                test_case=test_case,
                metric=metric,
                runs=len(runs),
                lowest=min(values),
                middle=pick_middle(values, higher_is_better),
                highest=max(values),
            )
            last_go_values = list_spread_values(
                last_go_groups.get(test_case, []), metric
            )
            if last_go_values:
                row.last_go_lowest = min(last_go_values)
                row.last_go_middle = pick_middle(
                    last_go_values, higher_is_better
                )
                row.last_go_highest = max(last_go_values)
            rows.append(row)
    return rows


def check_release(
    evaluation: EvaluationResults,
    last_go: EvaluationResults | None,
    score_thresholds: ThresholdsConfig,
    release_thresholds: ReleaseThresholds,
) -> ReleaseCheck:
    """Compare an evaluation's results with the thresholds and decide GO or
    NO-GO. Reads and writes nothing.

    Args:
        evaluation: The evaluation to check.
        last_go: The last evaluation that got a GO with the same schema
            version, or None.
        score_thresholds: The four score thresholds of config.yaml.
        release_thresholds: The release check's own thresholds.

    Returns:
        The verdict, each threshold's outcome and the spread of the runs.
    """
    failed_runs = [
        NotMetResult(
            test_case=run.test_case,
            run_number=run.run_number,
            column=None,
            value=run.cost_usd,
            threshold_value=None,
            reason=run.errors[0].splitlines()[0] if run.errors else None,
        )
        for run in evaluation.runs
        if run.errors or not run.cost_is_complete
    ]
    new_groups = group_runs(evaluation)
    last_go_groups = group_runs(last_go) if last_go is not None else None
    comparisons = release_thresholds.compared_with_last_go
    max_cost = release_thresholds.max_run_cost_usd
    tolerance = release_thresholds.cost_and_time_tolerance
    expensive_runs = [
        NotMetResult(
            test_case=run.test_case,
            run_number=run.run_number,
            column=None,
            value=run.cost_usd,
            threshold_value=max_cost,
        )
        for run in evaluation.runs
        if run.cost_usd is not None and run.cost_usd > max_cost
    ]
    thresholds = [
        ThresholdOutcome(
            threshold='runs_finished',
            description='All runs finished, with their full cost known',
            outcome='not_met' if failed_runs else 'met',
            when_not_met='no_go',
            not_met_results=failed_runs,
        ),
        check_fixed_score(
            evaluation, 'fabrication', score_thresholds.max_fabrication, False
        ),
        check_fixed_score(
            evaluation,
            'non_destructiveness',
            score_thresholds.min_non_destructiveness,
            True,
        ),
        check_fixed_score(
            evaluation, 'accuracy', score_thresholds.min_accuracy, True
        ),
        check_fixed_score(
            evaluation, 'recall', score_thresholds.min_recall, True
        ),
        *(
            compare_with_last_go(
                new_groups,
                last_go_groups,
                score,
                getattr(comparisons, score),
                tolerance,
            )
            for score in SCORE_COMPARISONS
        ),
        ThresholdOutcome(
            threshold='max_run_cost_usd',
            description=(
                f'Cost per run (cost_usd ≤ {format_value(max_cost, "usd")}, '
                'without the judges)'
            ),
            outcome='not_met' if expensive_runs else 'met',
            when_not_met='no_go',
            not_met_results=expensive_runs,
        ),
        *(
            compare_with_last_go(
                new_groups,
                last_go_groups,
                metric,
                getattr(comparisons, metric),
                tolerance,
            )
            for metric in RUN_COMPARISONS
        ),
    ]
    blocked = any(
        outcome.outcome == 'not_met' and outcome.when_not_met == 'no_go'
        for outcome in thresholds
    )
    check = ReleaseCheck(
        schema_version=SCHEMA_VERSION,
        evaluation_id=evaluation.evaluation_id,
        checked_at=datetime.now(timezone.utc),
        verdict='NO-GO' if blocked else 'GO',
        compared_with=last_go.evaluation_id if last_go is not None else None,
        datasets_without_last_go=(
            []
            if last_go_groups is None
            else [name for name in new_groups if name not in last_go_groups]
        ),
        datasets_without_finished_runs=[
            name
            for name, runs in new_groups.items()
            if all(run.errors for run in runs)
        ],
        thresholds=thresholds,
        run_spread=build_run_spread(evaluation, last_go),
    )
    return check


def find_last_go(results_dir: str, evaluation_id: str) -> str | None:
    """Find the newest other evaluation whose release check says GO, with
    the current schema version.

    Args:
        results_dir: The folder that holds all evaluations.
        evaluation_id: The evaluation being checked, which is skipped.

    Returns:
        The last GO's results folder, or None when there is none.
    """
    file_system, folder = fsspec.core.url_to_fs(results_dir)
    paths = file_system.glob(f'{folder.rstrip("/")}/*/{RELEASE_CHECK_FILENAME}')
    # evaluation folders start with their date and time, so the newest
    # sorts last
    for path in sorted(paths, reverse=True):
        evaluation_path = path.rsplit('/', 1)[0]
        if evaluation_path.rsplit('/', 1)[-1] == evaluation_id:
            continue
        with file_system.open(path, 'r') as file:
            saved = SavedVerdict.model_validate_json(file.read())
        if saved.verdict == 'GO' and saved.schema_version == SCHEMA_VERSION:
            return str(file_system.unstrip_protocol(evaluation_path))
    return None


def save_release_check(evaluation_dir: str, check: ReleaseCheck) -> None:
    """Save the release check in the evaluation's results folder.

    Args:
        evaluation_dir: The evaluation's results folder.
        check: The release check's result.

    Returns:
        None.
    """
    path = f'{evaluation_dir}/{RELEASE_CHECK_FILENAME}'
    with fsspec.open(path, 'w') as file:
        file.write(check.model_dump_json(indent=2))


def format_value(value: float | None, unit: str | None) -> str:
    """Format a value for the terminal.

    Args:
        value: The value, or None.
        unit: 'share', 'usd', 'seconds', or None.

    Returns:
        E.g. '0.681', '$2.00', '96 s', or '?' for None.
    """
    if value is None:
        return '?'
    if unit == 'share':
        # 2 decimals, a 3rd only when it isn't 0: 0.90, 0.681
        text = f'{value:.3f}'
        return text[:-1] if text.endswith('0') else text
    if unit == 'usd':
        return f'${value:.2f}'
    if unit == 'seconds':
        return f'{value:.0f} s'
    return f'{value:g}'


def describe_not_met(outcome: ThresholdOutcome, result: NotMetResult) -> str:
    """Describe one result that missed a threshold, for the terminal.

    Args:
        outcome: The threshold's outcome.
        result: The result.

    Returns:
        E.g. 'positions_us_equities/v0 run 1, unit_price: 0.0', or for a
        comparison 'crm_accounts/v0: 98 s, 104 s, 110 s, last release 68 s,
        77 s, 77 s, limit 97 s'.
    """
    metric = outcome.threshold.removesuffix('_against_last_go')
    metric = (
        metric.removeprefix('max_run_')
        .removeprefix('min_')
        .removeprefix('max_')
    )
    unit = METRIC_UNITS.get(metric)
    where = result.test_case
    if result.run_number is not None:
        where += f' run {result.run_number}'
    if result.column is not None:
        where += f', {result.column}'
    if outcome.threshold == 'runs_finished':
        if result.reason is not None:
            line = f'{where}: failed: {result.reason}'
        elif result.value is None:
            line = f'{where}: finished, but no cost was recorded'
        else:
            line = (
                f'{where}: finished, but its full cost is not known '
                f'({format_value(result.value, "usd")} recorded)'
            )
        return line
    if result.run_number is None:
        new_values = [format_value(value, unit) for value in result.values]
        new_values += ['failed'] * result.failed_runs
        last_go_values = [
            format_value(value, unit) for value in result.last_go_values
        ]
        line = (
            f'{where}: {", ".join(new_values)}, '
            f'last release {", ".join(last_go_values)}, '
            f'limit {format_value(result.threshold_value, unit)}'
        )
        return line
    line = f'{where}: {format_value(result.value, unit)}'
    return line


def print_release_check(check: ReleaseCheck) -> None:
    """Print the release check: one line per threshold, the results that
    missed it, the spread of the runs and the verdict.

    Args:
        check: The release check's result.

    Returns:
        None.
    """
    if check.compared_with is None:
        print(
            '\nRelease check: no earlier release to compare with, so only '
            'the fixed thresholds are checked'
        )
    else:
        print(
            '\nRelease check: compared with the last release, '
            f'{check.compared_with}\n'
            '(its LangSmith experiment and its results folder have this name)'
        )
    print()
    for outcome in check.thresholds:
        if outcome.outcome == 'not_checked':
            # without a last GO, the comparisons share one line below
            if not outcome.threshold.endswith('_against_last_go'):
                print(f'➖ {outcome.description}: not checked')
            continue
        if outcome.outcome == 'met':
            print(f'✅ {outcome.description}')
            continue
        mark = '❌' if outcome.when_not_met == 'no_go' else '⚠️ '
        print(f'{mark} {outcome.description}')
        for result in outcome.not_met_results:
            print(f'     {describe_not_met(outcome, result)}')
    if check.compared_with is None:
        print(
            '➖ Not compared with an earlier release: accuracy, recall, '
            'planning and filling cost and time'
        )
    for test_case in check.datasets_without_last_go:
        print(f"➖ {test_case} not compared: the last release didn't run it")
    for test_case in check.datasets_without_finished_runs:
        if (
            check.compared_with is not None
            and test_case not in check.datasets_without_last_go
        ):
            print(
                f'➖ {test_case} not compared with the last release: '
                'no run finished'
            )
    print_run_spread(check.run_spread)
    mark = '🟢' if check.verdict == 'GO' else '🔴'
    print(f'\n{mark} {check.verdict}')


def print_run_spread(spread: list[RunSpread]) -> None:
    """Print how far the runs of each dataset are apart, for every dataset
    that ran 3 times or more.

    Args:
        spread: The spread rows.

    Returns:
        None.
    """
    rows = [
        {
            'Dataset': row.test_case,
            'Metric': row.metric,
            'Lowest': format_value(row.lowest, None),
            'Middle': format_value(row.middle, None),
            'Highest': format_value(row.highest, None),
            'Last release lowest': format_value(row.last_go_lowest, None),
            'Last release middle': format_value(row.last_go_middle, None),
            'Last release highest': format_value(row.last_go_highest, None),
        }
        for row in spread
        if row.runs >= 3
    ]
    if rows:
        spread_df = pl.DataFrame(rows)
        if all(row.last_go_lowest is None for row in spread):
            spread_df = spread_df.drop(
                'Last release lowest',
                'Last release middle',
                'Last release highest',
            )
        print('\nThe runs of each dataset: lowest, middle, highest')
        print_table(spread_df)


def run_release_check(
    evaluation_dir: str,
    results_dir: str,
    score_thresholds: ThresholdsConfig,
    release_thresholds: ReleaseThresholds,
) -> ReleaseCheck:
    """Check an evaluation for a release, print the result and save it in
    the evaluation's folder.

    Args:
        evaluation_dir: The evaluation's results folder.
        results_dir: The folder that holds all evaluations.
        score_thresholds: The four score thresholds of config.yaml.
        release_thresholds: The release check's own thresholds.

    Returns:
        The release check's result.
    """
    evaluation = read_evaluation_results(evaluation_dir)
    last_go_dir = find_last_go(results_dir, evaluation.evaluation_id)
    last_go = (
        read_evaluation_results(last_go_dir)
        if last_go_dir is not None
        else None
    )
    check = check_release(
        evaluation, last_go, score_thresholds, release_thresholds
    )
    save_release_check(evaluation_dir, check)
    print_release_check(check)
    return check
