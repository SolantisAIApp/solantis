from enum import StrEnum

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.redis.config import RedisSettings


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

    # Slack incoming webhook that gets the alerts about runs and a note when
    # a user sends a message; empty sends none
    slack_alert_webhook_url: str = Field(
        default='', alias='SLACK_ALERT_WEBHOOK_URL'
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

    @property
    def broker_redis_settings(self) -> RedisSettings:
        """Connection settings for the Celery broker Redis."""
        return RedisSettings(
            redis_url=self.redis_broker_url, ttl_seconds=TTL_SECONDS
        )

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
