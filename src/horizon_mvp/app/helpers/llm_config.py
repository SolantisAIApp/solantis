"""LLM configuration helpers for different nodes."""

from langchain_anthropic import ChatAnthropic

# from langchain_openai import ChatOpenAI  # Kept for easy rollback
from pydantic import SecretStr

from horizon_mvp.config import settings


def get_planner_llm() -> ChatAnthropic:
    """Get LLM configured for planner node.

    Planner uses:
    - claude-sonnet-4-5-20250929: Claude Sonnet 4.5
      (excellent coding, stable in agents)
    - temperature=0.0: Deterministic planning

    Returns:
        Configured ChatAnthropic instance ready for tool binding.
    """
    return ChatAnthropic(
        model='claude-sonnet-4-5-20250929',  # type: ignore[call-arg]
        temperature=0.0,
        api_key=SecretStr(settings.anthropic_api_key),
    )

    # Previous Opus 4.5 config (had recursion issues):
    # return ChatAnthropic(
    #     model='claude-opus-4-5-20251101',
    #     temperature=0.0,
    #     api_key=SecretStr(settings.anthropic_api_key),
    # )

    # Previous OpenAI config:
    # return ChatOpenAI(
    #     model='gpt-5.1',
    #     temperature=0.0,
    #     output_version='responses/v1',
    #     api_key=SecretStr(settings.openai_api_key),
    # )


# Future node-specific LLM configs:
# def get_evaluator_llm() -> ChatOpenAI: ... and other LLM configs
