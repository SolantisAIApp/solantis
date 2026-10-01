from typing import Any, Dict, List, Optional

from pydantic import BaseModel


class RunResult(BaseModel):
    """Graph result stored in Redis via Celery result backend.

    Consumed by:
    - FastAPI GET /tasks/result/{task_id} — serves user-facing fields
      (preview, text_summary_md, run_stats, errors) and the result
      dataset download URLs to the frontend
    """

    # user-facing
    preview: Optional[Dict[str, Any]] = None
    text_summary_md: Optional[str] = None
    run_stats: Optional[Dict[str, Any]] = None
    errors: Optional[List[Dict[str, Any]]] = None
    # presigned HTTPS download URLs for the result parquet + CSV files;
    # expire per worker config
    result_parquet_url: Optional[str] = None
    result_csv_url: Optional[str] = None
