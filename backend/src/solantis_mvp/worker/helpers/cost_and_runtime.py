"""Measure a graph run's cost and runtime and log them as a table."""

import functools
import logging
import re
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Optional, TypeVar, cast

from langchain_core.callbacks import get_usage_metadata_callback
from langsmith.run_helpers import get_current_run_tree
from pydantic import BaseModel

from solantis_mvp.constants import TTL_SECONDS
from solantis_mvp.redis.client import get_client
from solantis_mvp.worker.config import checkpoint_redis_settings, settings
from solantis_mvp.worker.schemas.run_complexity import RunComplexity

log = logging.getLogger('solantis.graph')

# any graph node function, e.g. planner(state) -> PlannerOutput
NodeFn = TypeVar('NodeFn', bound=Callable[..., Any])

# LiteLLM prices the LLM calls; its price list is downloaded when it loads,
# so prices stay current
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
# the line a web lookup prints when a limit leaves cells empty, e.g. "📏
# [web lookup] limit=web_requests cells_over_limit=340" -> ("web_requests",
# "340")
WEB_LIMIT_PATTERN = re.compile(
    r'📏 \[web lookup\] limit=(\w+) cells_over_limit=(\d+)'
)


class NodeCosts(BaseModel):
    """What the calls of one node used and cost in a run.

    `cost_usd` is None once any call of the node could not be priced.
    """

    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Optional[float] = 0.0
    tavily_credits: float = 0.0
    unmeasured_calls: int = 0
    # time spent in the node; parallel steps add up past the run's runtime
    seconds: float = 0.0


class RunUsage(BaseModel):
    """What a run cost and how long it ran, without the wait at plan review.

    Planning runs until plan review, execution after it.
    execution_cost_usd and execution_runtime_seconds are None until
    execution starts. cost_usd, llm_cost_usd, planning_cost_usd and
    execution_cost_usd are None when at least one LLM call could not be
    priced.
    """

    # the costs, in USD; the whole run's is its LLM cost plus its web
    # search cost, the latter at Tavily's list price
    cost_usd: Optional[float]
    llm_cost_usd: Optional[float]
    web_search_cost_usd: float
    planning_cost_usd: Optional[float]
    execution_cost_usd: Optional[float]
    # the run times, in seconds
    runtime_seconds: float
    planning_runtime_seconds: Optional[float]
    execution_runtime_seconds: Optional[float]


class RunCosts(BaseModel):
    """The costs of one graph run, per node, e.g. {"planner": NodeCosts}."""

    nodes: dict[str, NodeCosts] = {}
    # the run's planning usage, saved when it pauses for plan review, so
    # the run's end can split its totals into planning and execution; None
    # until then
    planning_usage: Optional[RunUsage] = None
    # the ids of the run's two LangSmith traces; None without tracing, and
    # the execution one also until execution starts
    planning_trace_id: Optional[str] = None
    execution_trace_id: Optional[str] = None
    # how complex the dataset and the newest plan are; None until the
    # planner node has made a plan
    complexity: Optional[RunComplexity] = None


# the current run's costs, one value per run; LangGraph copies the context
# into the threads it runs nodes in, so all nodes of a run add to it
_run_costs: ContextVar[Optional[RunCosts]] = ContextVar(
    '_run_costs', default=None
)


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


def record_run_complexity(complexity: RunComplexity) -> None:
    """Keep how complex the run's dataset and plan are with its costs.

    The costs are saved at plan review and loaded when the run goes on, so
    the values reach the run's end.

    Args:
        complexity: The values of the newest plan.

    Returns:
        None; nothing is kept when no run is being recorded.
    """
    run_costs = _run_costs.get()
    if run_costs is not None:
        run_costs.complexity = complexity


def get_run_costs_key(run_id: str) -> str:
    """Get the Redis key a run's cost totals are saved under.

    Args:
        run_id: The run's id.

    Returns:
        The key, e.g. 'local:run_costs:{run_id}'.
    """
    return f'{settings.app_env.value}:run_costs:{run_id}'


