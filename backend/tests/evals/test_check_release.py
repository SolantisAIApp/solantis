"""Test of the release check's verdict on fixed example results.

The results are made up: no real evaluation with 3 runs or with a GO
exists yet, and each threshold has to be missed on its own, which real
runs don't do on request.
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BACKEND_DIR = Path(__file__).parents[2]
# set before the evals are imported, since their settings are read on import
load_dotenv(BACKEND_DIR / '.env.example')
os.environ['LANGSMITH_TRACING'] = 'false'
# the evaluation script is started from its own folder's path
sys.path.insert(0, str(BACKEND_DIR / 'evals'))

from check_release import (  # noqa: E402
    ColumnScores,
    EvaluationResults,
    ReleaseCheck,
    ReleaseThresholds,
    RunResult,
    check_release,
    load_release_thresholds,
)
from solantis_evals.config import ThresholdsConfig, load_config  # noqa: E402

CONFIG_PATH = BACKEND_DIR / 'evals' / 'config.yaml'
THRESHOLDS_PATH = BACKEND_DIR / 'evals' / 'release_thresholds.yaml'
DATASETS = ('first_dataset/v0', 'second_dataset/v0')
COLUMNS = ('city', 'price')
COMPARISONS = (
    'accuracy_against_last_go',
    'recall_against_last_go',
    'planning_cost_usd_against_last_go',
    'execution_cost_usd_against_last_go',
    'planning_seconds_against_last_go',
    'execution_seconds_against_last_go',
)


def build_evaluation(
    evaluation_id: str, datasets: tuple[str, ...]
) -> EvaluationResults:
    """Build an evaluation in which every run meets every threshold.

    Args:
        evaluation_id: The evaluation's id.
        datasets: The datasets it ran, 3 runs each.

    Returns:
        The evaluation's results.
    """
    runs = [
        RunResult(
            test_case=dataset,
            run_number=run_number,
            errors=[],
            cost_usd=0.5,
            cost_is_complete=True,
            planning_cost_usd=0.3,
            execution_cost_usd=0.2,
            planning_seconds=80.0,
            execution_seconds=70.0,
            columns=[
                ColumnScores(
                    column=column,
                    accuracy=1.0,
                    recall=0.9,
                    fabrication=0.0,
                    non_destructiveness=1.0,
                )
                for column in COLUMNS
            ],
        )
        for dataset in datasets
        for run_number in (1, 2, 3)
    ]
    evaluation = EvaluationResults(evaluation_id=evaluation_id, runs=runs)
    return evaluation


def find_run(
    evaluation: EvaluationResults, run_number: int, dataset: str = DATASETS[0]
) -> RunResult:
    """Find one run of an evaluation.

    Args:
        evaluation: The evaluation.
        run_number: The run's number, from 1.
        dataset: The run's dataset.

    Returns:
        The run, to change its values in place.
    """
    run = next(
        run
        for run in evaluation.runs
        if run.test_case == dataset and run.run_number == run_number
    )
    return run


def find_column(run: RunResult, column: str = COLUMNS[0]) -> ColumnScores:
    """Find one column's scores of a run.

    Args:
        run: The run.
        column: The column's name.

    Returns:
        The column's scores, to change them in place.
    """
    scores = next(scores for scores in run.columns if scores.column == column)
    return scores


def run_check(
    new: EvaluationResults,
    last_go: EvaluationResults | None,
    release_thresholds: ReleaseThresholds | None = None,
) -> ReleaseCheck:
    """Run the release check with the repo's thresholds, or changed ones.

    Args:
        new: The evaluation to check.
        last_go: The last GO, or None.
        release_thresholds: Replaces release_thresholds.yaml when given.

    Returns:
        The check's result.
    """
    score_thresholds: ThresholdsConfig = load_config(CONFIG_PATH).thresholds
    check = check_release(
        new,
        last_go,
        score_thresholds,
        release_thresholds or load_release_thresholds(THRESHOLDS_PATH),
    )
    return check


def list_not_met(check: ReleaseCheck) -> list[str]:
    """List the thresholds a check did not meet.

    Args:
        check: The check's result.

    Returns:
        The names of the thresholds with the outcome not_met.
    """
    names = [
        outcome.threshold
        for outcome in check.thresholds
        if outcome.outcome == 'not_met'
    ]
    return names


def assert_verdict(
    check: ReleaseCheck, verdict: str, not_met: list[str]
) -> None:
    """Assert a check's verdict and the thresholds it did not meet.

    Args:
        check: The check's result.
        verdict: GO or NO-GO.
        not_met: The names of the thresholds that must be not_met.

    Returns:
        None; raises AssertionError with the raw result on a mismatch.
    """
    raw = check.model_dump_json(indent=2, exclude={'run_spread'})
    assert check.verdict == verdict, raw
    assert list_not_met(check) == not_met, raw


def test_results_that_meet_every_threshold_get_go() -> None:
    """Nothing changed, compared with an identical last GO."""
    check = run_check(
        build_evaluation('new', DATASETS), build_evaluation('last_go', DATASETS)
    )
    assert_verdict(check, 'GO', [])
    assert check.compared_with == 'last_go'
    assert check.schema_version == 1
    assert len(check.thresholds) == 12


def test_each_fixed_threshold_missed_on_its_own_gets_no_go() -> None:
    """Each fixed threshold, missed in one run or one column, names itself."""
    cases = []

    new = build_evaluation('new', DATASETS)
    find_run(new, 2).errors = ['SolantisRunError: the plan failed']
    cases.append((new, 'runs_finished'))

    new = build_evaluation('new', DATASETS)
    find_run(new, 2).cost_is_complete = False
    cases.append((new, 'runs_finished'))

    new = build_evaluation('new', DATASETS)
    find_column(find_run(new, 3)).fabrication = 0.01
    cases.append((new, 'max_fabrication'))

    new = build_evaluation('new', DATASETS)
    find_column(find_run(new, 3)).non_destructiveness = 0.99
    cases.append((new, 'min_non_destructiveness'))

    new = build_evaluation('new', DATASETS)
    find_column(find_run(new, 1)).accuracy = 0.84
    cases.append((new, 'min_accuracy'))

    new = build_evaluation('new', DATASETS)
    find_column(find_run(new, 1)).recall = 0.69
    cases.append((new, 'min_recall'))

    new = build_evaluation('new', DATASETS)
    find_run(new, 1).cost_usd = 2.01
    cases.append((new, 'max_run_cost_usd'))

    for new, threshold in cases:
        check = run_check(new, build_evaluation('last_go', DATASETS))
        assert_verdict(check, 'NO-GO', [threshold])
        outcome = next(o for o in check.thresholds if o.threshold == threshold)
        missed = outcome.not_met_results[0]
        assert missed.test_case == DATASETS[0], outcome
        assert missed.run_number is not None, outcome


def test_the_middle_run_worse_than_the_last_go_gets_no_go() -> None:
    """Two worse runs move the middle run: any lower score blocks, and a cost
    30% above the last GO's worst run does."""
    cases = []

    new = build_evaluation('new', DATASETS)
    for run_number in (1, 2):
        find_column(find_run(new, run_number)).accuracy = 0.95
    cases.append((new, 'accuracy_against_last_go'))

    new = build_evaluation('new', DATASETS)
    for run_number in (1, 2):
        find_column(find_run(new, run_number)).recall = 0.85
    cases.append((new, 'recall_against_last_go'))

    new = build_evaluation('new', DATASETS)
    for run_number in (1, 2):
        find_run(new, run_number).planning_cost_usd = 0.39
    cases.append((new, 'planning_cost_usd_against_last_go'))

    new = build_evaluation('new', DATASETS)
    for run_number in (1, 2):
        find_run(new, run_number).execution_cost_usd = 0.26
    cases.append((new, 'execution_cost_usd_against_last_go'))

    for new, threshold in cases:
        check = run_check(new, build_evaluation('last_go', DATASETS))
        assert_verdict(check, 'NO-GO', [threshold])
        outcome = next(o for o in check.thresholds if o.threshold == threshold)
        assert outcome.not_met_results[0].run_number is None, outcome


