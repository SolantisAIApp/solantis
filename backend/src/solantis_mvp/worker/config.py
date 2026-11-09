from pydantic import Field

from solantis_mvp.config import Settings as BaseSettings
from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.redis.config import RedisSettings


class WorkerSettings(BaseSettings):
    # Prompt versioning — version number only (e.g. '0'), used to
    # construct template keys like v{n}_planner_system
    planner_system_prompt_version: str = Field(
        alias='PLANNER_SYSTEM_PROMPT_VERSION',
    )
    planner_initial_user_prompt_version: str = Field(
        alias='PLANNER_INITIAL_USER_PROMPT_VERSION',
    )
    planner_initial_fix_user_prompt_version: str = Field(
        alias='PLANNER_INITIAL_FIX_USER_PROMPT_VERSION',
    )
    engineer_system_prompt_version: str = Field(
        alias='ENGINEER_SYSTEM_PROMPT_VERSION',
    )
    engineer_user_prompt_version: str = Field(
        alias='ENGINEER_USER_PROMPT_VERSION',
    )
    engineer_correction_user_prompt_version: str = Field(
        alias='ENGINEER_CORRECTION_USER_PROMPT_VERSION',
    )
    # the system prompt and fix prompt for an operator step's notebook
    engineer_operator_system_prompt_version: str = Field(
        alias='ENGINEER_OPERATOR_SYSTEM_PROMPT_VERSION',
    )
    engineer_operator_fix_user_prompt_version: str = Field(
        alias='ENGINEER_OPERATOR_FIX_USER_PROMPT_VERSION',
    )
    # the text summary's step list and its Dataset Understanding section
    step_summary_system_prompt_version: str = Field(
        alias='STEP_SUMMARY_SYSTEM_PROMPT_VERSION',
    )
    step_summary_user_prompt_version: str = Field(
        alias='STEP_SUMMARY_USER_PROMPT_VERSION',
    )
    plan_summary_system_prompt_version: str = Field(
        alias='PLAN_SUMMARY_SYSTEM_PROMPT_VERSION',
    )
    plan_summary_user_prompt_version: str = Field(
        alias='PLAN_SUMMARY_USER_PROMPT_VERSION',
    )
    # the translator's plan review, the plan in the user's version
    translator_plan_review_system_prompt_version: str = Field(
        alias='TRANSLATOR_PLAN_REVIEW_SYSTEM_PROMPT_VERSION',
    )
    translator_plan_review_user_prompt_version: str = Field(
        alias='TRANSLATOR_PLAN_REVIEW_USER_PROMPT_VERSION',
    )

    # presigned download URL lifetime for the recovered dataset
    # links shared in RunResult — defaults to 24 hours
    presigned_url_expiry_seconds: int = Field(
        default=86400,
        alias='PRESIGNED_URL_EXPIRY_SECONDS',
    )

    # LLM API keys - all optional, validated at usage time
    anthropic_api_key: str | None = Field(
        default=None, alias='ANTHROPIC_API_KEY'
    )
    openai_api_key: str | None = Field(default=None, alias='OPENAI_API_KEY')
    openrouter_api_key: str | None = Field(
        default=None, alias='OPENROUTER_API_KEY'
    )


settings = WorkerSettings()  # type: ignore[call-arg]

# the Redis that holds each run's saved state; a run's cost totals are kept
# next to it and expire with it
checkpoint_redis_settings = RedisSettings(
    redis_url=settings.redis_checkpoint_url,
    ttl_seconds=TTL_SECONDS,
)
