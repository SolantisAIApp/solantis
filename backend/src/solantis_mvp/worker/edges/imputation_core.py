from solantis_mvp.worker.schemas.state import SampleGraphState


def route_imputation_core_result(state: SampleGraphState) -> str:
    """Conditional edge after the imputation core subgraph.

    Takes SampleGraphState (the parent state), not ImputationCoreState:
    LangGraph calls routing functions on the parent graph with the parent
    state. The subgraph's outputs (`error`, `final_dataset_uri`) are
    already merged into the parent here via the shared-state schema
    pattern (matching field names propagate automatically).

    - error set         → graph_output_handler (renders error response)
    - final_dataset_uri → confidence_scorer (happy path)
    - neither           → graph_output_handler (stub-mode passthrough,
                          delete this branch once the real subgraph lands)
    """
    if state.error is not None:
        return 'graph_output_handler'
    if state.final_dataset_uri is not None:
        return 'confidence_scorer'
    # stub-mode branch — delete once real subgraph lands
    return 'graph_output_handler'