def save_run_costs(run_id: str, planning_usage: RunUsage) -> None:
    """Save the run's cost totals when it pauses at a gate.

    The totals expire after TTL_SECONDS, together with the run's saved
    state.

    Args:
        run_id: The run's id.
        planning_usage: The run's usage up to the pause.

    Returns:
        None; a failure is logged, since cost tracking must not fail a run.
    """
    # the totals the nodes of this invocation added to; None only when no
    # totals are active, which should never happen in a run (e.g. the
    # saved totals were missing on resume)
    run_costs = _run_costs.get()
    if run_costs is None:
        return
    # keep the planning usage with the totals, so the run's end can split
    # its totals into planning and execution
    run_costs.planning_usage = planning_usage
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
        planning_usage=RunUsage(...)), or None when they are missing or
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
    """Price one LLM call and add it to the current run's costs.

    Args:
        node: The node that made the call, e.g. "planner".
        model: The model name, e.g. "claude-sonnet-4-6".
        usage: The response's `usage_metadata`, e.g. {"input_tokens":
            12000, "output_tokens": 350, "input_token_details":
            {"cache_read": 9000, "cache_creation": 2500}}. Input tokens
            include the cached ones. Cache writes come as "cache_creation"
            or as "ephemeral_5m_input_tokens" and
            "ephemeral_1h_input_tokens".

    Returns:
        The call's cost in dollars, e.g. 0.0127, or None when LiteLLM is
        not installed or does not know the model.
    """
    cost: Optional[float] = None
    if cost_per_token is not None:
        details = usage.get('input_token_details') or {}
        # some responses count cache writes only per cache lifetime; the
        # prompts ask for 5-minute caching, priced at the cache write price
        cache_creation_tokens = max(
            details.get('cache_creation', 0),
            details.get('ephemeral_5m_input_tokens', 0)
            + details.get('ephemeral_1h_input_tokens', 0),
        )
        try:
            input_cost, output_cost = cost_per_token(
                model=model,
                prompt_tokens=usage.get('input_tokens', 0),
                completion_tokens=usage.get('output_tokens', 0),
                cache_read_input_tokens=details.get('cache_read', 0),
                cache_creation_input_tokens=cache_creation_tokens,
            )
            cost = input_cost + output_cost
        except Exception as exc:
            log.warning('💰 no price for model=%s: %s', model, exc)

    node_costs = _get_node_costs(node)
    if node_costs is not None:
        node_costs.llm_calls += 1
        node_costs.input_tokens += usage.get('input_tokens', 0)
        node_costs.output_tokens += usage.get('output_tokens', 0)
        # one unpriced call makes the node's total unknown
        if cost is None or node_costs.cost_usd is None:
            node_costs.cost_usd = None
        else:
            node_costs.cost_usd += cost
    return cost


def record_tavily_credits(node: str, credits: float) -> float:
    """Add Tavily credits to the current run's costs.

    Args:
        node: The node whose tool used them, e.g. "planner".
        credits: The credits used, e.g. 1 for one search, 0.2 for one
            opened page.

    Returns:
        Their list price in dollars, e.g. 0.008 for one credit.
    """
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
    node_costs = _get_node_costs(node)
    if node_costs is not None:
        node_costs.unmeasured_calls += 1


@contextmanager
def record_llm_calls_inside(node: str) -> Iterator[None]:
    """Add the LLM calls made inside a with block to the run's costs.

    For calls that return only the parsed reply, without its token usage.

    Args:
        node: The node that makes the calls, e.g. "profiler".

    Returns:
        A context manager; a block whose calls reported no tokens counts
        as one unmeasured call.
    """
    with get_usage_metadata_callback() as callback:
        try:
            yield
        finally:
            if not callback.usage_metadata:
                record_unmeasured_call(node)
            for model, usage in callback.usage_metadata.items():
                record_llm_call(node, model, usage)


def add_web_search_cost_to_trace(credits: float) -> None:
    """Add what web searches cost to the current LangSmith trace entry.

    LangSmith prices LLM calls by itself, but not web searches.

    Args:
        credits: The search provider credits used, e.g. 13.0.

    Returns:
        None; nothing is added without tracing or for no credits.
    """
    trace_entry = get_current_run_tree()
    if trace_entry is not None and credits:
        trace_entry.set(
            usage_metadata={'total_cost': credits * TAVILY_USD_PER_CREDIT}
        )


