from solantis_mvp.worker.schemas.state import SampleGraphState


def route_imputation_core_result(state: SampleGraphState) -> str:
    """Route after the imputation core subgraph based on its outputs.

    Takes SampleGraphState (the parent state), not ImputationCoreState:
    LangGraph calls routing functions on the parent graph, and the
    subgraph's outputs are already merged into the parent here via the
    shared-state schema pattern.

    - error set         → graph_output_handler
    - final_dataset_uri → confidence_scorer
    - neither           → graph_output_handler (stub passthrough)
    """
    if state.error is not None:
        return 'graph_output_handler'
    if state.final_dataset_uri is not None:
        return 'confidence_scorer'
    # TODO: stub branch — remove once the imputation core subgraph
    # actually produces final_dataset_uri or error.
    return 'graph_output_handler'
