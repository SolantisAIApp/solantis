import json
import logging
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from solantis_mvp.api.config import settings as app_settings
from solantis_mvp.api.guards import resolve_feedback_user
from solantis_mvp.helpers.file_storage import (
    StorageError,
    append_jsonl_to_s3,
)

# groups endpoints under /persist-feedback prefix
router = APIRouter(prefix='/persist-feedback', tags=['feedback'])
logger = logging.getLogger(__name__)


class FeedbackPayload(BaseModel):
    """Request body for POST /persist-feedback. Mirrors the
    FeedbackPayload interface in
    frontend/src/lib/api/post-feedback.ts."""

    # fail fast on typo'd field names rather than ignoring them
    model_config = ConfigDict(extra='forbid')

    # discriminator for future feedback types (e.g. 'accept' later)
    type: Literal['reject']
    # run id, shared across the sample and full graphs of one upload
    run_id: str
    # task id, distinct between the sample task and the full task
    task_id: str
    # which review phase the user was on when they submitted
    mode: Literal['sample', 'full']
    # the user can select any subset of the predefined option list
    # shown in the modal; both sample and full lists have 4 options,
    # so 4 is the max we'd ever expect from a non-tampered client
    selected: list[str] = Field(default_factory=list, max_length=4)
    # free-text feedback; max_length matches the frontend Textarea cap
    text: str = Field(default='', max_length=2000)
    # confidence threshold the user had set when submitting
    confidence_threshold: float = Field(ge=0, le=1)
    # client-side ISO-8601 timestamp of when the user clicked submit
    timestamp: str


class FeedbackRecord(FeedbackPayload):
    """FeedbackPayload enriched with server-side fields the client
    cannot supply itself. The route handler builds this from the
    request body before serializing it for storage."""

    # user_id from the solantis_user cookie (httpOnly, so the
    # frontend cannot read it; only the backend can attach it)
    user_id: str
    # server-side ISO-8601 timestamp of when we wrote the record
    persisted_at: str


@router.post('', status_code=204)
def persist_feedback(
    body: FeedbackPayload,
    # runs before this handler: reads the user id off the request and
    # rejects callers that carry none
    user_id: str = Depends(resolve_feedback_user),
) -> Response:
    """Append one feedback record to the user's JSONL file in S3.

    Storage path: {feedback_bucket}/{user_id}.jsonl — one file per
    user, one JSON line per submission.

    Returns:
        204 No Content on success.

    Raises:
        403 if the request carries no user id.
        422 if the request body fails ``FeedbackPayload`` validation
            (handled by FastAPI before this handler runs).
        503 if S3 is unavailable or contention persists past retries.
    """
    # build the stored record by extending the request body with the
    # two server-stamped fields. **body.model_dump() spreads all
    # FeedbackPayload fields into FeedbackRecord's constructor.
    record = FeedbackRecord(
        **body.model_dump(),
        user_id=user_id,
        persisted_at=datetime.now(timezone.utc).isoformat(),
    )

    # ensure_ascii=False keeps unicode (e.g. accented characters,
    # emojis in feedback text) human-readable in the JSONL file
    line = json.dumps(record.model_dump(), ensure_ascii=False)

    try:
        # write the record as one JSON line at the end of this
        # user's {user_id}.jsonl file in the feedback bucket
        append_jsonl_to_s3(
            bucket=app_settings.aws_feedback_bucket,
            key=f'{user_id}.jsonl',
            line=line,
        )
    except StorageError:
        # log run_id + mode for triage, never the line content
        logger.warning(
            'Feedback persistence failed for run_id=%s mode=%s',
            body.run_id,
            body.mode,
        )
        raise HTTPException(status_code=503, detail='Storage unavailable')

    return Response(status_code=204)
