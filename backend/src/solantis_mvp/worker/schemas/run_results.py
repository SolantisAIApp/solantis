from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from solantis_mvp.worker.schemas.imputation_plan import (
    SampleImputationPlan,
)
from solantis_mvp.worker.schemas.profiler_models import (
    MarkerClassificationOutput,
)
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata


class SampleRunResult(BaseModel):
    """Sample graph result stored in Redis via Celery result backend.

    Consumed by:
    - FastAPI GET /tasks/result/{task_id} — serves user-facing fields
      (preview, text_summary_md, run_stats, errors) to the frontend
    - Full dataset graph — reads run_id, user_id, plan, step_notebooks,
      full_dataset_uri, sources_metadata, and marker_classification. The
      full graph rebuilds its own dataset profile + aligned null report
      from the raw dataset + the profiler's marker classification in the
      full_run_bootstrapper node.
    """

    # user-facing
    preview: Optional[Dict[str, Any]] = None
    text_summary_md: Optional[str] = None
    run_stats: Optional[Dict[str, Any]] = None
    errors: Optional[List[Dict[str, Any]]] = None
    # identifiers (shared across sample + full stages)
    run_id: Optional[str] = None
    user_id: Optional[str] = None
    # full-dataset-graph inputs
    plan: Optional[SampleImputationPlan] = None
    step_notebooks: Optional[Dict[str, str]] = None
    full_dataset_uri: Optional[str] = None
    sources_metadata: Optional[List[SourceMetadata]] = None
    marker_classification: Optional[MarkerClassificationOutput] = None


class FullRunResult(BaseModel):
    """Full dataset graph result stored in Redis via Celery result backend.

    Consumed by:
    - FastAPI GET /tasks/result/{task_id} — serves user-facing fields
      (preview, text_summary_md, run_stats, errors) and the imputed
      dataset download URLs to the frontend
    """

    # user-facing (mirrors SampleRunResult)
    preview: Optional[Dict[str, Any]] = None
    text_summary_md: Optional[str] = None
    run_stats: Optional[Dict[str, Any]] = None
    errors: Optional[List[Dict[str, Any]]] = None
    # identifiers
    run_id: Optional[str] = None
    user_id: Optional[str] = None
    # full-dataset artifacts — presigned HTTPS download URLs for
    # the imputed parquet + CSV files; expire per worker config
    imputed_parquet_url: Optional[str] = None
    imputed_csv_url: Optional[str] = None
