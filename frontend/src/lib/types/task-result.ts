import { z } from 'zod';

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
  // over all filled values, not only the preview; results stored before
  // 0.6.0 don't have it
  highest_confidence?: number;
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

// what a gate asks the user: whether to run the plan, how to go on when
// the planner can't use the user's input, or whether the result is right
export const gateKindSchema = z.enum([
  'plan_approval',
  'planning_question',
  'result_review',
]);
export type GateKind = z.infer<typeof gateKindSchema>;

// the input a gate field renders
export const gateInputTypeSchema = z.enum([
  'review_decision',
  'select',
  'text',
  'textarea',
  'boolean',
  'number',
]);
export type GateInputType = z.infer<typeof gateInputTypeSchema>;

// one answer a gate asks the user for; id is its key in the reply values
export const gateFieldSchema = z.object({
  id: z.string(),
  type: gateInputTypeSchema,
  label: z.string(),
  options: z.array(z.string()).nullish(),
  required: z.boolean(),
  default: z.unknown(),
  placeholder: z.string().nullish(),
  note: z.string().nullish(),
});
export type GateField = z.infer<typeof gateFieldSchema>;

// one line of Columns filled in a step; missing is the column's total
// before any step
export const columnFillSchema = z.object({
  column: z.string(),
  filled: z.number(),
  missing: z.number(),
  // true when the check could test only part of the fill, so the count
  // shows with "about"
  estimated: z.boolean().default(false),
  // values the step leaves empty at a web limit, and which limit; 0 and
  // null when it reaches none
  over_limit: z.number().default(0),
  limit: z.enum(['web_requests', 'page_reads']).nullable().default(null),
});
export type ColumnFill = z.infer<typeof columnFillSchema>;

// one fill step of the user plan; confidence is the planner's 0-1
// estimate
export const userPlanStepSchema = z.object({
  step_number: z.number(),
  step_title: z.string(),
  columns_filled: z.array(columnFillSchema),
  rows_filled: z.string().nullable(),
  step_rule: z.string(),
  step_strategy: z.string(),
  waits_for_steps: z.array(z.number()),
  waits_for: z.string().nullable(),
  confidence: z.number(),
});
export type UserPlanStep = z.infer<typeof userPlanStepSchema>;

// one source of the run: an uploaded file, the target dataset or the web
export const userPlanSourceSchema = z.object({
  source_name: z.string(),
  used: z.boolean(),
  source_usage: z.string(),
});
export type UserPlanSource = z.infer<typeof userPlanSourceSchema>;

// columns that stay empty for one reason, with their empty values summed
export const userPlanLeftEmptySchema = z.object({
  columns: z.array(z.string()),
  count: z.number(),
  explanation: z.string(),
});
export type UserPlanLeftEmpty = z.infer<typeof userPlanLeftEmptySchema>;

// the plan written for the user, shown at the plan approval gate; texts
// are markdown
export const userPlanSchema = z.object({
  summary: z.array(z.string()),
  fill_strategy_summary: z.array(z.string()),
  fill_steps: z.array(userPlanStepSchema),
  target_understanding: z.string(),
  sources_provided: z.string().nullable(),
  source_usage: z.array(userPlanSourceSchema),
  notes: z.string().nullable(),
  left_empty: z.array(userPlanLeftEmptySchema).nullable(),
  wording_may_be_off: z.boolean(),
});
export type UserPlan = z.infer<typeof userPlanSchema>;

// what every gate holds; interrupt_id is '{run_id}:{gate_kind}:{n}'
const gateBaseSchema = z.object({
  interrupt_id: z.string(),
  message: z.string(),
  fields: z.array(gateFieldSchema).nullish(),
});

// mirrors the backend HumanGatePayload; data is the user plan at a plan
// approval gate, any object at the other gates
export const gatePayloadSchema = z.discriminatedUnion('gate_kind', [
  gateBaseSchema.extend({
    gate_kind: z.literal('plan_approval'),
    data: userPlanSchema,
  }),
  gateBaseSchema.extend({
    gate_kind: z.enum(['planning_question', 'result_review']),
    data: z.record(z.string(), z.unknown()).nullish(),
  }),
]);
export type GatePayload = z.infer<typeof gatePayloadSchema>;

// the user's answer to a gate, sent to POST /tasks/respond; values are
// keyed by GateField.id, e.g. {"decision": "approve"}
export interface GateReply {
  run_id: string;
  interrupt_id: string;
  values: Record<string, unknown>;
}

// what the Celery task returns: a gate when the run pauses, the run's
// result when it ends, never both
export const taskResultSchema = z
  .object({
    run_id: z.string(),
    gate: gatePayloadSchema.nullish(),
    final_response: z
      .custom<RunResult>((value) => typeof value === 'object' && value !== null)
      .nullish(),
  })
  .refine(
    (result) => (result.gate == null) !== (result.final_response == null),
    { message: 'the result needs exactly one of gate and final_response' }
  );
export type TaskResult = z.infer<typeof taskResultSchema>;

// the plan as far as the planner has written it
export interface PlanDraft {
  attempt: number;
  summary_field: string | null;
  steps: { columns: string[]; label: string | null }[];
}

// one step of the plan with its current status
export interface StepProgress {
  step_number: number;
  title: string;
  status: 'pending' | 'in_progress' | 'completed' | 'failed';
  target_columns: string[];
  // the cells the plan expects the step to fill
  cells_to_fill: number;
  // the cells the merge put into the dataset; null until merged
  cells_filled: number | null;
}

// the few rows of the user's dataset the execution progress page shows
export interface DatasetPreview {
  columns: string[];
  // row_number is the row's position in the user's file, counted from 1;
  // a missing cell is null
  rows: { row_number: number; values: (string | null)[] }[];
}

// a progress update of a run, oldest first in the polled response
export type RunEvent =
  | { type: 'planner_activity'; data: { text: string } }
  | { type: 'planner_reasoning'; data: { text: string } }
  | { type: 'plan_draft'; data: PlanDraft }
  | { type: 'plan_translating'; data: Record<string, never> }
  | { type: 'step_statuses'; data: { steps: StepProgress[] } }
  | { type: 'dataset_preview'; data: DatasetPreview };

// body of GET /tasks/result/{task_id}: task state, plus the result on
// SUCCESS or the error message on FAILURE, and the run's newest events
export interface TaskResultResponse {
  state: TaskStatus;
  result: TaskResult | null;
  error: string | null;
  events?: RunEvent[];
}
