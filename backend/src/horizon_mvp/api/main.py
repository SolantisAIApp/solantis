from fastapi import FastAPI

from horizon_mvp.api.routes.tasks import router as tasks_router

app = FastAPI()


@app.get('/ping')
def ping() -> dict[str, bool]:
    return {'ok': True}


app.include_router(tasks_router)  # include tasks routes post and get
