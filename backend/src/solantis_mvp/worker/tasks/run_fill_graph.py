from solantis_mvp.worker.celery_app import app as celery_app
from solantis_mvp.worker.constants import (
    GRAPH_TASK_SOFT_TIME_LIMIT_SECONDS,
    GRAPH_TASK_TIME_LIMIT_SECONDS,
)
from solantis_mvp.worker.graph.fill_graph.stream_graph import (
    stream_fill_graph,
    stream_resumed_run,
)
from solantis_mvp.worker.schemas.state import InputState


# register task; at the soft limit Celery raises SoftTimeLimitExceeded in the
# task, so a hung run fails and alerts instead of hanging forever
@celery_app.task(
    name='run_fill_graph',
    soft_time_limit=GRAPH_TASK_SOFT_TIME_LIMIT_SECONDS,
    time_limit=GRAPH_TASK_TIME_LIMIT_SECONDS,
)
def run_fill_graph(input_state: dict) -> dict:
    run_id = celery_app.current_task.request.id
    graph_input = InputState(
        user_id=input_state['user_id'],
        run_id=run_id,
        target_uri=input_state['target_uri'],
        source_uris=input_state['source_uris'],
    )

    # stream the graph and return the output directly
    output = stream_fill_graph(graph_input)
    return output


# register task; the user's time at plan review isn't counted, since filling
# is its own task
@celery_app.task(
    name='resume_graph_run',
    soft_time_limit=GRAPH_TASK_SOFT_TIME_LIMIT_SECONDS,
    time_limit=GRAPH_TASK_TIME_LIMIT_SECONDS,
)
def resume_graph_run(reply: dict) -> dict:
    """Continue a run paused at a gate with the user's reply.

    Celery gives this task its own task id, which the UI polls next; the
    run keeps the run_id of the task that started it.

    Args:
        reply: The user's GateReply as a dict, e.g. {'run_id': '{run_id}',
            'interrupt_id': '{run_id}:plan_approval:1',
            'values': {'decision': 'approve'}}.

    Returns:
        The GraphResponse as JSON, with the gate set when the run pauses at
        another gate, or the final_response set when it ends.
    """
    return stream_resumed_run(reply)
