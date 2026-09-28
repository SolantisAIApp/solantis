# deterministic mapping from internal error types to user-facing
# messages — keeps technical details out of the UI. consumed by
# graph_output_handler (graph-produced errors via GraphError.error_type)
# and Celery tasks that fail before the graph runs (pre-graph validation
# errors that build a FullRunResult.errors list directly without going
# through GraphError).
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
    'sample_result_invalid': (
        'Sample run result was malformed. Please re-run the sample analysis.'
    ),
}
