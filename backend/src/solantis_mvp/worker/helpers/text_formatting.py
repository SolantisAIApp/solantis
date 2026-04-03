"""Text formatting utilities for LLM prose cleanup."""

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


def format_text_summary_md(raw_text: str | None) -> str:
    """Clean raw LLM prose and wrap as markdown summary.

    Args:
        raw_text: Raw text_output from FinalResponse (prose after
                  JSON block removal). May be None.

    Returns:
        Cleaned markdown string with ## Summary heading,
        or empty string if input is None/blank after cleanup.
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

    return f'## Summary\n\n{text}\n'
