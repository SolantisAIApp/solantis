// Celery task state of a run
export type TaskStatus =
  | 'PENDING'
  | 'STARTED'
  | 'RETRY'
  | 'SUCCESS'
  | 'FAILURE'
  | 'REVOKED';

// one filled cell: its confidence (0-1) and the source it came from
export interface CellMeta {
  confidence_score: number;
  provenance: string;
}

// the preview table: column names and row values
export interface PreviewData {
  columns: string[];
  rows: (string | number | null)[][];
}

// preview metadata: the uploaded dtype per column and the filled
// cells, keyed by row index then column, e.g. {"3": {"city": {...}}}
export interface PreviewMeta {
  dtypes: Record<string, string>;
  cell_meta: Record<string, Record<string, CellMeta>>;
}

// up to 200 rows of the filled dataset shown on the review page
export interface Preview {
  preview_row_count: number;
  data: PreviewData;
  meta: PreviewMeta;
}

// missing cells before and after the run, fills and their confidence
export interface RecoveryStats {
  missing_cells_before: number;
  missing_cells_after: number;
  recovered_cells_count: number;
  recovered_cells_pct: number;
  average_confidence: number;
}

// size and missing share of the uploaded target dataset
export interface TargetStats {
  type: string;
  total_rows: number;
  total_columns: number;
  rows_with_missing: number;
  missing_pct: number;
}

// size and missing share of one uploaded source dataset
export interface SourceStats {
  name: string;
  type: string;
  total_rows: number;
  total_columns: number;
  missing_pct: number;
}

// run summary numbers for the review page: stat cards, source panel
// and the average confidence badge
export interface RunStats {
  recovery_stats: RecoveryStats;
  target_stats: TargetStats;
  source_stats: SourceStats[];
}

// mirrors the backend RunResult: the graph's result, with presigned
// download URLs for the filled dataset
export interface RunResult {
  preview: Preview | null;
  text_summary_md: string | null;
  run_stats: RunStats | null;
  errors: Record<string, unknown>[] | null;
  result_csv_url: string | null;
  result_parquet_url: string | null;
}

// what the Celery task returns: the graph result and its run id
export interface TaskResult {
  final_response: RunResult;
  run_id: string;
}

// body of GET /tasks/result/{task_id}: task state, plus the result on
// SUCCESS or the error message on FAILURE
export interface TaskResultResponse {
  state: TaskStatus;
  result: TaskResult | null;
  error: string | null;
}
