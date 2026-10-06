# deterministic mapping from internal error types to user-facing
# messages — keeps technical details out of the UI. consumed by
# graph_output_handler (graph-produced errors via GraphError.error_type).
RUN_ERROR_MESSAGES = {
    'planning_failure': "We couldn't create a suitable recovery plan.",
    'template_failure': 'Issue preparing the recovery steps.',
    'code_failure': "The recovery code couldn't be completed.",
    'timeout': 'The operation timed out.',
    'runtime_error': 'An unexpected error occurred.',
    'dispatch_failure': (
        "We couldn't merge a recovery step's output into the final dataset."
    ),
    'no_missing_values': (
        'Your dataset has no empty cells to fill. Upload a dataset with '
        'missing values.'
    ),
    # for a feature that is still being built; users should never see it
    'not_implemented': "This feature isn't available yet. It's coming soon.",
}
