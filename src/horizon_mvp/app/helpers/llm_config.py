"""LLM configuration helpers for different nodes."""

from langchain_openai import ChatOpenAI
from pydantic import SecretStr

from horizon_mvp.config import settings


def get_planner_llm() -> ChatOpenAI:
    """Get LLM configured for planner node.

    Planner uses:
    - gpt-5.1: GPT-5.1 Thinking with adaptive reasoning (smartest variant)
    - temperature=0.0: Deterministic planning
    - output_version="responses/v1"

    Returns:
        Configured ChatOpenAI instance ready for tool binding.
    """
    return ChatOpenAI(
        model='gpt-5.1',
        temperature=0.0,
        output_version='responses/v1',
        api_key=SecretStr(settings.openai_api_key),
    )


# Future node-specific LLM configs:
# def get_evaluator_llm() -> ChatOpenAI: ... and other LLM configs
