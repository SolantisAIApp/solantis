"""The release check's verdict on GitHub, as a status of the tested commit."""

import json
import shlex
import subprocess
import time

from check_evals_needed import (
    STATUS_CONTEXT,
    build_github_command,
    call_github,
    is_unknown_commit,
    run_command,
)

WORKFLOW_FILE = 'ci-release-evals.yml'
# how long GitHub may take to cancel a run
MAX_CANCEL_SECONDS = 60
CANCEL_CHECK_SECONDS = 2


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
        call_github(f'commits/{commit}')
    except subprocess.CalledProcessError as error:
        if is_unknown_commit(error):
            return False
        raise
    return True


def send_verdict(
    verdict: str,
    test_cases: list[str],
    runs_per_test_case: int,
    commit: str,
    experiment_url: str | None,
) -> bool:
    """Attach the release check's verdict to the tested commit.

    Args:
        verdict: 'GO' or 'NO-GO'.
        test_cases: The folders of the datasets that ran, e.g.
            's3://{bucket}/offline/test_cases/rental_listings/v0'.
        runs_per_test_case: How often each dataset ran.
        commit: The tested commit's full SHA.
        experiment_url: The evaluation's address in LangSmith, or None when
            the upload failed.

    Returns:
        False when GitHub did not take it; the command that sends it again
        is then printed.
    """
    datasets = [path.rstrip('/').split('/')[-2] for path in test_cases]
    fields = {
        'state': 'success' if verdict == 'GO' else 'failure',
        'context': STATUS_CONTEXT,
        'description': (
            f'{verdict}, {", ".join(datasets)}, {runs_per_test_case} runs'
        ),
    }
    if experiment_url is not None:
        fields['target_url'] = experiment_url
    options = ['--method', 'POST']
    for name, value in fields.items():
        options += ['-f', f'{name}={value}']
    command = build_github_command(f'statuses/{commit}', *options)
    try:
        run_command(*command)
    except (subprocess.CalledProcessError, OSError) as error:
        print(
            f'⚠️  GitHub did not get the verdict: {error}\n'
            f'Send it again with:\n{shlex.join(command)}\n'
            'If the release PR is open, restart its check afterwards.'
        )
        return False
    print(f'GitHub: {fields["description"]}')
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
    run_id = None
    try:
        pulls = json.loads(call_github(f'commits/{commit}/pulls'))
        for pull in pulls:
            if pull['state'] != 'open':
                continue
            runs = json.loads(
                call_github(
                    f'actions/workflows/{WORKFLOW_FILE}/runs'
                    f'?head_sha={pull["head"]["sha"]}&per_page=1'
                )
            )['workflow_runs']
            if not runs:
                continue
            run_id = runs[0]['id']
            if runs[0]['status'] != 'completed':
                cancel_run(run_id)
            call_github(f'actions/runs/{run_id}/rerun', '--method', 'POST')
            print(f'Restarted the check of PR #{pull["number"]}')
    except (subprocess.CalledProcessError, OSError, TimeoutError) as error:
        run = '<run id>' if run_id is None else run_id
        print(
            f'⚠️  The check on GitHub was not restarted: {error}\n'
            f'Restart it with: gh run rerun {run}\n'
            f'If it still waits for an answer, first: gh run cancel {run}'
        )


def cancel_run(run_id: int) -> None:
    """Cancel a run that waits for the owner's answer, and wait for its end.

    Args:
        run_id: The run's id.

    Returns:
        None.

    Raises:
        TimeoutError: GitHub took too long to cancel it.
    """
    call_github(f'actions/runs/{run_id}/cancel', '--method', 'POST')
    deadline = time.monotonic() + MAX_CANCEL_SECONDS
    # GitHub restarts only a run that has ended
    while json.loads(call_github(f'actions/runs/{run_id}'))['status'] != (
        'completed'
    ):
        if time.monotonic() > deadline:
            raise TimeoutError(f'run {run_id} was not cancelled in time')
        time.sleep(CANCEL_CHECK_SECONDS)