def count_tavily_credits(notebook_costs: Mapping[str, Any]) -> float:
    """Turn a notebook's web requests into Tavily credits.

    Args:
        notebook_costs: What find_notebook_costs found in the output.

    Returns:
        The credits, e.g. 13.2 for 13 searches and 1 opened page.
    """
    credits = sum(
        count * TAVILY_CREDITS_PER_REQUEST.get(source_type, 0.0)
        for source_type, count in notebook_costs.get('requests', {}).items()
    )
    return credits


def find_notebook_costs(output_text: str) -> dict[str, Any]:
    """Find a notebook's LLM calls and web requests in its printed output.

    Args:
        output_text: Everything the notebook's cells printed, e.g. with
            the line "💰 [extract] model=claude-haiku-4-5-20251001
            key_values=6 input_tokens=5187 output_tokens=810".

    Returns:
        The notebook's extract LLM calls, its web requests per source
        type, and the cells a web limit left empty with that limit, or 0
        and None when no limit was reached. A step that reached both
        limits counts the cells of both under the page read limit, which
        a page step reaches first. Example:
            {"llm_calls": [{"model": "claude-haiku-4-5-20251001",
              "input_tokens": 5187, "output_tokens": 810}],
             "requests": {"search": 13, "page": 1},
             "cells_over_limit": 340, "limit": "web_requests"}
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
    cells_over_limit = 0
    limits_reached = set()
    for limit, cell_count in WEB_LIMIT_PATTERN.findall(output_text):
        cells_over_limit += int(cell_count)
        limits_reached.add(limit)
    limit_reached = None
    if 'page_reads' in limits_reached:
        limit_reached = 'page_reads'
    elif 'web_requests' in limits_reached:
        limit_reached = 'web_requests'
    notebook_costs = {
        'llm_calls': llm_calls,
        'requests': requests,
        'cells_over_limit': cells_over_limit,
        'limit': limit_reached,
    }
    return notebook_costs


def record_notebook_costs(
    node: str, notebook_costs: Optional[Mapping[str, Any]]
) -> None:
    """Add a notebook run's LLM calls and web requests to the run's costs.

    Args:
        node: The node that ran the notebook, e.g. "operator_executor".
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
    record_tavily_credits(node, count_tavily_credits(notebook_costs))


def format_cost(cost: Optional[float]) -> str:
    """Format a dollar amount for the cost table.

    Args:
        cost: Dollars, or None when unknown.

    Returns:
        The amount with a dollar sign, e.g. "$0.0213", or "?" when unknown.
    """
    return '?' if cost is None else f'${cost:.4f}'


def round_cost(cost_usd: Optional[float]) -> Optional[float]:
    """Round a cost to millionths of a dollar, keeping an unknown cost None.

    Args:
        cost_usd: The cost in USD, e.g. 0.7999999999999999, or None.

    Returns:
        The rounded cost, e.g. 0.8, or None.
    """
    return None if cost_usd is None else round(cost_usd, 6)


