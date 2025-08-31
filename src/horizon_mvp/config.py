from enum import StrEnum

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# define constants - never overwritten by env
PARQUET_MAGIC_BYTE = b'PAR1'


class Env(StrEnum):
    local = 'local'
    dev = 'dev'
    prod = 'prod'


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file='.env', env_file_encoding='utf-8'
    )
    app_env: Env = Field(default=Env.local, alias='APP_ENV')
    # all redis urls are required, can not be None
    redis_broker_url: str = Field(
        default='redis://localhost:6379/0',  # default to local redis
        alias='REDIS_BROKER_URL',
    )
    redis_result_backend_url: str = Field(
        default='redis://localhost:6379/0',  # default to local redis
        alias='REDIS_RESULT_BACKEND_URL',
    )
    redis_checkpoint_url: str = Field(
        default='redis://localhost:6380/0',  # default to local redis
        alias='REDIS_CHECKPOINT_URL',
    )
    # load credentials to authenticate with GCS
    google_application_credentials: str | None = Field(
        default=None, alias='GOOGLE_APPLICATION_CREDENTIALS'
    )
    gcs_logs_bucket: str = Field(
        default='horizon-461119-logs', alias='GCS_LOGS_BUCKET'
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

    @property
    def checkpoint_url(self) -> str:
        if self.redis_checkpoint_url:
            return self.redis_checkpoint_url
        raise ValueError('REDIS_CHECKPOINT_URL is not set')


settings = Settings()  # type: ignore[call-arg]
