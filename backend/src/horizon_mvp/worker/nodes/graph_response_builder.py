import polars as pl

from horizon_mvp.worker.schemas.state import GraphState


def graph_response_builder(state: GraphState) -> dict:
    """Build the final graph response for the API."""
    assert state.workflow_state is not None

    if state.workflow_state.working_target_uri is None:
        return {'workflow_state': state.workflow_state}

    df = pl.read_parquet(state.workflow_state.working_target_uri)
    tag = '📦📦📦 [graph_response_builder]'
    print(f'{tag} shape={df.shape}')
    print(f'{tag} columns={df.columns}')
    print(f'🔍🔍🔍 dtypes={df.dtypes}')
    print(f'📊📊📊 head:\n{df.head(3)}')

    return {'workflow_state': state.workflow_state}