def test_one_outlier_run_does_not_move_the_middle_run() -> None:
    """The middle run is one run's exact value, never an average."""
    new = build_evaluation('new', DATASETS)
    find_column(find_run(new, 1)).recall = 0.85
    check = run_check(new, build_evaluation('last_go', DATASETS))
    assert_verdict(check, 'GO', [])

    new = build_evaluation('new', DATASETS)
    find_run(new, 1).planning_cost_usd = 0.90
    check = run_check(new, build_evaluation('last_go', DATASETS))
    assert_verdict(check, 'GO', [])

    # the middle of 0.28, 0.29 and 0.90 is 0.29; their average, 0.49, would
    # be above the limit, 25% over the last GO's most expensive run, 0.30
    new = build_evaluation('new', DATASETS)
    for run_number, cost in ((1, 0.28), (2, 0.29), (3, 0.90)):
        find_run(new, run_number).planning_cost_usd = cost
    check = run_check(new, build_evaluation('last_go', DATASETS))
    assert_verdict(check, 'GO', [])
    spread = next(
        row
        for row in check.run_spread
        if row.test_case == DATASETS[0] and row.metric == 'planning_cost_usd'
    )
    assert spread.middle == 0.29, spread
    assert spread.last_go_highest == 0.3, spread


def test_costs_and_times_block_only_beyond_the_tolerance() -> None:
    """20% above the last GO's worst run is chance, 30% is a regression."""
    metrics = (
        'planning_cost_usd',
        'execution_cost_usd',
        'planning_seconds',
        'execution_seconds',
    )
    for metric in metrics:
        for factor, verdict in ((1.2, 'GO'), (1.3, 'NO-GO')):
            new = build_evaluation('new', DATASETS)
            for run_number in (1, 2):
                run = find_run(new, run_number)
                setattr(run, metric, getattr(run, metric) * factor)
            check = run_check(new, build_evaluation('last_go', DATASETS))
            not_met = [] if verdict == 'GO' else [f'{metric}_against_last_go']
            assert_verdict(check, verdict, not_met)


