"""Measure a graph run's cost and runtime and log them as a table."""

import functools
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping
from contextvars import ContextVar
from typing import Any, Optional, TypeVar, cast

from pydantic import BaseModel

from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.redis.client import get_client
from solantis_mvp.worker.config import checkpoint_redis_settings, settings

log = logging.getLogger('solantis.graph')

# any graph node function, e.g. planner(state) -> PlannerOutput
NodeFn = TypeVar('NodeFn', bound=Callable[..., Any])

# LiteLLM prices the LLM calls; its price list is downloaded when it loads,
# so prices stay current. It is a dev-only dependency (55 packages) because
# cost logging is for testing: the prod image logs calls with tokens only
try:
    from litellm import cost_per_token
except ImportError:
    cost_per_token = None  # type: ignore[assignment]

# Tavily pay-as-you-go list price per credit; a basic search is 1 credit,
# opening pages is 1 credit per 5 pages (docs.tavily.com api-credits page,
# checked 2026-09-23; our calls use the default basic depth)
TAVILY_USD_PER_CREDIT = 0.008
# Tavily credits one notebook web request uses, by source type: a basic
# search is 1 credit, an opened page 1/5 of one, an API call no Tavily
TAVILY_CREDITS_PER_REQUEST = {'search': 1.0, 'page': 0.2, 'api': 0.0}

# the line a notebook prints per extract LLM call, e.g. "💰 [extract]
# model=claude-haiku-4-5-20251001 key_values=6 input_tokens=5187
# output_tokens=810" -> ("claude-haiku-4-5-20251001", "5187", "810")
EXTRACT_CALL_PATTERN = re.compile(
    r'💰 \[extract\] model=(\S+) .*?input_tokens=(\d+) output_tokens=(\d+)'
)
# the line a notebook prints per batch of web requests, e.g. "💰 [fetch]
# source_type=search requests=13" -> ("search", "13")
FETCH_REQUESTS_PATTERN = re.compile(
    r'💰 \[fetch\] source_type=(\w+) requests=(\d+)'
)


class NodeCosts(BaseModel):
    """What the calls of one node used and cost in a run.

    `cost_usd` is None once any call of the node could not be priced.
    """

    llm_calls: int = 0
    # the tokens the node sent to the model, the prompt and the conversation
    # so far, including the cached parts below
    input_tokens: int = 0
    # the part of input_tokens the provider served from its prompt cache
    # instead of reading again, priced far below normal input tokens
    cached_input_tokens: int = 0
    # the part of input_tokens the provider stored in its prompt cache for
    # later calls, priced a little above normal input tokens
    cache_write_input_tokens: int = 0
    # the tokens the model wrote in its replies
    output_tokens: int = 0
    cost_usd: Optional[float] = 0.0
    tavily_credits: float = 0.0
    unmeasured_calls: int = 0
    # time spent in the node; parallel steps add up past the run's runtime
    seconds: float = 0.0


class RunCosts(BaseModel):
    """The costs of one graph run, per node, e.g. {"planner": NodeCosts}."""

    nodes: dict[str, NodeCosts] = {}
    # how long the run ran before its last pause at a gate, without the
    # time it waited for the user; 0 for a run that never paused
    saved_runtime_seconds: float = 0.0


# the current run's costs, one value per run; LangGraph copies the context
# into the threads it runs nodes in, so all nodes of a run add to it
_run_costs: ContextVar[Optional[RunCosts]] = ContextVar(
    '_run_costs', default=None
)
# lets one thread at a time add to the run's totals; two threads adding to
# the same total at once could each read the old value and lose one addition
_costs_lock = threading.Lock()


def start_cost_recording(costs: RunCosts) -> None:
    """Set the cost totals the nodes of this invocation add to.

    Args:
        costs: RunCosts() for a new run, or the totals saved at the last
            pause for a resumed run.

    Returns:
        None; later calls in this invocation add to these totals.
    """
    # store the totals for this context; every node's _run_costs.get() then
    # returns this same object, and the node adds its numbers to it
    _run_costs.set(costs)


