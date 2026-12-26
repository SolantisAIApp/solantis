"""User feedback lines about a run, and the function that stores them."""

import json
import logging
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from solantis_mvp.api.config import settings as app_settings
from solantis_mvp.helpers.file_storage import append_jsonl_to_s3
from solantis_mvp.helpers.slack import post_to_slack

logger = logging.getLogger(__name__)


class UserFeedback(BaseModel):
    """What every feedback line about a run holds; each type adds fields."""

    # fail fast on typo'd field names rather than ignoring them
    model_config = ConfigDict(extra='forbid')

    # which kind of feedback the line is, e.g. 'download'
    type: str
    # run id of the upload the feedback is about
    run_id: str
    # id of the Celery task whose result or gate the user answered
    task_id: str


class RejectFeedback(UserFeedback):
    """The user rejected a result, with the reasons and their own text."""

    type: Literal['reject']
    # the user can select any subset of the predefined option list
    # shown in the modal; the list has 4 options, so 4 is the max we'd
    # ever expect from a non-tampered client
    selected: list[str] = Field(default_factory=list, max_length=4)
    # free-text feedback; max_length matches the frontend Textarea cap
    text: str = Field(default='', max_length=2000)
    # confidence threshold the user had set when submitting
    confidence_threshold: float = Field(ge=0, le=1)
    # client-side ISO-8601 timestamp of when the user clicked submit
    timestamp: str


class DownloadFeedback(UserFeedback):
    """The user downloaded a result, the only sign they accepted it."""

    type: Literal['download']
    format: Literal['parquet', 'csv']
    # confidence threshold the user had set when downloading
    confidence_threshold: float = Field(ge=0, le=1)
    # client-side ISO-8601 timestamp of when the file finished downloading
    timestamp: str


class MessageFeedback(UserFeedback):
    """The user's own words about a run, sent after the download."""

    type: Literal['message']
    # only a UUID, since the id goes into the Slack note
    run_id: str = Field(pattern=r'^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$')
    # max_length matches the frontend Textarea cap
    text: str = Field(min_length=1, max_length=2000)
    # only when the user wants a reply; the pattern asks for something
    # before and after an @, and a dot after it
    email: str | None = Field(
        default=None, max_length=254, pattern=r'^[^@\s]+@[^@\s]+\.[^@\s]+$'
    )
    # confidence threshold of the file the user downloaded
    confidence_threshold: float = Field(ge=0, le=1)
    # client-side ISO-8601 timestamp of when the user clicked send
    timestamp: str


class GateReplyFeedback(UserFeedback):
    """The user's reply at a gate, e.g. the approval of the plan."""

    type: Literal['gate_reply'] = 'gate_reply'
    # the gate it answers, e.g. '{run_id}:plan_approval:1'
    interrupt_id: str
    # the whole reply, e.g. {'decision': 'approve'}
    values: dict[str, Any]


def append_user_feedback(user_id: str, feedback: UserFeedback) -> None:
    """Add one feedback line to the user's file in the feedback bucket.

    The file is {user_id}.jsonl, one per user, so a user's feedback can be
    deleted in one go.

    Args:
        user_id: The user the feedback is from.
        feedback: The typed feedback line.

    Returns:
        None.

    Raises:
        StorageError: If S3 refuses the write or contention persists.
    """
    record = {
        **feedback.model_dump(),
        # server-side fields the client cannot supply itself
        'user_id': user_id,
        'persisted_at': datetime.now(timezone.utc).isoformat(),
    }
    # ensure_ascii=False keeps unicode (e.g. accented characters, emojis in
    # feedback text) human-readable in the JSONL file
    append_jsonl_to_s3(
        bucket=app_settings.aws_feedback_bucket,
        key=f'{user_id}.jsonl',
        line=json.dumps(record, ensure_ascii=False),
    )


def announce_message_in_slack(run_id: str) -> None:
    """Post a note to Slack that a user sent a message about a run.

    The note holds neither the message nor the email address. Nothing is
    sent without the webhook, and a failure is only logged.

    Args:
        run_id: The run the message is about.
    """
    if not app_settings.slack_alert_webhook_url:
        return
    try:
        post_to_slack(
            app_settings.slack_alert_webhook_url,
            f'💬 Solantis {app_settings.app_env.value} '
            f'new feedback for run {run_id}',
        )
    # the message is already saved, so a failed note must not fail anything
    except Exception as error:
        logger.warning(
            '⚠️ feedback note not sent to Slack run_id=%s error=%s',
            run_id,
            type(error).__name__,
        )


def append_user_feedback_quietly(user_id: str, feedback: UserFeedback) -> None:
    """Add one feedback line, and only log a failure.

    For feedback the user doesn't wait for, so a failed write never
    reaches them.

    Args:
        user_id: The user the feedback is from.
        feedback: The typed feedback line.

    Returns:
        None.
    """
    try:
        append_user_feedback(user_id, feedback)
    # any error, also an unreachable S3, which isn't a StorageError
    except Exception as error:
        # the run id for triage, never the line content
        logger.warning(
            '⚠️ feedback not saved type=%s run_id=%s error=%s',
            feedback.type,
            feedback.run_id,
            type(error).__name__,
        )
