from enum import StrEnum

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# define constants - never overwritten by env
PARQUET_MAGIC_BYTE = b'PAR1'


class Env(StrEnum):
    local = 'local'
    staging = 'staging'
    prod = 'prod'


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file='.env', env_file_encoding='utf-8'
    )
    app_env: Env = Field(default=Env.local, alias='APP_ENV')
    app_version: str = Field(default='0.0.0', alias='APP_VERSION')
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

    # AWS S3 configuration
    aws_region: str = Field(default='us-east-1', alias='AWS_REGION')
    aws_data_bucket: str = Field(
        default='horizonapp-dev-data-us-east-1', alias='AWS_DATA_BUCKET'
    )
    aws_logs_bucket: str = Field(
        default='horizonapp-dev-logs-us-east-1', alias='AWS_LOGS_BUCKET'
    )

    # LLM API keys
    openai_api_key: str = Field(alias='OPENAI_API_KEY')
    anthropic_api_key: str = Field(alias='ANTHROPIC_API_KEY')

    # Not used but might helpful for future use of open source models
    openrouter_api_key: str = Field(alias='OPENROUTER_API_KEY')

    # TTL configuration, defaults apply unless overridden by env variables.
    celery_result_ttl_seconds: int = Field(
        default=86400,  # 24 hours
        alias='CELERY_RESULT_TTL_SECONDS',
    )
    checkpoint_ttl_seconds: int = Field(
        default=86400,  # 24 hours
        alias='CHECKPOINT_TTL_SECONDS',
    )


settings = Settings()  # type: ignore[call-arg]
