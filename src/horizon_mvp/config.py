from enum import StrEnum

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Env(StrEnum):
    local = 'local'
    dev = 'dev'
    prod = 'prod'


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file='.env', env_file_encoding='utf-8')
    app_env: Env = Field(default=Env.local, alias='APP_ENV')
    redis_broker_url: str | None = Field(default=None, alias='REDIS_BROKER_URL')
    redis_result_backend_url: str | None = Field(
        default=None, alias='REDIS_RESULT_BACKEND_URL'
    )

    @property
    def broker_url(self) -> str:
        if self.redis_broker_url:
            return self.redis_broker_url
        raise ValueError('REDIS_BROKER_URL is not set')

    @property
    def result_backend_url(self) -> str:
        if self.redis_result_backend_url:
            return self.redis_result_backend_url
        raise ValueError('REDIS_RESULT_BACKEND_URL is not set')


settings = Settings()
