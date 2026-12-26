"""Finds whether a release changes code that needs the evals, and which."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import ssl
import subprocess
import sys
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

MAIN_BRANCH = 'origin/main'
RELEASE_TAGS = 'backend-v*'
VERSION_FILE = 'backend/pyproject.toml'
ENV_FILE = 'backend/.env'
# every node and everything a node uses
CHECKED_PATHS = (
    'backend/src',
    ':(exclude)backend/src/solantis_mvp/api',
    'backend/poetry.lock',
)
# the middle of fewer runs says nothing about how far runs are apart
MIN_RELEASE_RUNS = 3
LANGSMITH_TIMEOUT_SECONDS = 20
# the certificates of macOS; Python from python.org brings none
SYSTEM_CERTIFICATES = Path('/etc/ssl/cert.pem')
# GitHub refuses a summary of more than 1 MiB
MAX_SUMMARY_CHARACTERS = 200_000
# a command that opens a pull request, at the start of a line or after
# another command, e.g. 'git push && gh pr create --draft'
OPEN_PR_PATTERN = re.compile(
    r'(?:^|[;&|(\n])\s*(?:\w+=\S+\s+)*gh\s+(?:(?:-R|--repo)[\s=]\S+\s+)?'
    r'pr\s+(?:create|new)\b'
)


@dataclass(frozen=True)
class ReleaseEvaluation:
    """What LangSmith knows about the release check of one commit."""

    commit: str
    name: str
    verdict: str
    finished_runs: int
    # the runs that all its datasets need together
    needed_runs: int
    url: str

    @property
    def is_complete(self) -> bool:
        """Whether LangSmith holds every run that the verdict needs."""
        return self.finished_runs >= self.needed_runs

    @property
    def is_go(self) -> bool:
        """Whether the evals ran in full and said GO."""
        return self.verdict == 'GO' and self.is_complete


@dataclass(frozen=True)
class EvalsCheck:
    """Whether a commit needs the evals before it can be released."""

    is_release: bool
    needs_evals: bool
    # what the code was compared with, e.g. 'backend-v0.5.0'; None when the
    # commit is no release
    compared_with: str | None
    changed_files: list[str]
    changed_lines: str
    newest_evaluation: ReleaseEvaluation | None


def run_command(*command: str) -> str:
    """Run a command.

    Args:
        command: The command's parts, e.g. 'git', 'status'.

    Returns:
        What the command printed.

    Raises:
        subprocess.CalledProcessError: The command failed.
    """
    output = subprocess.run(
        command, capture_output=True, text=True, check=True
    ).stdout.strip()
    return output


def read_setting(name: str) -> str:
    """Read a setting from the environment, or else from the .env file.

    Args:
        name: The setting's name, e.g. 'LANGSMITH_ENDPOINT'.

    Returns:
        The setting's value.

    Raises:
        ValueError: The setting is missing in both.
    """
    value = os.environ.get(name, '')
    env_file = Path(ENV_FILE)
    if not value and env_file.exists():
        for line in env_file.read_text().splitlines():
            key, _, text = line.strip().removeprefix('export ').partition('=')
            if key.strip() == name:
                value = text.strip().strip('\'"')
    if not value:
        raise ValueError(f'{name} is not set')
    return value


def read_evaluation(commit: str) -> ReleaseEvaluation | None:
    """Read the newest release check of a commit from LangSmith.

    Args:
        commit: The commit's full SHA.

    Returns:
        The evaluation, or None when no release check ran on this commit.

    Raises:
        OSError: LangSmith refused the call or did not answer.
        ValueError: A LangSmith setting is missing.
    """
    endpoint = read_setting('LANGSMITH_ENDPOINT')
    query = urllib.parse.urlencode(
        {
            'metadata': json.dumps({'release_commit': commit}),
            'include_stats': 'true',
        }
    )
    request = urllib.request.Request(
        f'{endpoint}/api/v1/sessions?{query}',
        headers={'x-api-key': read_setting('LANGSMITH_API_KEY')},
    )
    context = ssl.create_default_context()
    if SYSTEM_CERTIFICATES.exists():
        context.load_verify_locations(SYSTEM_CERTIFICATES)
    with urllib.request.urlopen(
        request, timeout=LANGSMITH_TIMEOUT_SECONDS, context=context
    ) as response:
        answer = json.load(response)
    # a GO of another commit must never count, however LangSmith filters
    found = [
        one
        for one in answer
        if one['extra']['metadata'].get('release_commit') == commit
    ]
    if not found:
        return None
    newest = max(found, key=lambda one: one['start_time'])
    metadata = newest['extra']['metadata']
    # every finished run has the score 'passed', 1 or 0
    scores = (newest['feedback_stats'] or {}).get('passed') or {'n': 0}
    datasets = metadata['release_datasets'].split(', ')
    # the site has the address of the API without 'api.'
    site = endpoint.replace('api.', '', 1)
    evaluation = ReleaseEvaluation(
        commit=commit,
        name=newest['name'],
        verdict=metadata['release_verdict'],
        finished_runs=min(newest['run_count'] or 0, scores['n']),
        needed_runs=MIN_RELEASE_RUNS * len(datasets),
        url=f'{site}/o/{newest["tenant_id"]}/projects/p/{newest["id"]}',
    )
    return evaluation


def read_version(commit: str) -> str:
    """Read the app's version at a commit.

    Args:
        commit: The commit, branch or tag.

    Returns:
        The line that sets the version, e.g. "version = '0.5.0'".

    Raises:
        ValueError: The file sets no version.
    """
    text = run_command('git', 'show', f'{commit}:{VERSION_FILE}')
    for line in text.splitlines():
        if line.startswith('version ='):
            return line
    raise ValueError(f'{VERSION_FILE} sets no version at {commit}')


def find_newest_tag() -> str:
    """Find the tag of the last production release.

    Returns:
        The tag, e.g. 'backend-v0.5.0'.

    Raises:
        ValueError: The repo has no such tag.
    """
    tags = run_command(
        'git', 'tag', '--list', RELEASE_TAGS, '--sort=-version:refname'
    ).splitlines()
    if not tags:
        raise ValueError(f'There is no {RELEASE_TAGS} tag to compare with')
    return tags[0]


def read_evaluations(main_commit: str, head: str) -> list[ReleaseEvaluation]:
    """Read the release checks of a branch's commits.

    Args:
        main_commit: The commit of main that the branch starts from.
        head: The branch's newest commit.

    Returns:
        The evaluations, newest commit first, up to and including the first
        GO.
    """
    commits = run_command(
        'git', 'rev-list', '--topo-order', f'{main_commit}..{head}'
    ).splitlines()
    evaluations = []
    # the evals may have run on main, before the version was changed
    for commit in [*commits, main_commit]:
        evaluation = read_evaluation(commit)
        if evaluation is None:
            continue
        evaluations.append(evaluation)
        if evaluation.is_go:
            break
    return evaluations


def check_commit(head: str) -> EvalsCheck:
    """Check whether a commit needs the evals before it can be released.

    Args:
        head: The commit or branch.

    Returns:
        The result, with what changed since the last GO or else since the
        last production release.
    """
    main_commit = run_command('git', 'merge-base', MAIN_BRANCH, head)
    if read_version(main_commit) == read_version(head):
        return EvalsCheck(
            is_release=False,
            needs_evals=False,
            compared_with=None,
            changed_files=[],
            changed_lines='',
            newest_evaluation=None,
        )
    evaluations = read_evaluations(main_commit, head)
    newest_evaluation = evaluations[0] if evaluations else None
    if evaluations and evaluations[-1].is_go:
        compared_with = evaluations[-1].commit
    else:
        compared_with = find_newest_tag()
    # a renamed file counts as a deleted and a new one
    diff = ('git', 'diff', '--no-renames', '--no-ext-diff', '--no-color')
    paths = (compared_with, head, '--', *CHECKED_PATHS)
    changed_files = run_command(*diff, '--name-only', *paths).splitlines()
    newest_is_no_go = (
        newest_evaluation is not None and not newest_evaluation.is_go
    )
    check = EvalsCheck(
        is_release=True,
        needs_evals=bool(changed_files) or newest_is_no_go,
        compared_with=compared_with,
        changed_files=changed_files,
        changed_lines=run_command(*diff, *paths),
        newest_evaluation=newest_evaluation,
    )
    return check


def describe_check(check: EvalsCheck) -> str:
    """Describe the result in a few lines.

    Args:
        check: The result.

    Returns:
        The text, with one line per changed file.
    """
    if not check.is_release:
        return 'No evals needed: this change keeps the version.'
    lines = []
    evaluation = check.newest_evaluation
    if evaluation is not None:
        lines.append(
            f'Newest evaluation: {evaluation.verdict}, '
            f'{evaluation.finished_runs} of {evaluation.needed_runs} runs '
            f'finished, commit {evaluation.commit[:7]}, {evaluation.url}'
        )
    if check.changed_files:
        lines.append(
            f'The evals are needed. Changed since {check.compared_with}, '
            'and used by a node:'
        )
        lines += [f'- {path}' for path in check.changed_files]
    elif check.needs_evals:
        lines.append('The evals are needed: the newest evaluation is no GO.')
    else:
        lines.append(
            'No evals needed: no file a node uses has changed since '
            f'{check.compared_with}.'
        )
    description = '\n'.join(lines)
    return description


def write_summary(check: EvalsCheck, path: Path) -> None:
    """Write the result to the page of the GitHub run.

    Args:
        check: The result.
        path: The file that GitHub shows on the page.

    Returns:
        None.
    """
    summary = describe_check(check)
    if check.needs_evals:
        summary = (
            '## Do you want to run the evals again?\n\n'
            '- **No:** merge this PR anyway, by bypassing the rules of '
            'main.\n'
            '- **Yes:** tell Claude to run them. After a GO, this check '
            'turns green.\n\n'
            f'{summary}\n'
        )
    if check.changed_lines:
        changed_lines = check.changed_lines
        if len(changed_lines) > MAX_SUMMARY_CHARACTERS:
            changed_lines = (
                f'{changed_lines[:MAX_SUMMARY_CHARACTERS]}\n'
                '... cut here, the PR shows all changed lines'
            )
        # more backticks than any prompt file has in a row
        fence = '`' * 10
        summary += f'\n{fence}diff\n{changed_lines}\n{fence}\n'
    with path.open('a') as file:
        file.write(summary)


def find_pr_head(options: str) -> str:
    """Find the branch that a command opens a pull request for.

    Args:
        options: The command's text after 'gh pr create'.

    Returns:
        The branch that --head names, as it is on GitHub or else as it is
        here; 'HEAD' when the command names none.
    """
    try:
        # a quoted text, such as the PR's description, stays one part
        parts = shlex.split(options)
    except ValueError:
        # a quote is not closed, as in some multi-line descriptions
        return 'HEAD'
    branch = None
    for position, part in enumerate(parts):
        # the next command starts here
        if part in ('&&', '||', ';', '|'):
            break
        if part in ('--head', '-H') and position + 1 < len(parts):
            branch = parts[position + 1]
        elif part.startswith('--head='):
            branch = part.removeprefix('--head=')
    if branch is None:
        return 'HEAD'
    # a branch of a fork is named {owner}:{branch}
    branch = branch.split(':')[-1]
    pushed_branch = f'origin/{branch}'
    is_pushed = run_command(
        'git', 'branch', '--remotes', '--list', pushed_branch
    )
    head = pushed_branch if is_pushed else branch
    return head


def answer_hook(hook_input: str) -> str | None:
    """Decide whether Claude may run a command that opens a pull request.

    Args:
        hook_input: The JSON that Claude Code sends before each command.

    Returns:
        Why the command is blocked, or None when it may run.
    """
    call = json.loads(hook_input)
    command = call['tool_input']['command']
    opens_pr = OPEN_PR_PATTERN.search(command)
    if opens_pr is None:
        return None
    try:
        os.chdir(call['cwd'])
        os.chdir(run_command('git', 'rev-parse', '--show-toplevel'))
        # another repo has no evals
        if not Path(VERSION_FILE).exists():
            return None
        # the newest release tag and main as they are on GitHub
        run_command('git', 'fetch', '--quiet', '--tags', 'origin')
        check = check_commit(find_pr_head(command[opens_pr.end() :]))
    except (
        subprocess.CalledProcessError,
        OSError,
        ValueError,
        KeyError,
    ) as error:
        details = getattr(error, 'stderr', None) or ''
        return (
            'The check whether this release needs the evals failed, so the '
            f'PR stays closed: {error!r} {details}'.strip()
        )
    reason = None
    if check.needs_evals:
        reason = (
            'This release PR needs a GO from the evals first.\n'
            f'{describe_check(check)}\n'
            'Push the branch, then run in backend/, after the owner said yes '
            'to the cost: poetry run python evals/run_evaluation.py --release'
        )
    return reason


def main() -> None:
    """Check the current commit, or answer Claude Code's hook.

    Returns:
        None; the exit code is 1 when the current commit needs the evals.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        '--hook',
        action='store_true',
        help="answer Claude Code's hook, which sends the command on stdin",
    )
    arguments = parser.parse_args()
    if arguments.hook:
        reason = answer_hook(sys.stdin.read())
        if reason is not None:
            decision = {
                'hookEventName': 'PreToolUse',
                'permissionDecision': 'deny',
                'permissionDecisionReason': reason,
            }
            print(json.dumps({'hookSpecificOutput': decision}))
        return
    # git reads the checked paths from the current folder
    os.chdir(run_command('git', 'rev-parse', '--show-toplevel'))
    check = check_commit('HEAD')
    print(describe_check(check))
    summary_path = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary_path:
        write_summary(check, Path(summary_path))
    sys.exit(1 if check.needs_evals else 0)


if __name__ == '__main__':
    main()