def summarize_run_usage(
    runtime_seconds: float, at_pause: bool
) -> Optional[RunUsage]:
    """Sum up what the run cost and how long it ran, at its pause or end.

    Args:
        runtime_seconds: This invocation's runtime in seconds, e.g. 188.0.
        at_pause: True when the run pauses for plan review, False when the
            run ends.

    Returns:
        The run's usage, e.g. RunUsage(cost_usd=1.42, ...); None when no
        totals are recorded, which should never happen in a run.
    """
    run_costs = _run_costs.get()
    if run_costs is None:
        return None

    # sum the nodes' LLM costs and Tavily credits; one unpriced LLM call
    # makes the LLM cost unknown
    llm_cost_usd: Optional[float] = 0.0
    tavily_credits = 0.0
    for node_costs in run_costs.nodes.values():
        if node_costs.cost_usd is None or llm_cost_usd is None:
            llm_cost_usd = None
        else:
            llm_cost_usd += node_costs.cost_usd
        tavily_credits += node_costs.tavily_credits
    web_search_cost_usd = tavily_credits * TAVILY_USD_PER_CREDIT
    # the run's cost is its LLM cost plus its web search cost
    cost_usd = (
        None if llm_cost_usd is None else llm_cost_usd + web_search_cost_usd
    )
    planning_usage = run_costs.planning_usage
    # the run's runtime is the planning runtime, if it paused, plus this
    # invocation
    total_runtime_seconds = runtime_seconds + (
        planning_usage.runtime_seconds if planning_usage else 0.0
    )

    # still planning, at the pause or ended before plan review: all of it
    # is planning, and there is no execution yet
    if at_pause or planning_usage is None:
        planning_cost_usd = cost_usd
        planning_runtime_seconds = total_runtime_seconds
        execution_cost_usd = None
        execution_runtime_seconds = None
    # ended after plan review: planning is what was saved at the pause,
    # execution is everything since
    else:
        planning_cost_usd = planning_usage.cost_usd
        planning_runtime_seconds = planning_usage.runtime_seconds
        execution_cost_usd = (
            None
            if cost_usd is None or planning_cost_usd is None
            else cost_usd - planning_cost_usd
        )
        # this invocation started at plan approval
        execution_runtime_seconds = runtime_seconds

    # round the costs to millionths of a dollar, so sums and differences
    # show without float noise, e.g. 0.8 instead of 0.7999999999999999
    return RunUsage(
        cost_usd=round_cost(cost_usd),
        llm_cost_usd=round_cost(llm_cost_usd),
        web_search_cost_usd=round(web_search_cost_usd, 6),
        planning_cost_usd=round_cost(planning_cost_usd),
        execution_cost_usd=round_cost(execution_cost_usd),
        runtime_seconds=total_runtime_seconds,
        planning_runtime_seconds=planning_runtime_seconds,
        execution_runtime_seconds=execution_runtime_seconds,
    )


def log_run_usage(run_id: str, usage: RunUsage) -> None:
    """Log the run's usage: its totals, then its costs per node as a table.

    Every node times itself with `measure_node_runtime`.

    Args:
        run_id: The run's id, e.g. "244a192d".
        usage: The run's usage at its end.

    Returns:
        None; logs a table like:
            💰 RUN USAGE run=244a192d cost=$1.4200 (llm $1.2900 + web
            search $0.1300) runtime=284s (planning 96s, execution 188s)
            node          llm calls  in tokens  out tokens   llm cost ...
            planner              14    312,400      11,200    $0.4350 ...
    """
    # the totals the nodes of this run added to; None only when no totals
    # are active, which should never happen in a run (e.g. the saved
    # totals were missing on resume)
    run_costs = _run_costs.get()
    if run_costs is None:
        return
    rows = [
        f'{"node":<22}{"llm calls":>10}{"in tokens":>12}{"out tokens":>12}'
        f'{"llm cost":>11}{"tavily":>8}{"tavily $":>11}{"unmeasured":>12}'
        f'{"seconds":>9}'
    ]
    for node, costs in sorted(run_costs.nodes.items()):
        tavily_cost = costs.tavily_credits * TAVILY_USD_PER_CREDIT
        rows.append(
            f'{node:<22}{costs.llm_calls:>10}{costs.input_tokens:>12,}'
            f'{costs.output_tokens:>12,}{format_cost(costs.cost_usd):>11}'
            f'{costs.tavily_credits:>8.1f}{format_cost(tavily_cost):>11}'
            f'{costs.unmeasured_calls:>12}'
            f'{costs.seconds:>9.1f}'
        )
    # the runtime split, e.g. 'planning 96s, execution 188s'; execution is
    # left out when it did not happen
    runtime_split = f'planning {usage.planning_runtime_seconds:.0f}s'
    if usage.execution_runtime_seconds is not None:
        runtime_split += f', execution {usage.execution_runtime_seconds:.0f}s'
    log.info(
        '💰 RUN USAGE run=%s cost=%s (llm %s + web search %s) '
        'runtime=%.0fs (%s)\n%s',
        run_id,
        format_cost(usage.cost_usd),
        format_cost(usage.llm_cost_usd),
        format_cost(usage.web_search_cost_usd),
        usage.runtime_seconds,
        runtime_split,
        '\n'.join(rows),
    )
