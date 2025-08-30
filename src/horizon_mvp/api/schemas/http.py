from pydantic import BaseModel


class SubmitGraphRequest(BaseModel):
    source_uri: str
