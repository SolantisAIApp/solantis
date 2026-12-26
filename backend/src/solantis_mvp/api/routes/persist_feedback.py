import logging
from typing import Annotated

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Response,
)
from pydantic import Field

from solantis_mvp.api.guards import require_browser_origin, resolve_known_user
from solantis_mvp.api.helpers.user_feedback import (
    DownloadFeedback,
    MessageFeedback,
    RejectFeedback,
    announce_message_in_slack,
    append_user_feedback,
)
from solantis_mvp.helpers.file_storage import StorageError

# groups endpoints under /persist-feedback prefix
router = APIRouter(prefix='/persist-feedback', tags=['feedback'])
logger = logging.getLogger(__name__)

# Request body for POST /persist-feedback, chosen by its type. Mirrors the
# FeedbackPayload type in frontend/src/lib/api/post-feedback.ts.
FeedbackPayload = Annotated[
    RejectFeedback | DownloadFeedback | MessageFeedback,
    Field(discriminator='type'),
]


@router.post(
    '', status_code=204, dependencies=[Depends(require_browser_origin)]
)
def persist_feedback(
    body: FeedbackPayload,
    background_tasks: BackgroundTasks,
    # runs before this handler: reads the user id off the request and
    # rejects callers that carry none
    user_id: str = Depends(resolve_known_user),
) -> Response:
    """Append one feedback record to the user's JSONL file in S3.

    Storage path: {feedback_bucket}/{user_id}.jsonl — one file per
    user, one JSON line per submission. A message is also announced in
    Slack, after the response.

    Returns:
        204 No Content on success.

    Raises:
        403 if the request carries no user id or no allowed origin.
        422 if the request body fails ``FeedbackPayload`` validation
            (handled by FastAPI before this handler runs).
        503 if S3 is unavailable or contention persists past retries.
    """
    try:
        # write the record as one JSON line at the end of this
        # user's {user_id}.jsonl file in the feedback bucket
        append_user_feedback(user_id, body)
    except StorageError:
        # log run_id for triage, never the line content
        logger.warning(
            'Feedback persistence failed for run_id=%s',
            body.run_id,
        )
        raise HTTPException(status_code=503, detail='Storage unavailable')

    if isinstance(body, MessageFeedback):
        background_tasks.add_task(announce_message_in_slack, body.run_id)
    return Response(status_code=204)
