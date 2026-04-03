from langchain_core.messages import BaseMessage

from solantis_mvp.worker.helpers.templates import PROMPT_TEMPLATES


def build_prompt_messages(
    prompt_ids: list[str],
    values_by_prompt: dict[str, dict],
) -> list[BaseMessage]:
    """Format prompt templates into LangChain messages.

    Looks up each prompt_id in the template registry, substitutes
    placeholders with the corresponding values, and returns a
    list of rendered messages for one LLM invocation.

    Args:
        prompt_ids: ordered list of template keys to render
        values_by_prompt: {prompt_id: {placeholder: value}}
            for each prompt_id

    Returns:
        List of formatted LangChain BaseMessage objects.
    """
    messages: list[BaseMessage] = []

    for prompt_id in prompt_ids:
        template = PROMPT_TEMPLATES.get(prompt_id)
        if template is None:
            raise ValueError(f'Unknown prompt_id: {prompt_id}')

        values = values_by_prompt.get(prompt_id, {})
        messages.extend(template.format_messages(**values))

    return messages
