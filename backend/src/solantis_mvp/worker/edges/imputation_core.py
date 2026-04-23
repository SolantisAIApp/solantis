from solantis_mvp.worker.schemas.state import BaseGraphState


def route_imputation_core_result(state: BaseGraphState) -> str:
    """Route after the imputation core subgraph based on its outputs.

    Typed against BaseGraphState so it works in both the sample graph
    (SampleGraphState) and the full dataset graph (FullDatasetGraphState).
    LangGraph calls routing functions on the parent graph, and the
    subgraph's outputs are already merged into the parent here via the
    shared-state schema pattern.

    - error set         → graph_output_handler
    - imputed_dataset_uri → confidence_scorer
    - neither           → graph_output_handler
    """
    if state.error is not None:
        return 'graph_output_handler'

    if state.imputed_dataset_uri is not None:
        return 'confidence_scorer'
    return 'graph_output_handler'
