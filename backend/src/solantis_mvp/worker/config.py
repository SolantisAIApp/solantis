from typing import ClassVar

from pydantic import Field

from solantis_mvp.config import Settings as BaseSettings
from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.redis.config import RedisSettings


class WorkerSettings(BaseSettings):
    # Prompt versioning — version number only (e.g. '0'), used to
    # construct template keys like v{n}_planner_system
    # constants, so that a new version is a code change, and no environment
    # runs another prompt than the evals tested
    planner_system_prompt_version: ClassVar[str] = '13'
    planner_initial_user_prompt_version: ClassVar[str] = '0'
    planner_initial_fix_user_prompt_version: ClassVar[str] = '0'
    engineer_system_prompt_version: ClassVar[str] = '4'
    engineer_user_prompt_version: ClassVar[str] = '0'
    engineer_correction_user_prompt_version: ClassVar[str] = '0'
    # the system prompt and fix prompt for an operator step's notebook
    engineer_operator_system_prompt_version: ClassVar[str] = '1'
    engineer_operator_fix_user_prompt_version: ClassVar[str] = '0'
    # the result summary's detail lines, from the facts of the finished run
    translator_result_summary_system_prompt_version: ClassVar[str] = '0'
    translator_result_summary_user_prompt_version: ClassVar[str] = '0'
    # the plan translator's plan review, the plan in the user's version
    translator_plan_review_system_prompt_version: ClassVar[str] = '1'
    translator_plan_review_user_prompt_version: ClassVar[str] = '0'

    # presigned download URL lifetime for the recovered dataset
    # links shared in RunResult — defaults to 24 hours
    presigned_url_expiry_seconds: int = Field(
        default=86400,
        alias='PRESIGNED_URL_EXPIRY_SECONDS',
    )

    # S3 folder where each run saves its plan, tool calls and usage for the
    # evals, under {user_id}/{run_id}/, e.g. s3://{evals bucket}/offline/runs;
    # empty saves nothing
    eval_storage_uri: str = Field(default='', alias='EVAL_STORAGE_URI')

    # LLM API keys - all optional, validated at usage time
    anthropic_api_key: str | None = Field(
        default=None, alias='ANTHROPIC_API_KEY'
    )
    openai_api_key: str | None = Field(default=None, alias='OPENAI_API_KEY')
    openrouter_api_key: str | None = Field(
        default=None, alias='OPENROUTER_API_KEY'
    )

    @property
    def prompt_versions(self) -> dict[str, str]:
        """Read which version of each prompt is in use.

        Returns:
            The version per prompt, e.g. {'planner_system_prompt_version':
            '13'}.
        """
        versions = {
            name: version
            for name, version in vars(type(self)).items()
            if name.endswith('_prompt_version')
        }
        return versions


settings = WorkerSettings()  # type: ignore[call-arg]

# the Redis that holds each run's saved state; a run's cost totals are kept
# next to it and expire with it
checkpoint_redis_settings = RedisSettings(
    redis_url=settings.redis_checkpoint_url,
    ttl_seconds=TTL_SECONDS,
)
