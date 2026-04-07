from pydantic import Field

from solantis_mvp.config import Settings as BaseSettings


class WorkerSettings(BaseSettings):
    app_version: str = Field(default='0.0.0', alias='APP_VERSION')

    # Prompt versioning - set in the environment
    planner_system_prompt_version: str = Field(
        alias='PLANNER_SYSTEM_PROMPT_VERSION',
    )
    planner_user_prompt_version: str = Field(
        alias='PLANNER_USER_PROMPT_VERSION',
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