def stop_cost_recording() -> None:
    """Clear the cost totals at the end of an invocation.

    The totals stay set in the worker's thread after a task ends, and the
    worker runs its next task in the same thread; clearing them keeps the
    next task from adding to this run's totals.

    Returns:
        None; calls after this record nothing until the next start.
    """
    # store None for this context; _run_costs.get() then returns None, and
    # the recording functions skip recording
    _run_costs.set(None)


def get_run_costs_key(run_id: str) -> str:
    """Get the Redis key a run's cost totals are saved under.

    Args:
        run_id: The run's id.

    Returns:
        The key, e.g. 'local:run_costs:{run_id}'.
    """
    return f'{settings.app_env.value}:run_costs:{run_id}'


def save_run_costs(run_id: str, runtime_seconds: float) -> None:
    """Save the run's cost totals when it pauses at a gate.

    The totals expire after TTL_SECONDS, together with the run's saved
    state.

    Args:
        run_id: The run's id.
        runtime_seconds: This invocation's runtime in seconds, e.g. 95.3.

    Returns:
        None; a failure is logged, since cost tracking must not fail a run.
    """
    # the totals the nodes of this invocation added to; None only when no
    # totals are active, which should never happen in a run (e.g. the
    # saved totals were missing on resume)
    run_costs = _run_costs.get()
    if run_costs is None:
        return
    # add this invocation's runtime to the runtime saved at earlier pauses
    run_costs.saved_runtime_seconds += runtime_seconds
    try:
        get_client(checkpoint_redis_settings).set(
            get_run_costs_key(run_id),
            run_costs.model_dump_json(),
            ex=TTL_SECONDS,
        )
    except Exception:
        log.exception('💰 failed to save the cost totals of run=%s', run_id)


def load_run_costs(run_id: str) -> Optional[RunCosts]:
    """Load the cost totals a run saved at its last pause.

    Args:
        run_id: The run's id.

    Returns:
        The saved totals, e.g. RunCosts(nodes={'planner': NodeCosts(...)},
        saved_runtime_seconds=95.3), or None when they are missing or
        can't be read.
    """
    try:
        saved_json = get_client(checkpoint_redis_settings).get(
            get_run_costs_key(run_id)
        )
        # None when the key is missing, e.g. expired with the run
        if saved_json is None:
            return None
        return RunCosts.model_validate_json(saved_json)
    except Exception:
        log.exception('💰 failed to load the cost totals of run=%s', run_id)
        return None


def delete_run_costs(run_id: str) -> None:
    """Delete a run's saved cost totals once its table is logged.

    Args:
        run_id: The run's id.

    Returns:
        None; a failure is logged, and the key expires after TTL_SECONDS
        anyway.
    """
    try:
        get_client(checkpoint_redis_settings).delete(get_run_costs_key(run_id))
    except Exception:
        log.exception('💰 failed to delete the cost totals of run=%s', run_id)


def _get_node_costs(node: str) -> Optional[NodeCosts]:
    """Get the current run's costs of one node, creating them if new.

    Args:
        node: The node name, e.g. "planner".

    Returns:
        The node's costs, or None when no run is being recorded, e.g. in a
        scratch script that calls a node directly.
    """
    run_costs = _run_costs.get()
    if run_costs is None:
        return None
    return run_costs.nodes.setdefault(node, NodeCosts())


def measure_node_runtime(node: str) -> Callable[[NodeFn], NodeFn]:
    """Decorate a graph node function to add its runtime to the cost table.

    Args:
        node: The node's row in the cost table, e.g. "planner".

    Returns:
        A decorator that wraps the node function. The wrapper keeps the
        function's name and type hints, which LangGraph reads. Example:
            @measure_node_runtime('planner')
            def planner(state: PipelineBuilderState) -> PlannerOutput: ...
    """

    def wrap_node_fn(node_fn: NodeFn) -> NodeFn:
        @functools.wraps(node_fn)
        def timed_node_fn(*args: Any, **kwargs: Any) -> Any:
            started = time.monotonic()
            try:
                return node_fn(*args, **kwargs)
            finally:
                node_costs = _get_node_costs(node)
                if node_costs is not None:
                    node_costs.seconds += time.monotonic() - started

        return cast(NodeFn, timed_node_fn)

    return wrap_node_fn


