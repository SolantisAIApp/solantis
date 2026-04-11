from langchain_core.runnables import Runnable
from langgraph.graph import END, StateGraph

from solantis_mvp.worker.schemas.state import ImputationCoreState


def _passthrough(state: ImputationCoreState) -> dict:
    """Stub node — real subgraph nodes land in epic #309."""
    return {}


def build_imputation_core_subgraph() -> Runnable:
    """Build the imputation core subgraph.

    Currently a single passthrough node — the real planner / template /
    code-engineer / executor / QC nodes ship in follow-up stories under
    epic #309. Inputs and outputs share field names with SampleGraphState
    so the parent graph passes state through automatically (LangGraph
    shared-state schemas pattern).
    """
    builder = StateGraph(ImputationCoreState)
    builder.add_node('passthrough', _passthrough)
    builder.set_entry_point('passthrough')
    builder.add_edge('passthrough', END)
    return builder.compile()
