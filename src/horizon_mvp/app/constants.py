from typing import Set

# Define constants for LangGraph
MAGIC_BYTE = b'PAR1'
REDIS_URI = 'redis://default:7nwzStRb5LyjC6gox6U50oxWDNUSkyWy@redis-17672.c279.us-central1-1.gce.redns.redis-cloud.com:17672'
MISSING_VALUE_MARKERS: list[str] = [
    '',
    ' ',
    'null',
    'nan',
    '?',
    'na',
    'n/a',
    '-',
    '--',
    '0',
    'unknown',
    'missing',
    'tbd',
    'nd',
    'n.d.',
    '999',
    '9999',
    'inf',
    '-inf',
    'none',
]
# Define subsets of missing values that belong in safe nulls and maybe nulls
SAFE_NULLS: Set[str] = {'', ' ', 'null', 'nan', '?'}
MAYBE_NULLS: Set[str] = {
    'na',
    'n/a',
    '-',
    '--',
    '0',
    'unknown',
    'missing',
    'tbd',
    'nd',
    'n.d.',
    '999',
    '9999',
    'inf',
    '-inf',
    'none',
}

# define system prompt for planner V0
PLANNER_SYSTEM_PROMPT_V0 = """
You are a data analyst focused on filling missing values in user datasets.
"""
