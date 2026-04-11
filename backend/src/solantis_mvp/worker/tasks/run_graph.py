from solantis_mvp.worker.celery_app import app as celery_app
from solantis_mvp.worker.graph.sample_graph.stream_graph import (
    stream_sample_graph,
)
from solantis_mvp.worker.schemas.state import InputState


# register task
@celery_app.task(name='run_true_impute_graph')
def run_true_impute_graph(input_state: dict) -> dict:
    run_id = celery_app.current_task.request.id
    graph_input = InputState(
        user_id=input_state['user_id'],
        run_id=run_id,
        target_uri=input_state['target_uri'],
        source_uris=input_state['source_uris'],
    )

    # stream the graph and return the output directly
    output = stream_sample_graph(graph_input)
    return output
