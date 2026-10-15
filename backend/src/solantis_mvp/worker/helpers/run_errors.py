# deterministic mapping from internal error types to user-facing
# messages — keeps technical details out of the UI. consumed by
# graph_output_handler (graph-produced errors via GraphError.error_type).
RUN_ERROR_MESSAGES = {
    'planning_failure': (
        'Planning failed. Solantis could not build a plan to fill your dataset.'
    ),
    'execution_failure': (
        "Execution failed. None of the plan's steps could fill a value."
    ),
    # followed by the error's reason, which says what to change
    'input_failure': 'Solantis could not use your input.',
}
