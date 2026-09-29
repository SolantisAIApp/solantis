"""Text formatting utilities for LLM prose cleanup and error traces."""

import re

# Strips the <done/> sentinel the planner LLM appends to signal
# completion — not meant for the user-facing summary.
# Matches: <done/>, <done>, <done />, < done/>, <DONE/>, <Done/>
DONE_SENTINEL = re.compile(r'<\s*done\s*/?\s*>', re.IGNORECASE)

# Removes orphan markdown code fence markers left over after
# _parse_final_llm_response strips the JSON block from the LLM response.
# Matches: ```, ```json, ```python, ```csv (triple backticks with
# optional language tag, no closing fence required)
ORPHAN_CODE_FENCE = re.compile(r'```\w*')

# Collapses three or more consecutive newlines into exactly two
# (one blank line) to clean up gaps left after stripping sentinels
# and code fences.
# Matches: \n\n\n, \n\n\n\n, and any longer run of newlines
EXCESS_BLANK_LINES = re.compile(r'\n{3,}')

# a line that states an error: an error name ending in Error or Exception,
# optionally with its module path, then a colon, e.g. 'KeyError: isbn' or
# 'polars.exceptions.ColumnNotFoundError: unable to find column "title"'
ERROR_LINE_PATTERN = re.compile(r'^[\w.]*(Error|Exception)\b:')
# the most characters of an error line shown in a log line
MAX_ERROR_LINE_CHARS = 200


def find_error_line(error: str | None) -> str | None:
    """Find the line of an error trace that states the error.

    Args:
        error: A validate run's error trace, or None.

    Returns:
        The last line that starts with an error name and a colon, else the
        last non-empty line, at most MAX_ERROR_LINE_CHARS long; None when
        there is no error. Example:
            'ColumnNotFoundError: unable to find column "title"; ...'
    """
    if not error:
        return None
    lines = [line.strip() for line in error.splitlines() if line.strip()]
    # search from the end: the error line comes after the trace's frames
    for line in reversed(lines):
        if ERROR_LINE_PATTERN.match(line):
            return line[:MAX_ERROR_LINE_CHARS]
    return lines[-1][:MAX_ERROR_LINE_CHARS] if lines else None


def format_text_summary_md(raw_text: str | None) -> str:
    """Clean raw LLM prose into markdown paragraph.

    Args:
        raw_text: Raw text to clean up. May be None.

    Returns:
        Cleaned markdown string or empty string if input is None/blank
        after cleanup.
    """
    if not raw_text:
        return ''

    # match all patterns defined above and replace with nothing (remove)
    text = DONE_SENTINEL.sub('', raw_text)
    text = ORPHAN_CODE_FENCE.sub('', text)
    text = EXCESS_BLANK_LINES.sub('\n\n', text)
    text = text.strip()

    if not text:
        return ''

    return f'{text}\n'
