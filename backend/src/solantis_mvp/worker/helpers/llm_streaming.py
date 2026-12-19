"""Streaming LLM replies so long replies finish, with retries on failure."""

import logging
import time
from collections.abc import Callable
from typing import cast

import anthropic
import httpx
from celery.exceptions import SoftTimeLimitExceeded
from langchain_anthropic import convert_to_anthropic_tool
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    message_chunk_to_message,
)
from langchain_core.runnables import Runnable

log = logging.getLogger(__name__)

# tries per reply when its stream breaks off midway, the first and two
# retries; the client itself retries only failures before a stream starts.
# Judgement values, to be checked against how often the ⚠️ retry log shows
STREAM_ATTEMPTS = 3
# seconds to wait before the first and the second retry of a stream
STREAM_RETRY_WAIT_SECONDS = (2, 5)
# error types Anthropic reports in the middle of a stream that pass by
# themselves, so a retry can succeed
RETRYABLE_ANTHROPIC_STREAM_ERROR_TYPES = ('overloaded_error', 'api_error')


def mark_tools_for_streaming(tools: list) -> list[dict]:
    """Describe tools for Anthropic, each marked to stream its arguments.

    Builds the same tool descriptions `bind_tools` sends to Anthropic and
    marks each one. Without the mark, Anthropic holds back a tool call's
    arguments until they are complete, so a streamed reply sends nothing
    while the model writes a tool call's arguments, however long that takes.
    The tools themselves stay unchanged. Use it only for a `ChatAnthropic`
    client, since other providers use other formats.

    Args:
        tools: Tool functions or pydantic classes for `bind_tools`, e.g.
            [explore_target_columns, Plan].

    Returns:
        One Anthropic tool description per tool, e.g. [{"name": "Plan",
        "description": "...", "input_schema": {...},
        "eager_input_streaming": True}].
    """
    streamed_tools = []
    for tool in tools:
        anthropic_tool = dict(convert_to_anthropic_tool(tool))
        anthropic_tool['eager_input_streaming'] = True
        streamed_tools.append(anthropic_tool)
    return streamed_tools


def is_retryable_anthropic_stream_error(error: Exception) -> bool:
    """Tell whether a failed Anthropic stream is worth sending again.

    Args:
        error: The error the stream raised, e.g. httpx.ReadTimeout when no
            bytes arrived for the request timeout.

    Returns:
        True for network failures, timeouts and temporary server errors,
        including an overloaded server reported inside the stream; False
        for errors a retry cannot fix, e.g. a request Anthropic rejects as
        invalid.
    """
    # a dropped connection or a timeout says nothing about the request, so
    # the same request can succeed on a new connection
    if isinstance(error, (httpx.TransportError, anthropic.APIConnectionError)):
        return True
    # a server error before the stream starts, e.g. 500 or 529 overloaded,
    # is a temporary fault on Anthropic's side, so the same request can
    # succeed a moment later
    if isinstance(error, anthropic.InternalServerError):
        return True
    # Anthropic reports an error in a running stream as an error event,
    # which the SDK raises as a plain APIStatusError with the stream's
    # status 200; its body's type says what went wrong, and an overloaded
    # server or an internal error can pass, e.g. {"type": "error",
    # "error": {"type": "overloaded_error"}}
    if isinstance(error, anthropic.APIStatusError):
        body = error.body if isinstance(error.body, dict) else {}
        error_type = (body.get('error') or {}).get('type')
        return error_type in RETRYABLE_ANTHROPIC_STREAM_ERROR_TYPES
    return False


def _run_partial_reply_function(
    on_partial_reply: Callable[[AIMessageChunk], None],
    partial_reply: AIMessageChunk,
) -> None:
    """Run the caller's function on the reply so far, logging any error.

    An error is only logged, since whatever the function does with the
    reply must never stop the LLM call.

    Args:
        on_partial_reply: The caller's function, which takes the reply so
            far and returns nothing.
        partial_reply: The reply as far as it has arrived.

    Returns:
        None.
    """
    try:
        on_partial_reply(partial_reply)
    # the graph task's time limit ends the run
    except SoftTimeLimitExceeded:
        raise
    except Exception as error:
        log.warning('⚠️ [llm] on_partial_reply failed: %r', error)


def stream_llm_reply(
    llm: Runnable,
    messages: list,
    is_retryable: Callable[
        [Exception], bool
    ] = is_retryable_anthropic_stream_error,
    on_partial_reply: Callable[[AIMessageChunk], None] | None = None,
) -> AIMessage:
    """Stream an LLM's next reply, retrying a stream that breaks off.

    A reply sent in one piece at the end times out once writing it takes
    longer than the request timeout, as a long plan can. Streamed, the reply
    keeps the connection busy while it is written. A stream that breaks off
    with an error `is_retryable` accepts is sent again from scratch, up to
    STREAM_ATTEMPTS times in all.

    Args:
        llm: The LLM to ask, with any tools already bound.
        messages: The conversation so far.
        is_retryable: Tells whether an error is worth another attempt; the
            default knows Anthropic's errors.
        on_partial_reply: Called with the reply as far as it has arrived,
            after every piece, to act on a reply while it is being written;
            None when nothing needs to. A retried stream starts over.

    Returns:
        The whole reply with its text, tool calls and token usage, the same
        message `invoke` returns, e.g. an AIMessage with one `Plan` tool
        call.

    Raises:
        ValueError: If the stream ends without sending anything.
        Exception: The stream's error when a retry cannot fix it, or when
            the last attempt fails too.
    """
    attempt = 1
    while True:
        try:
            reply_chunk = None
            for chunk in llm.stream(messages):
                # each piece adds to the reply, e.g. part of a tool call's
                # arguments, or the token usage, which arrives at the start
                # and at the end
                reply_chunk = (
                    chunk if reply_chunk is None else reply_chunk + chunk
                )
                # runs once for every piece that arrives from the LLM, with
                # all of the reply that has arrived so far
                if on_partial_reply is not None:
                    _run_partial_reply_function(on_partial_reply, reply_chunk)
            if reply_chunk is None:
                raise ValueError('The LLM stream ended without sending a reply')
            return cast(AIMessage, message_chunk_to_message(reply_chunk))
        except Exception as error:
            if attempt == STREAM_ATTEMPTS or not is_retryable(error):
                raise
            log.warning(
                '⚠️ [llm] stream failed attempt=%d, retrying: %r',
                attempt,
                error,
            )
            time.sleep(STREAM_RETRY_WAIT_SECONDS[attempt - 1])
            attempt += 1
