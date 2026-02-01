from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from horizon_mvp.api.routes.tasks import router as tasks_router
from horizon_mvp.config import settings

app = FastAPI()

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=['POST', 'GET'],
    allow_headers=['*'],
)


@app.get('/ping')
def ping() -> dict[str, bool]:
    return {'ok': True}


app.include_router(tasks_router)  # include tasks routes post and get
