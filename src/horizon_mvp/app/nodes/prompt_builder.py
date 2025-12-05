from horizon_mvp.app.schemas.state import GraphState


def _build_prompt_values(state: GraphState, prompt_id: str) -> dict:
    """Build values dict for a specific prompt_id from state."""

    # no values needed for system prompt
    if prompt_id == 'planner_v0_system':
        return {}

    # return file paths for user prompt V0
    if prompt_id == 'planner_v0_user':
        # validate required state exists
        if state.raw_state is None:
            raise ValueError('raw_state required for planner_v0_user')
        if state.workflow_state is None:
            raise ValueError('workflow_state required for planner_v0_user')

        return {
            'target_path': state.raw_state.tmp_parquet_path,
            'source_path': state.raw_state.sources_metadata[0].uri,
            'output_path': state.workflow_state.output_uri,
        }

    # if the prompt_id is not found, raise an error
    raise ValueError(f'Unknown prompt_id: {prompt_id}')
