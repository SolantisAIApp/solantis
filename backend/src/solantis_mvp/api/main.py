import logging

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from solantis_mvp.api.config import settings
from solantis_mvp.api.guards import require_browser_origin, resolve_known_user
from solantis_mvp.api.routes.persist_feedback import (
    router as persist_feedback_router,
)
from solantis_mvp.api.routes.tasks import router as tasks_router

# enable debug logging to the console
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Swagger publishes the enqueue contract, so it is served locally only
app = FastAPI(
    docs_url='/docs' if settings.docs_enabled else None,
    redoc_url='/redoc' if settings.docs_enabled else None,
    openapi_url='/openapi.json' if settings.docs_enabled else None,
)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_origin_regex=settings.cors_origin_regex,
    allow_credentials=True,
    allow_methods=['POST', 'GET'],
    allow_headers=['*'],
)


@app.get('/')
def root() -> dict[str, str]:
    """
    Identify the service to anything that reaches the API host.

    Returns:
        dict[str, str]: The service name and the address of the app.
    """
    return {
        'service': 'solantis-api',
        'site': 'https://www.solantis.app',
    }


@app.get('/ping')
def ping() -> dict[str, bool]:
    return {'ok': True}


@app.get('/me', dependencies=[Depends(require_browser_origin)])
def read_me(
    # the caller's user id from the cookie or device header, never a new one
    user_id: str = Depends(resolve_known_user),
) -> dict[str, str]:
    """
    Tell a visitor their own Solantis id, so a deletion request can name it.

    The id is in a cookie the page can't read, so the page asks here.

    Args:
        user_id: The caller's user id.

    Returns:
        dict[str, str]: The id, e.g. {'user_id': '{user_id}'}; a caller
        without an id gets 403 and never a new one.
    """
    return {'user_id': user_id}


app.include_router(tasks_router)  # include tasks routes post and get
app.include_router(persist_feedback_router)  # POST /persist-feedback
