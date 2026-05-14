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

    If the cookie is missing, a new UUID is generated and set.
    The user_id (new or existing) is logged on every request.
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
        # request.state.user_id is available inside route handlers
        if 'solantis_user' in request.cookies:
            request.state.user_id = request.cookies['solantis_user']
            logger.info(f'Existing user: {request.state.user_id}')
        else:
            request.state.user_id = str(uuid.uuid4())
            logger.info(f'New user: {request.state.user_id}')

        response = await call_next(request)

        # set cookie on response only for new users
        if 'solantis_user' not in request.cookies:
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
            # JS-readable mirror so Amplitude's device_id matches
            # backend logs — same UUID across frontend + backend.
            response.set_cookie(
                key='solantis_device',
                value=request.state.user_id,
                max_age=TEN_YEARS_SECONDS,
                path='/',
                httponly=False,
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
