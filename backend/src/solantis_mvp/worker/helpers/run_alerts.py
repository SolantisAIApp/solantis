"""Decide why a part of a run needs an alert, and post the alert to Slack."""

import json
import logging
import urllib.request
from typing import Any, Optional

from celery.exceptions import SoftTimeLimitExceeded
from langsmith.run_trees import get_cached_client
from langsmith.utils import tracing_is_enabled

from solantis_mvp.worker.config import settings
from solantis_mvp.worker.constants import (
    ALERT_MAX_COST_USD,
    ALERT_MAX_PART_SECONDS,
    GRAPH_TASK_SOFT_TIME_LIMIT_SECONDS,
)
from solantis_mvp.worker.helpers.cost_and_runtime import RunUsage
from solantis_mvp.worker.helpers.run_records import read_tracing_project
from solantis_mvp.worker.schemas.state import GraphError

log = logging.getLogger('solantis.graph')

# a slow Slack must never hold up the worker for long
ALERT_POST_TIMEOUT_SECONDS = 5


def find_alert_reasons(
    is_planning: bool,
    part_seconds: float,
    cost_usd: Optional[float],
    end_state: Optional[dict[str, Any]],
    error: Optional[BaseException],
) -> list[str]:
    """Decide why a part of a run that just ended needs an alert.

    Args:
        is_planning: True when planning ended, False when filling ended.
        part_seconds: How long that part ran.
        cost_usd: The run's cost so far; None when it isn't fully known.
        end_state: The run's state at the end of the part, if any.
        error: The exception the part ended with, if any.

    Returns:
        One short text per reason, e.g. ['cost $2.01, over $2.00']; empty
        when the part ended within all limits.
    """
    reasons = []
    if isinstance(error, SoftTimeLimitExceeded):
        reasons.append(f'stopped after {GRAPH_TASK_SOFT_TIME_LIMIT_SECONDS} s')
    # only the class, since an exception's text can hold user data
    elif error is not None:
        reasons.append(f'failed: {type(error).__name__}')
    graph_error = end_state.get('error') if end_state else None
    # the reason text of a GraphError can hold user data, so it stays out
    if graph_error is not None:
        failure = GraphError.model_validate(graph_error)
        reasons.append(f'failed: {failure.error_type} in {failure.source_node}')
    if cost_usd is not None and cost_usd > ALERT_MAX_COST_USD:
        reasons.append(f'cost ${cost_usd:.2f}, over ${ALERT_MAX_COST_USD:.2f}')
    if part_seconds > ALERT_MAX_PART_SECONDS:
        part = 'planning' if is_planning else 'filling'
        reasons.append(
            f'{part} took {part_seconds:.0f} s, over {ALERT_MAX_PART_SECONDS} s'
        )
    return reasons


def send_run_alert(
    run_id: str,
    reasons: list[str],
    usage: Optional[RunUsage],
    trace_ids: dict[str, Optional[str]],
) -> None:
    """Post one alert about a run to the Slack webhook.

    It may wait for LangSmith and Slack, so run it in its own thread when
    nothing may wait for it.

    Args:
        run_id: The run's id.
        reasons: Why the alert is sent; nothing is sent when empty.
        usage: The run's cost and time so far, if they are known.
        trace_ids: The run's LangSmith trace ids by part, e.g.
            {'planning': '01a2...', 'filling': None}.

    Returns:
        None; nothing is sent without the webhook, and a failure is only
        logged.
    """
    if not reasons or not settings.slack_alert_webhook_url:
        return
    # the message holds ids, numbers and reasons only, never user data
    lines = [f'🚨 Solantis {settings.app_env.value} run {run_id}']
    lines += [f'• {reason}' for reason in reasons]
    if usage is None:
        lines.append('cost and times unknown')
    else:
        cost = 'unknown' if usage.cost_usd is None else f'${usage.cost_usd:.2f}'
        planning = usage.planning_runtime_seconds
        filling = usage.execution_runtime_seconds
        lines.append(
            f'cost {cost}'
            + ('' if planning is None else f' · planning {planning:.0f} s')
            + ('' if filling is None else f' · filling {filling:.0f} s')
        )
    try:
        project = (
            read_tracing_project(get_cached_client())
            if tracing_is_enabled()
            else None
        )
        if project is not None:
            for part, trace_id in trace_ids.items():
                if trace_id is not None:
                    lines.append(
                        f'{part} trace: '
                        f'{project.url}/r/{trace_id}?trace_id={trace_id}'
                    )
    # the alert matters more than its links, so it goes out without them
    except Exception as error:
        log.warning(
            '⚠️ [run_alerts] trace links left out run_id=%s error=%r',
            run_id,
            error,
        )
    request = urllib.request.Request(
        settings.slack_alert_webhook_url,
        data=json.dumps({'text': '\n'.join(lines)}).encode(),
        headers={'Content-Type': 'application/json'},
        method='POST',
    )
    try:
        with urllib.request.urlopen(
            request, timeout=ALERT_POST_TIMEOUT_SECONDS
        ):
            log.info('🚨 [run_alerts] alert sent run_id=%s', run_id)
    except Exception as error:
        log.warning(
            '⚠️ [run_alerts] alert not sent run_id=%s error=%r',
            run_id,
            error,
        )
