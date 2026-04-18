export type TaskStatus =
  | 'PENDING'
  | 'STARTED'
  | 'RETRY'
  | 'SUCCESS'
  | 'FAILURE'
  | 'REVOKED';

export interface CellMeta {
  confidence_score: number;
  provenance: string;
}

export interface PreviewData {
  columns: string[];
  rows: (string | number | null)[][];
}

export interface PreviewMeta {
  dtypes: Record<string, string>;
  cell_meta: Record<string, Record<string, CellMeta>>;
}

export interface Preview {
  preview_row_count: number;
  data: PreviewData;
  meta: PreviewMeta;
}

export interface ImputationStats {
  missing_cells_before: number;
  missing_cells_after: number;
  imputed_cells_count: number;
  imputed_cells_pct: number;
  average_confidence: number;
}

export interface TargetStats {
  type: string;
  total_rows: number;
  total_columns: number;
  rows_with_missing: number;
  missing_pct: number;
}

export interface SourceStats {
  name: string;
  type: string;
  total_rows: number;
  total_columns: number;
  missing_pct: number;
}

export interface RunStats {
  imputation_stats: ImputationStats;
  target_stats: TargetStats;
  source_stats: SourceStats[];
}

interface FinalResultBase {
  preview: Preview | null;
  text_summary_md: string | null;
  run_stats: RunStats | null;
  errors: Record<string, unknown>[] | null;
}

export interface SampleResult extends FinalResultBase {
  plan: Record<string, unknown> | null;
  step_notebooks: Record<string, string> | null;
  step_output_datasets: Record<string, string> | null;
  full_dataset_uri: string | null;
  source_uris: string[] | null;
  sources_metadata: Record<string, unknown>[] | null;
}

export interface FullResult extends FinalResultBase {
  result_dataset_csv_uri: string | null;
  result_dataset_parquet_uri: string | null;
}

export type FinalResult = SampleResult | FullResult;

export interface TaskResult {
  final_response: FinalResult;
  run_id: string;
}

export interface TaskResultResponse {
  state: TaskStatus;
  result: TaskResult | null;
  error: string | null;
}
