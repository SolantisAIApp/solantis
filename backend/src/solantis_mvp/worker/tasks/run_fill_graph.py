from solantis_mvp.worker.celery_app import app as celery_app
from solantis_mvp.worker.graph.fill_graph.stream_graph import (
    stream_fill_graph,
    stream_resumed_run,
)
from solantis_mvp.worker.schemas.state import InputState


# register task
@celery_app.task(name='run_fill_graph')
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


# register task
@celery_app.task(name='resume_graph_run')
def resume_graph_run(run_id: str, reply: dict) -> dict:
    """Continue a run paused at a gate with the user's reply.

    Celery gives this task its own task id, which the UI polls next; the
    run keeps the run_id of the task that started it.

    Args:
        run_id: The paused run's id, e.g. '{run_id}'.
        reply: The user's GateReply as a dict, e.g. {'interrupt_id':
            '{run_id}:plan_approval:1', 'values': {'decision': 'approve'}}.

    Returns:
        The task result, {'gate': ..., 'run_id': ...} when the run pauses
        at another gate or {'final_response': ..., 'run_id': ...} when it
        ends.
    """
    return stream_resumed_run(run_id, reply)
