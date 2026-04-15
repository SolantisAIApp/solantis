"""Dataset and column profile schemas produced by the profiler node.

A DatasetProfile captures per-column characteristics of the cleaned
target dataset: dtype, kind (numeric / categorical / string / date /
other), and kind-specific summary stats (numeric bounds, categorical
domain, string length statistics). It is the primary structured view
of the data that downstream nodes (planner, step dispatcher, templating
engineer) use to reason about columns without re-reading the dataset.
"""

from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel


class ColumnProfile(BaseModel):
    """Characteristics profile for a single column."""

    dtype: str
    kind: Literal['numeric', 'categorical', 'string', 'date', 'other']

    # Numeric-specific (optional)
    lower_bound: Optional[float] = None
    upper_bound: Optional[float] = None

    # Categorical-specific (optional)
    domain: Optional[List[Any]] = None

    # String-specific (optional)
    max_length: Optional[int] = None
    avg_length: Optional[int] = None


class DatasetProfile(BaseModel):
    """Dataset characteristics profile from cleaned data."""

    columns: Dict[str, Dict[str, Any]]
