from typing import Any, Dict, List, Optional

from pydantic import BaseModel

from solantis_mvp.worker.schemas.dataset_profile import DatasetProfile
from solantis_mvp.worker.schemas.imputation_plan import ImputationPlan
from solantis_mvp.worker.schemas.source_metadata import SourceMetadata
from solantis_mvp.worker.schemas.state import ValidatedMissingValueReport


class SampleRunResult(BaseModel):
    """Sample graph result stored in Redis via Celery result backend.

    Consumed by:
    - FastAPI GET /tasks/result/{task_id} — serves user-facing fields
      (preview, text_summary_md, run_stats, errors) to the frontend
    - Full dataset graph — reads run_id, user_id, plan, step_notebooks,
      full_dataset_uri, source_uris, sources_metadata, dataset_profile,
      and validated_missing_value_report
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
    plan: Optional[ImputationPlan] = None
    step_notebooks: Optional[Dict[str, str]] = None
    full_dataset_uri: Optional[str] = None
    source_uris: Optional[List[str]] = None
    sources_metadata: Optional[List[SourceMetadata]] = None
    dataset_profile: Optional[DatasetProfile] = None
    validated_missing_value_report: Optional[ValidatedMissingValueReport] = None


class FullRunResult(BaseModel):
    """Full dataset graph result stored in Redis via Celery result backend.

    Consumed by:
    - FastAPI GET /tasks/result/{task_id} — serves user-facing fields
      (preview, text_summary_md, run_stats, errors) and the imputed
      dataset URIs to the frontend
    """

    # user-facing (mirrors SampleRunResult)
    preview: Optional[Dict[str, Any]] = None
    text_summary_md: Optional[str] = None
    run_stats: Optional[Dict[str, Any]] = None
    errors: Optional[List[Dict[str, Any]]] = None
    # identifiers
    run_id: Optional[str] = None
    user_id: Optional[str] = None
    # full-dataset artifacts
    imputed_parquet_uri: Optional[str] = None
    imputed_csv_uri: Optional[str] = None