def record_llm_call(
    node: str, model: str, usage: Mapping[str, Any]
) -> Optional[float]:
    """Price one LLM call and add it to its node's row of the run's costs.

    Args:
        node: The label of the cost table row the call belongs to, e.g.
            "planner" or "feedback_evaluator".
        model: The model name, e.g. "claude-sonnet-4-6".
        usage: The response's `usage_metadata`, e.g. {"input_tokens":
            12000, "output_tokens": 350, "input_token_details":
            {"cache_read": 9000, "cache_creation": 2500}}. Input tokens
            include the cached ones.

    Returns:
        This one call's cost in dollars, e.g. 0.0127, or None when LiteLLM
        is not installed or does not know the model.
    """
    # the cached part of the input, e.g. {"cache_read": 9000,
    # "cache_creation": 2500}; empty when the call used no cache
    details = usage.get('input_token_details') or {}
    cost: Optional[float] = None
    if cost_per_token is not None:
        try:
            input_cost, output_cost = cost_per_token(
                model=model,
                prompt_tokens=usage.get('input_tokens', 0),
                completion_tokens=usage.get('output_tokens', 0),
                cache_read_input_tokens=details.get('cache_read', 0),
                cache_creation_input_tokens=details.get('cache_creation', 0),
            )
            cost = input_cost + output_cost
        except Exception as exc:
            log.warning('💰 no price for model=%s: %s', model, exc)

    with _costs_lock:
        node_costs = _get_node_costs(node)
        if node_costs is not None:
            node_costs.llm_calls += 1
            node_costs.input_tokens += usage.get('input_tokens', 0)
            node_costs.cached_input_tokens += details.get('cache_read', 0)
            node_costs.cache_write_input_tokens += details.get(
                'cache_creation', 0
            )
            node_costs.output_tokens += usage.get('output_tokens', 0)
            # one unpriced call makes the node's total unknown
            if cost is None or node_costs.cost_usd is None:
                node_costs.cost_usd = None
            else:
                node_costs.cost_usd += cost
    return cost


def record_tavily_credits(node: str, credits: float) -> float:
    """Add Tavily credits to one node's row of the run's costs.

    Args:
        node: The label of the cost table row the credits belong to, the
            node whose tool used them, e.g. "planner".
        credits: The credits used, e.g. 1 for one search, 0.2 for one
            opened page.

    Returns:
        The list price of these credits in dollars, e.g. 0.008 for one
        credit.
    """
    with _costs_lock:
        node_costs = _get_node_costs(node)
        if node_costs is not None:
            node_costs.tavily_credits += credits
    return credits * TAVILY_USD_PER_CREDIT


def record_unmeasured_call(node: str) -> None:
    """Count an LLM call whose usage the node cannot read.

    Args:
        node: The node that made the call, e.g. "profiler".

    Returns:
        None; the call shows as unmeasured in the run's cost table.
    """
    with _costs_lock:
        node_costs = _get_node_costs(node)
        if node_costs is not None:
            node_costs.unmeasured_calls += 1


def find_notebook_costs(output_text: str) -> dict[str, Any]:
    """Find a notebook's LLM calls and web requests in its printed output.

    Args:
        output_text: Everything the notebook's cells printed, e.g. with
            the line "💰 [extract] model=claude-haiku-4-5-20251001
            key_values=6 input_tokens=5187 output_tokens=810".

    Returns:
        The notebook's extract LLM calls and its web requests per source
        type. Example:
            {"llm_calls": [{"model": "claude-haiku-4-5-20251001",
              "input_tokens": 5187, "output_tokens": 810}],
             "requests": {"search": 13, "page": 1}}
    """
    llm_calls = [
        {
            'model': model,
            'input_tokens': int(input_tokens),
            'output_tokens': int(output_tokens),
        }
        for model, input_tokens, output_tokens in EXTRACT_CALL_PATTERN.findall(
            output_text
        )
    ]
    requests: dict[str, int] = {}
    for source_type, count in FETCH_REQUESTS_PATTERN.findall(output_text):
        requests[source_type] = requests.get(source_type, 0) + int(count)
    return {'llm_calls': llm_calls, 'requests': requests}