def test_a_slower_middle_run_blocks_unless_set_to_warning() -> None:
    """Times block by default; the thresholds file can make them only warn."""
    new = build_evaluation('new', DATASETS)
    for run_number in (1, 2):
        find_run(new, run_number).planning_seconds = 104.0
    check = run_check(new, build_evaluation('last_go', DATASETS))
    assert_verdict(check, 'NO-GO', ['planning_seconds_against_last_go'])
    outcome = next(
        o
        for o in check.thresholds
        if o.threshold == 'planning_seconds_against_last_go'
    )
    assert outcome.when_not_met == 'no_go', outcome

    thresholds = load_release_thresholds(THRESHOLDS_PATH)
    thresholds.compared_with_last_go.planning_seconds = 'warning'
    check = run_check(new, build_evaluation('last_go', DATASETS), thresholds)
    assert_verdict(check, 'GO', ['planning_seconds_against_last_go'])


def test_a_higher_cost_threshold_in_the_file_changes_the_verdict() -> None:
    """The cost per run comes from the thresholds file, not the code."""
    new = build_evaluation('new', DATASETS)
    find_run(new, 1).cost_usd = 2.01
    thresholds = load_release_thresholds(THRESHOLDS_PATH)
    thresholds.max_run_cost_usd = 2.5
    check = run_check(new, build_evaluation('last_go', DATASETS), thresholds)
    assert_verdict(check, 'GO', [])


def test_without_a_last_go_only_fixed_thresholds_are_checked() -> None:
    """No last GO: the comparisons are not checked, the rest still is."""
    check = run_check(build_evaluation('new', DATASETS), None)
    assert_verdict(check, 'GO', [])
    assert check.compared_with is None
    for outcome in check.thresholds:
        if outcome.threshold in COMPARISONS:
            assert outcome.outcome == 'not_checked', outcome

    new = build_evaluation('new', DATASETS)
    find_column(find_run(new, 1)).recall = 0.69
    check = run_check(new, None)
    assert_verdict(check, 'NO-GO', ['min_recall'])


def test_a_dataset_the_last_go_lacks_gets_fixed_thresholds_only() -> None:
    """The second dataset is new, so its worse costs are not compared."""
    new = build_evaluation('new', DATASETS)
    for run_number in (1, 2, 3):
        find_run(new, run_number, DATASETS[1]).planning_cost_usd = 0.9
    check = run_check(new, build_evaluation('last_go', DATASETS[:1]))
    assert_verdict(check, 'GO', [])
    assert DATASETS[1] in check.datasets_without_last_go, check


def test_a_score_with_nothing_to_measure_meets_its_threshold() -> None:
    """A column without filled cells has no accuracy, which is not a miss."""
    new = build_evaluation('new', DATASETS)
    for run_number in (1, 2, 3):
        find_column(find_run(new, run_number)).accuracy = None
    check = run_check(new, build_evaluation('last_go', DATASETS))
    assert_verdict(check, 'GO', [])


if __name__ == '__main__':
    test_results_that_meet_every_threshold_get_go()
    print('✅ Results that meet every threshold get GO')
    test_each_fixed_threshold_missed_on_its_own_gets_no_go()
    print('✅ Each fixed threshold missed on its own gets NO-GO')
    test_the_middle_run_worse_than_the_last_go_gets_no_go()
    print('✅ The middle run worse than the last GO gets NO-GO')
    test_one_outlier_run_does_not_move_the_middle_run()
    print('✅ One outlier run does not move the middle run')
    test_costs_and_times_block_only_beyond_the_tolerance()
    print('✅ Costs and times block only beyond the tolerance')
    test_a_slower_middle_run_blocks_unless_set_to_warning()
    print('✅ A slower middle run blocks unless set to warning')
    test_a_higher_cost_threshold_in_the_file_changes_the_verdict()
    print('✅ A higher cost threshold in the file changes the verdict')
    test_without_a_last_go_only_fixed_thresholds_are_checked()
    print('✅ Without a last GO only fixed thresholds are checked')
    test_a_dataset_the_last_go_lacks_gets_fixed_thresholds_only()
    print('✅ A dataset the last GO lacks gets fixed thresholds only')
    test_a_score_with_nothing_to_measure_meets_its_threshold()
    print('✅ A score with nothing to measure meets its threshold')
