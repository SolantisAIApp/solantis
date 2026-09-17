from typing import Union

from solantis_mvp.worker.schemas.state import (
    FullDatasetGraphState,
    SampleGraphState,
)


def route_pipeline_builder_result(
    state: Union[SampleGraphState, FullDatasetGraphState],
) -> str:
    """Route after the pipeline builder subgraph based on its outputs.

    - error set         → graph_output_handler
    - imputed_dataset_uri → confidence_scorer
    - neither           → graph_output_handler
    """
    if state.error is not None:
        return 'graph_output_handler'

    if state.imputed_dataset_uri is not None:
        return 'confidence_scorer'
    return 'graph_output_handler'
