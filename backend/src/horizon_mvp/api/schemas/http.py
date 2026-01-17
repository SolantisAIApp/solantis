from pydantic import BaseModel


class SubmitGraphRequest(BaseModel):
    target_uri: str
