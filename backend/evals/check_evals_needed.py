"""Finds whether a release changes code that needs the evals, and which."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

# the commit status that holds the verdict of the evals or the owner's
# decision to go on without them
STATUS_CONTEXT = 'release-check'
# the GitHub environment whose required reviewer decides about another run
ENVIRONMENT = 'release-evals'
MAIN_BRANCH = 'origin/main'
RELEASE_TAGS = 'backend-v*'
VERSION_FILE = 'backend/pyproject.toml'
# every node and everything a node uses
CHECKED_PATHS = (
    'backend/src',
    ':(exclude)backend/src/solantis_mvp/api',
    'backend/poetry.lock',
)
# GitHub refuses a summary of more than 1 MiB
MAX_SUMMARY_CHARACTERS = 200_000
# a command that opens a pull request, at the start of a line or after
# another command, e.g. 'git push && gh pr create --draft'
OPEN_PR_PATTERN = re.compile(
    r'(?:^|[;&|(\n])\s*(?:\w+=\S+\s+)*gh\s+(?:(?:-R|--repo)[\s=]\S+\s+)?'
    r'pr\s+(?:create|new)\b'
)


@dataclass(frozen=True)
class Verdict:
    """What the commit status of one commit says."""

    commit: str
    is_go: bool
    description: str
    url: str | None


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
    newest_verdict: Verdict | None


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


def call_github(path: str, *options: str) -> str:
    """Call GitHub's API for this repo.

    Args:
        path: The path after the repo's own, e.g. 'commits/{sha}/status'.
        options: Further options of the gh command, e.g. '--method', 'POST'.

    Returns:
        GitHub's answer as JSON text.

    Raises:
        subprocess.CalledProcessError: GitHub refused the call or did not
            answer.
    """
    answer = run_command(*build_github_command(path, *options))
    return answer


def build_github_command(path: str, *options: str) -> list[str]:
    """Build the gh command that calls GitHub's API for this repo.

    Args:
        path: The path after the repo's own, e.g. 'commits/{sha}/status'.
        options: Further options of the gh command, e.g. '--method', 'POST'.

    Returns:
        The command's parts. gh itself fills in the owner and the repo.
    """
    command = ['gh', 'api', *options, f'repos/{{owner}}/{{repo}}/{path}']
    return command


def is_unknown_commit(error: subprocess.CalledProcessError) -> bool:
    """Tell a commit that GitHub doesn't have from any other error.

    Args:
        error: The error of a call about one commit.

    Returns:
        True when the commit is not on GitHub.
    """
    is_unknown = 'HTTP 422' in error.stderr or 'HTTP 404' in error.stderr
    return is_unknown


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


def read_verdicts(main_commit: str, head: str) -> list[Verdict]:
    """Read what the evals or the owner said about a branch's commits.

    Args:
        main_commit: The commit of main that the branch starts from.
        head: The branch's newest commit.

    Returns:
        The verdicts, newest commit first, up to and including the first GO.
    """
    commits = run_command(
        'git', 'rev-list', '--topo-order', f'{main_commit}..{head}'
    ).splitlines()
    verdicts = []
    # the evals may have run on main, before the version was changed
    for commit in [*commits, main_commit]:
        try:
            answer = call_github(f'commits/{commit}/status?per_page=100')
        except subprocess.CalledProcessError as error:
            if is_unknown_commit(error):
                continue
            raise
        for status in json.loads(answer)['statuses']:
            if status['context'] == STATUS_CONTEXT:
                verdicts.append(
                    Verdict(
                        commit=commit,
                        is_go=status['state'] == 'success',
                        description=status['description'] or '',
                        url=status.get('target_url'),
                    )
                )
        if verdicts and verdicts[-1].is_go:
            break
    return verdicts


def check_commit(head: str) -> EvalsCheck:
    """Check whether a commit needs the evals before it can be released.

    Args:
        head: The commit or branch.

    Returns:
        The result, with what changed since the last GO, the owner's last
        approval or the last production release.
    """
    main_commit = run_command('git', 'merge-base', MAIN_BRANCH, head)
    if read_version(main_commit) == read_version(head):
        return EvalsCheck(
            is_release=False,
            needs_evals=False,
            compared_with=None,
            changed_files=[],
            changed_lines='',
            newest_verdict=None,
        )
    verdicts = read_verdicts(main_commit, head)
    newest_verdict = verdicts[0] if verdicts else None
    if verdicts and verdicts[-1].is_go:
        compared_with = verdicts[-1].commit
    else:
        compared_with = find_newest_tag()
    # a renamed file counts as a deleted and a new one
    diff = ('git', 'diff', '--no-renames', '--no-ext-diff', '--no-color')
    paths = (compared_with, head, '--', *CHECKED_PATHS)
    changed_files = run_command(*diff, '--name-only', *paths).splitlines()
    says_no_go = newest_verdict is not None and not newest_verdict.is_go
    check = EvalsCheck(
        is_release=True,
        needs_evals=bool(changed_files) or says_no_go,
        compared_with=compared_with,
        changed_files=changed_files,
        changed_lines=run_command(*diff, *paths),
        newest_verdict=newest_verdict,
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
    if check.newest_verdict is not None:
        verdict = check.newest_verdict
        lines.append(
            f'Newest verdict: {verdict.description} ({verdict.commit[:7]}'
            f'{", " + verdict.url if verdict.url else ""})'
        )
    if check.changed_files:
        lines.append(
            f'The evals are needed. Changed since {check.compared_with}, '
            'and used by a node:'
        )
        lines += [f'- {path}' for path in check.changed_files]
    elif check.needs_evals:
        lines.append('The evals are needed, because they said NO-GO.')
    else:
        lines.append(
            'No evals needed: no file a node uses has changed since '
            f'{check.compared_with}.'
        )
    description = '\n'.join(lines)
    return description


def write_summary(check: EvalsCheck) -> None:
    """Write the result to the page of the GitHub run and to its outputs.

    Args:
        check: The result.

    Returns:
        None.
    """
    summary = describe_check(check)
    if check.needs_evals:
        summary = (
            '## Do you want to run the evals again?\n\n'
            '- **Approve** means no, and this PR can be merged.\n'
            '- **Reject** means yes. Tell Claude to run them.\n\n'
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
    with Path(os.environ['GITHUB_STEP_SUMMARY']).open('a') as file:
        file.write(summary)
    with Path(os.environ['GITHUB_OUTPUT']).open('a') as file:
        file.write(f'evals_needed={str(check.needs_evals).lower()}\n')


def has_reviewer() -> bool:
    """Check that GitHub stops and asks somebody before it goes on.

    Returns:
        True when the environment has a required reviewer.

    Raises:
        subprocess.CalledProcessError: The environment doesn't exist, or
            GitHub did not answer.
    """
    environment = json.loads(call_github(f'environments/{ENVIRONMENT}'))
    has_one = any(
        rule['type'] == 'required_reviewers' and rule['reviewers']
        for rule in environment['protection_rules']
    )
    return has_one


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
    except (subprocess.CalledProcessError, OSError, ValueError) as error:
        details = getattr(error, 'stderr', None) or ''
        return (
            'The check whether this release needs the evals failed, so the '
            f'PR stays closed: {error} {details}'.strip()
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
        None; the exit code is 1 when nobody would be asked about a release
        that needs the evals.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument(
        '--ci',
        action='store_true',
        help='write the result to the page of the GitHub run',
    )
    modes.add_argument(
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
    if arguments.ci:
        write_summary(check)
        if check.needs_evals and not has_reviewer():
            print(
                f'The GitHub environment {ENVIRONMENT} has no required '
                'reviewer, so nobody would be asked.'
            )
            sys.exit(1)


if __name__ == '__main__':
    main()
