import logging
import uuid

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.middleware.base import (
    BaseHTTPMiddleware,
    RequestResponseEndpoint,
)
from starlette.requests import Request
from starlette.responses import Response

from solantis_mvp.api.config import settings
from solantis_mvp.api.helpers.validation import valid_uuid
from solantis_mvp.api.routes.persist_feedback import (
    router as persist_feedback_router,
)
from solantis_mvp.api.routes.tasks import router as tasks_router

# enable debug logging to the console
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TEN_YEARS_SECONDS = 10 * 365 * 24 * 60 * 60


# Define middleware to set persistent user cookie
# this is called on every Request
class UserCookieMiddleware(BaseHTTPMiddleware):
    """Sets a persistent solantis_user cookie on first request.

    Resolves user_id from a valid solantis_user cookie, else the
    frontend-forwarded device id, else a new UUID, and sets the cookie
    when there's no valid one.
    """

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        # skip cookie logic for health check endpoint
        # this will never be called by users, only aws
        if request.url.path == '/ping':
            return await call_next(request)

        # resolve user_id BEFORE the route handler runs so that
        # request.state.user_id is available inside route handlers.
        # prefer the existing cookie, then the device id forwarded by the
        # frontend (matches Amplitude), else mint a new one
        cookie_id = valid_uuid(request.cookies.get('solantis_user'))
        device_id = valid_uuid(request.headers.get('x-solantis-device'))
        if cookie_id:
            request.state.user_id = cookie_id
            logger.info(f'👤 Existing user: {request.state.user_id}')
        elif device_id:
            request.state.user_id = device_id
            logger.info(f'🔗 Adopted device id: {request.state.user_id}')
        else:
            request.state.user_id = str(uuid.uuid4())
            logger.info(f'🆕 New user: {request.state.user_id}')

        response = await call_next(request)

        # persist solantis_user when there's no valid existing cookie
        if not cookie_id:
            # cross-site cookies (e.g. Vercel frontend → AWS-hosted
            # API on staging/prod) require SameSite=None + Secure
            # to be sent on fetch requests. Local dev is same-site
            # (localhost:3000 ↔ localhost:8000) over HTTP, so it
            # stays on Lax + non-secure.
            is_https_env = settings.app_env != 'local'
            response.set_cookie(
                key='solantis_user',
                value=request.state.user_id,
                max_age=TEN_YEARS_SECONDS,
                path='/',
                httponly=True,
                samesite='none' if is_https_env else 'lax',
                secure=is_https_env,
            )

        return response


app = FastAPI()

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_origin_regex=settings.cors_origin_regex,
    allow_credentials=True,
    allow_methods=['POST', 'GET'],
    allow_headers=['*'],
)

# Register cookie middleware with the app after CORS middleware, so it runs
# after CORS has added its headers.
app.add_middleware(UserCookieMiddleware)


@app.get('/ping')
def ping() -> dict[str, bool]:
    return {'ok': True}


app.include_router(tasks_router)  # include tasks routes post and get
app.include_router(persist_feedback_router)  # POST /persist-feedback
