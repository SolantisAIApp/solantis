from pydantic import Field

from solantis_mvp.config import Settings as BaseSettings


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
    planner_full_dataset_system_prompt_version: str = Field(
        alias='PLANNER_FULL_DATASET_SYSTEM_PROMPT_VERSION',
    )
    planner_full_dataset_user_prompt_version: str = Field(
        alias='PLANNER_FULL_DATASET_USER_PROMPT_VERSION',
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

    # presigned download URL lifetime for the recovered dataset
    # links shared in FullRunResult — defaults to 24 hours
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
