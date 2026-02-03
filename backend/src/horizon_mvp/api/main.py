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

from horizon_mvp.api.routes.tasks import router as tasks_router
from horizon_mvp.config import settings

# enable debug logging to the console
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

TEN_YEARS_SECONDS = 10 * 365 * 24 * 60 * 60


# Define middleware to set persistent user cookie
# this is called on every Request
class UserCookieMiddleware(BaseHTTPMiddleware):
    """Sets a persistent horizon_user cookie on first request.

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

        response = await call_next(request)

        if 'horizon_user' not in request.cookies:
            user_id = str(uuid.uuid4())  # random UUID
            # Add a horizon_user cookie to the response if it didn't yet exist
            # on the request
            response.set_cookie(
                key='horizon_user',
                value=user_id,  # set the cookie value to the random UUID
                max_age=TEN_YEARS_SECONDS,  # expires in 10 years
                # set the cookie for all routes, the cookie will be the same
                # for the same user across routes
                path='/',
                httponly=True,
                samesite='lax',
            )
            # log the new user id set as cookie
            logger.info(f'New user: {user_id}')
        else:
            # log the existing user id from the cookie
            logger.info(f'Existing user: {request.cookies["horizon_user"]}')

        return response


app = FastAPI()

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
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
