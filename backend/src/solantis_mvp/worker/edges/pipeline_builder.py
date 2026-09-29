from typing import Union

from solantis_mvp.worker.schemas.state import (
    FullDatasetGraphState,
    SampleGraphState,
)


def route_null_profiler_result(state: SampleGraphState) -> str:
    """Route after load_null_profiler based on its outputs.

    Args:
        state: The sample graph state after null profiling.

    Returns:
        The next node's name, "graph_output_handler" when null profiling
        set an error, e.g. for a dataset with no missing values, and
        "profiler" otherwise.
    """
    # a dataset with no missing values has nothing to fill, so
    # load_null_profiler sets the no_missing_values error, and the run
    # goes straight to graph_output_handler, which shows it to the user
    if state.error is not None:
        return 'graph_output_handler'
    # the dataset has missing values, so the run goes on to profiling
    return 'profiler'


def route_pipeline_builder_result(
    state: Union[SampleGraphState, FullDatasetGraphState],
) -> str:
    """Route after the pipeline builder subgraph based on its outputs.

    - error set         → graph_output_handler
    - result_dataset_uri → confidence_scorer
    - neither           → graph_output_handler
    """
    if state.error is not None:
        return 'graph_output_handler'

    if state.result_dataset_uri is not None:
        return 'confidence_scorer'
    return 'graph_output_handler'
