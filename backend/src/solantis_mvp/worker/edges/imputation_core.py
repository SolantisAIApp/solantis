from pathlib import Path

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

    # TODO: dev only — skip confidence_scorer while coding_engineer is stubbed.
    # and executor not yet implemented.
    # final_dataset_uri exist on disk even though no real imputation ran,
    # Remove once executor produces a real imputed parquet.
    # if final_dataset_uri is not None and exists on disk,
    # route to confidence_scorer as soon as the full templating engineer,
    # coding engineer, and executor flow works and produces an imputed parquet.
    return 'graph_output_handler'
    # TODO: END dev only

    if (
        state.final_dataset_uri is not None
        and Path(state.final_dataset_uri).exists()
    ):
        return 'confidence_scorer'
    return 'graph_output_handler'