def record_notebook_costs(
    node: str, notebook_costs: Optional[Mapping[str, Any]]
) -> None:
    """Add a notebook run's LLM calls and web requests to the run's costs.

    Args:
        node: The node that ran the notebook, e.g. "executor".
        notebook_costs: What find_notebook_costs found in the notebook's
            output, or None when the sandbox task did not report any.

    Returns:
        None; the calls and Tavily credits show under the node in the
        run's cost table.
    """
    if not notebook_costs:
        return
    for call in notebook_costs.get('llm_calls', []):
        record_llm_call(node, call['model'], call)
    # web requests turned into Tavily credits, e.g. 13 searches -> 13.0
    credits = sum(
        count * TAVILY_CREDITS_PER_REQUEST.get(source_type, 0.0)
        for source_type, count in notebook_costs.get('requests', {}).items()
    )
    record_tavily_credits(node, credits)


def format_cost(cost: Optional[float]) -> str:
    """Format a dollar amount for the cost table.

    Args:
        cost: Dollars, or None when unknown.

    Returns:
        The amount with a dollar sign, e.g. "$0.0213", or "?" when unknown.
    """
    return '?' if cost is None else f'${cost:.4f}'


def log_run_costs(run_id: str, runtime_seconds: float) -> None:
    """Log the current run's costs as one table.

    Every node times itself with `measure_node_runtime`. The table's
    runtime adds the runtime saved at the run's last pause, so it covers
    every invocation of the run without the time it waited for the user.

    Args:
        run_id: The run's id, e.g. "244a192d".
        runtime_seconds: This invocation's runtime in seconds, e.g. 247.3.

    Returns:
        None; logs a table like:
            💰 RUN COST run=244a192d total=$0.8300 (llm $0.6900 + tavily
            list price $0.1400) runtime=247s
            node   llm calls  input tokens  cached input tokens  ...
            planner       14       312,400              280,100  ...
    """
    # the totals the nodes of this run added to, e.g. RunCosts(nodes=
    # {"planner": NodeCosts(llm_calls=14, ...)}, saved_runtime_seconds=95.3);
    # None only when no totals are active, which should never happen in a run
    run_costs = _run_costs.get()
    if run_costs is None:
        return
    # one text line per row; each column has a fixed width, e.g. <22 is
    # left-aligned in 22 characters and >10 right-aligned in 10, so the
    # header and the node rows line up
    rows = [
        f'{"node":<22}{"llm calls":>10}{"input tokens":>15}'
        f'{"cached input tokens":>22}{"cache write input tokens":>27}'
        f'{"output tokens":>16}'
        f'{"llm cost":>11}{"tavily":>8}{"tavily $":>11}{"unmeasured":>12}'
        f'{"seconds":>9}'
    ]
    total_llm_cost: Optional[float] = 0.0
    total_tavily_credits = 0.0
    # one row per node, in alphabetical order of the node labels
    for node, costs in sorted(run_costs.nodes.items()):
        tavily_cost = costs.tavily_credits * TAVILY_USD_PER_CREDIT
        rows.append(
            f'{node:<22}{costs.llm_calls:>10}{costs.input_tokens:>15,}'
            f'{costs.cached_input_tokens:>22,}'
            f'{costs.cache_write_input_tokens:>27,}'
            f'{costs.output_tokens:>16,}{format_cost(costs.cost_usd):>11}'
            f'{costs.tavily_credits:>8.1f}{format_cost(tavily_cost):>11}'
            f'{costs.unmeasured_calls:>12}'
            f'{costs.seconds:>9.1f}'
        )
        # one unknown node cost makes the total unknown
        if costs.cost_usd is None or total_llm_cost is None:
            total_llm_cost = None
        else:
            total_llm_cost += costs.cost_usd
        total_tavily_credits += costs.tavily_credits
    total_tavily_cost = total_tavily_credits * TAVILY_USD_PER_CREDIT
    total_cost = (
        None if total_llm_cost is None else total_llm_cost + total_tavily_cost
    )
    log.info(
        '💰 RUN COST run=%s total=%s (llm %s + tavily list price %s) '
        'runtime=%.0fs\n%s',
        run_id,
        format_cost(total_cost),
        format_cost(total_llm_cost),
        format_cost(total_tavily_cost),
        # the run's whole runtime, the part before its last pause plus this
        # invocation's
        run_costs.saved_runtime_seconds + runtime_seconds,
        '\n'.join(rows),
    )
