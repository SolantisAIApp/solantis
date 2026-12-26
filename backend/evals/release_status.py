"""The release check's verdict in LangSmith and on GitHub."""

import json
import shlex
import subprocess
import time

from check_evals_needed import read_evaluation, run_command

# the commit status that shows the verdict to people; no check reads it
STATUS_CONTEXT = 'release-check'
WORKFLOW_FILE = 'ci-release-evals.yml'
# how long LangSmith may take to count the runs of a new evaluation
MAX_COUNT_SECONDS = 120
COUNT_CHECK_SECONDS = 5


def build_github_command(path: str, *options: str) -> list[str]:
    """Build the gh command that calls GitHub's API for this repo.

    Args:
        path: The path after the repo's own, e.g. 'commits/{sha}/pulls'.
        options: Further options of the gh command, e.g. '--method', 'POST'.

    Returns:
        The command's parts. gh itself fills in the owner and the repo.
    """
    command = ['gh', 'api', *options, f'repos/{{owner}}/{{repo}}/{path}']
    return command


def list_dataset_names(test_cases: list[str]) -> str:
    """List the names of datasets.

    Args:
        test_cases: The folders of the datasets, e.g.
            's3://{bucket}/offline/test_cases/rental_listings/v0'.

    Returns:
        The names in one text, e.g. 'rental_listings, crm_accounts'.
    """
    names = ', '.join(path.rstrip('/').split('/')[-2] for path in test_cases)
    return names


def build_release_label(
    verdict: str, test_cases: list[str], commit: str
) -> dict[str, str]:
    """Build what proves in LangSmith that the release check ran.

    Args:
        verdict: 'GO' or 'NO-GO'.
        test_cases: The folders of the datasets that ran.
        commit: The tested commit's full SHA.

    Returns:
        The fields for the evaluation's metadata.
    """
    label = {
        'release_verdict': verdict,
        'release_commit': commit,
        'release_datasets': list_dataset_names(test_cases),
    }
    return label


def is_on_github(commit: str) -> bool:
    """Check that GitHub has a commit, so it can get a status.

    Args:
        commit: The commit's full SHA.

    Returns:
        False when the commit was not pushed.

    Raises:
        subprocess.CalledProcessError: GitHub did not answer.
    """
    try:
        run_command(*build_github_command(f'commits/{commit}'))
    except subprocess.CalledProcessError as error:
        if 'HTTP 422' in error.stderr or 'HTTP 404' in error.stderr:
            return False
        raise
    return True


def wait_for_evaluation(commit: str, evaluation_id: str) -> bool:
    """Wait until LangSmith has counted the runs of a new evaluation.

    Args:
        commit: The tested commit's full SHA.
        evaluation_id: The evaluation's id, which is its name in LangSmith.

    Returns:
        False when LangSmith took too long.

    Raises:
        OSError: LangSmith did not answer.
    """
    deadline = time.monotonic() + MAX_COUNT_SECONDS
    while True:
        evaluation = read_evaluation(commit)
        is_counted = (
            evaluation is not None
            and evaluation.name == evaluation_id
            and evaluation.is_complete
        )
        if is_counted or time.monotonic() > deadline:
            return is_counted
        time.sleep(COUNT_CHECK_SECONDS)


def send_verdict(
    verdict: str,
    test_cases: list[str],
    runs_per_test_case: int,
    commit: str,
    experiment_url: str,
) -> bool:
    """Attach the release check's verdict to the tested commit.

    Args:
        verdict: 'GO' or 'NO-GO'.
        test_cases: The folders of the datasets that ran.
        runs_per_test_case: How often each dataset ran.
        commit: The tested commit's full SHA.
        experiment_url: The evaluation's address in LangSmith.

    Returns:
        False when GitHub did not take it; the command that sends it again
        is then printed.
    """
    description = (
        f'{verdict}, {list_dataset_names(test_cases)}, '
        f'{runs_per_test_case} runs'
    )
    fields = {
        'state': 'success' if verdict == 'GO' else 'failure',
        'context': STATUS_CONTEXT,
        'description': description,
        'target_url': experiment_url,
    }
    options = ['--method', 'POST']
    for name, value in fields.items():
        options += ['-f', f'{name}={value}']
    command = build_github_command(f'statuses/{commit}', *options)
    try:
        run_command(*command)
    except (subprocess.CalledProcessError, OSError) as error:
        print(
            f'⚠️  GitHub did not get the verdict: {error}\n'
            f'Send it again with:\n{shlex.join(command)}'
        )
        return False
    print(f'GitHub: {description}')
    return True


def restart_release_check(commit: str) -> None:
    """Restart the check of the open PR that holds a tested commit.

    The evals add no commit, so nothing else would start the check again.
    When GitHub fails, the command that restarts it is printed.

    Args:
        commit: The tested commit's full SHA.

    Returns:
        None.
    """
    run_id = '<run id>'
    try:
        pulls = json.loads(
            run_command(*build_github_command(f'commits/{commit}/pulls'))
        )
        for pull in pulls:
            if pull['state'] != 'open':
                continue
            path = (
                f'actions/workflows/{WORKFLOW_FILE}/runs'
                f'?head_sha={pull["head"]["sha"]}&per_page=1'
            )
            runs = json.loads(run_command(*build_github_command(path)))
            for run in runs['workflow_runs']:
                run_id = str(run['id'])
                run_command(
                    *build_github_command(
                        f'actions/runs/{run_id}/rerun', '--method', 'POST'
                    )
                )
                print(f'Restarted the check of PR #{pull["number"]}')
    except (subprocess.CalledProcessError, OSError) as error:
        print(
            f'⚠️  The check on GitHub was not restarted: {error}\n'
            f'Restart it with: gh run rerun {run_id}'
        )
