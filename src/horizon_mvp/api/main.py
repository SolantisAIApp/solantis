from fastapi import FastAPI
from pydantic import BaseModel


class SayHelloRequest(BaseModel):
    name: str


app = FastAPI()


@app.post('/')
def say_hello(request: SayHelloRequest) -> dict[str, str]:
    return {'message': f'Hello, {request.name}!'}
