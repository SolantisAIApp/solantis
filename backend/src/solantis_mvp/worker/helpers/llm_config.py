"""LLM configuration helpers for different nodes."""

from langchain_anthropic import ChatAnthropic
from pydantic import SecretStr

from solantis_mvp.worker.config import settings

# seconds an LLM request may wait for its answer before it fails and is
# retried, 2 minutes; without it LangChain waits forever on a dropped
# connection
LLM_REQUEST_TIMEOUT_SECONDS = 120


# TODO: try other models for the planner agent, e.g. Sonnet 5.5 (about 60%
# of the cost) or Opus 5.5, and compare plan quality, planning time and cost
# on our test datasets before switching
def get_planner_llm() -> ChatAnthropic:
    """Get LLM configured for planner node.

    Planner uses:
    - claude-sonnet-4-6: Claude Sonnet 4.6
    - temperature=0.0: Deterministic planning

    Returns:
        Configured ChatAnthropic instance ready for tool binding.

    Raises:
        ValueError: If ANTHROPIC_API_KEY is not configured.
    """
    if not settings.anthropic_api_key:
        raise ValueError(
            'ANTHROPIC_API_KEY is required for the planner LLM but not set'
        )

    return ChatAnthropic(
        model='claude-sonnet-4-6',  # type: ignore[call-arg]
        temperature=0.0,
        max_retries=5,
        timeout=LLM_REQUEST_TIMEOUT_SECONDS,
        api_key=SecretStr(settings.anthropic_api_key),
    )

    # Previous Opus 4.5 config (had recursion issues):
    # return ChatAnthropic(
    #     model='claude-opus-4-5-20251101',
    #     temperature=0.0,
    #     api_key=SecretStr(settings.anthropic_api_key),
    # )

    # Previous OpenAI config proprietary:
    # doesn't return correct results reliably, sometimes modifies non missing
    # values.
    # second best option after Claude Sonnet 4.5
    # return ChatOpenAI(
    #     model='gpt-5.1',
    #     temperature=0.0,
    #     output_version='responses/v1',
    #     api_key=SecretStr(settings.openai_api_key),
    # )

    # Previous OpenAI config hosted via OpenRouter:
    # both models don't perform well with v0.0.0 since they stop tool calling
    # before the task is complete. Can also try it's reasoning version, but
    # reasoning model did perform worse in initial testing.
    # return ChatOpenAI(
    #     model='openai/gpt-oss-20b',  # hosted via OpenRouter
    #     temperature=0.0,
    #     base_url='https://openrouter.ai/api/v1',
    #     output_version='responses/v1',
    #     api_key=SecretStr(settings.openrouter_api_key),
    # )

    # GLM 4.7 config
    # detected a test data issue I missed. faster than
    # Claude Sonnet 4.5 and doesn't run into rate limits but often submits
    # malformed tool calls, so not reliable.
    # Submits malformed tool calls sometimes but generally on one rank with
    # GPT 5.2 and much cheaper.
    # return ChatOpenAI(
    #     model='z-ai/glm-4.7',  # hosted via OpenRouter
    #     temperature=0.0,
    #     base_url='https://openrouter.ai/api/v1',
    #     # output_version='responses/v1',
    #     api_key=SecretStr(settings.openrouter_api_key),
    # )


def get_engineer_llm() -> ChatAnthropic:
    """Get LLM configured for the engineer node.

    Uses Claude Sonnet 4.6

    Returns:
        Configured ChatAnthropic instance ready for tool binding.

    Raises:
        ValueError: If ANTHROPIC_API_KEY is not configured.
    """
    if not settings.anthropic_api_key:
        raise ValueError(
            'ANTHROPIC_API_KEY is required for the engineer LLM but not set'
        )

    return ChatAnthropic(
        model='claude-sonnet-4-6',  # type: ignore[call-arg]
        temperature=0.0,
        max_tokens=4096,
        max_retries=5,
        api_key=SecretStr(settings.anthropic_api_key),
    )


# TODO: evaluate whether a smaller open-source model is sufficient for
# the profiler LLM — the task is more constrained than planning so a
# lighter model may work. using Claude for MVP due to time constraints.
def get_profiler_llm() -> ChatAnthropic:
    """Configure LLM for semantic source naming in the profiler node.

    max_retries lets the Anthropic client retry transient failures (e.g. 429).

    Raises:
        ValueError: If ANTHROPIC_API_KEY is not configured.
    """
    if not settings.anthropic_api_key:
        raise ValueError(
            'ANTHROPIC_API_KEY is required for the profiler LLM but not set'
        )

    return ChatAnthropic(
        model='claude-haiku-4-5-20251001',  # type: ignore[call-arg]
        temperature=0.0,
        max_retries=5,
        api_key=SecretStr(settings.anthropic_api_key),
    )


def get_summary_llm() -> ChatAnthropic:
    """Get LLM configured for text summary generation.

    Uses Haiku for simple text formatting — no tools, no
    structured output, just prompt in markdown out.

    Raises:
        ValueError: If ANTHROPIC_API_KEY is not configured.
    """
    if not settings.anthropic_api_key:
        raise ValueError(
            'ANTHROPIC_API_KEY is required for the summary LLM but not set'
        )

    return ChatAnthropic(
        model='claude-haiku-4-5-20251001',  # type: ignore[call-arg]
        temperature=0.0,
        max_retries=3,
        api_key=SecretStr(settings.anthropic_api_key),
    )


def get_judge_llm() -> ChatAnthropic:
    """Get the LLM that judges a run's tool calls in the evals.

    Returns:
        The judge's model, at the default temperature.

    Raises:
        ValueError: If ANTHROPIC_API_KEY is not configured.
    """
    if not settings.anthropic_api_key:
        raise ValueError(
            'ANTHROPIC_API_KEY is required for the judge LLM but not set'
        )
    # Sonnet, since Opus costs too much for one call per evaluated run;
    # Sonnet 5.5 rejects a set temperature, so it is left at the default
    judge_llm = ChatAnthropic(
        model='claude-sonnet-5-5',  # type: ignore[call-arg]
        max_tokens=16000,  # type: ignore[call-arg]
        max_retries=3,
        timeout=LLM_REQUEST_TIMEOUT_SECONDS,
        api_key=SecretStr(settings.anthropic_api_key),
    )
    return judge_llm


def get_translator_llm() -> ChatAnthropic:
    """Get LLM configured for the plan translator node.

    Raises:
        ValueError: If ANTHROPIC_API_KEY is not configured.
    """
    if not settings.anthropic_api_key:
        raise ValueError(
            'ANTHROPIC_API_KEY is required for the translator LLM but not set'
        )

    # TODO: no model comparison was done here; experiment with models from
    # different providers to pick the one that gets the Solantis voice right
    # most reliably
    # Sonnet 5.5 rejects a set temperature, so it is left at the default
    return ChatAnthropic(
        model='claude-sonnet-5-5',  # type: ignore[call-arg]
        max_tokens=16000,  # type: ignore[call-arg]
        max_retries=3,
        timeout=LLM_REQUEST_TIMEOUT_SECONDS,
        api_key=SecretStr(settings.anthropic_api_key),
    )
