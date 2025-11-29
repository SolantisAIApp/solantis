from horizon_mvp.app.celery_app import app as celery_app
from horizon_mvp.app.graph.stream_graph import stream_graph
from horizon_mvp.app.schemas.state import InputState


# register task
@celery_app.task(name='run_true_impute_graph')
def run_true_impute_graph(input_state: dict) -> dict:
    run_id = celery_app.current_task.request.id
    model_input = InputState(
        run_id=run_id,
        target_uri=input_state['target_uri'],
        source_uris=input_state['source_uris'],
    )

    # stream the graph
    output_state = stream_graph(model_input)
    # return the graph output state as a dictionary
    return output_state.model_dump()
