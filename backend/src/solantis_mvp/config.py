from enum import StrEnum

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# define constants - never overwritten by env
PARQUET_MAGIC_BYTE = b'PAR1'

# currently accepted target and source input file extensions
TARGET_EXTENSIONS = frozenset({'.csv', '.parquet'})
SOURCE_EXTENSIONS = frozenset({'.csv', '.parquet'})


class Env(StrEnum):
    local = 'local'
    staging = 'staging'
    prod = 'prod'


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file='.env', env_file_encoding='utf-8', extra='ignore'
    )
    app_env: Env = Field(default=Env.local, alias='APP_ENV')
    app_version: str = Field(alias='APP_VERSION')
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
    aws_account_id: str = Field(default='', alias='AWS_ACCOUNT_ID')

    @property
    def aws_data_bucket(self) -> str:
        """Build data bucket name from environment and AWS account ID.

        Format: horizonapp-{env}-data-{account_id}
        Example: horizonapp-dev-data-879753557329

        Note: 'local' env uses 'dev' bucket naming because S3 buckets
        are cloud resources (not local), even when accessed by local
        FastAPI/Celery instances during development.
        """
        env = 'dev' if self.app_env == Env.local else self.app_env.value
        return f'horizonapp-{env}-data-{self.aws_account_id}'

    @property
    def aws_logs_bucket(self) -> str:
        """Build logs bucket name from environment and AWS account ID.

        Format: horizonapp-{env}-logs-{account_id}
        Example: horizonapp-dev-logs-879753557329

        Note: 'local' env uses 'dev' bucket naming because S3 buckets
        are cloud resources (not local), even when accessed by local
        FastAPI/Celery instances during development.
        """
        env = 'dev' if self.app_env == Env.local else self.app_env.value
        return f'horizonapp-{env}-logs-{self.aws_account_id}'

    @property
    def aws_feedback_bucket(self) -> str:
        """Build feedback bucket name from environment and AWS account ID.

        Format: solantis-{env}-feedback-{account_id}
        Example: solantis-dev-feedback-879753557329

        Uses the new 'solantis-' prefix; existing data/logs buckets
        keep the legacy 'horizonapp-' prefix until the rename project
        flips them over.
        """
        env = 'dev' if self.app_env == Env.local else self.app_env.value
        return f'solantis-{env}-feedback-{self.aws_account_id}'
