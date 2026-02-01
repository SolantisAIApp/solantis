export type TaskStatus =
  | 'PENDING'
  | 'STARTED'
  | 'RETRY'
  | 'SUCCESS'
  | 'FAILURE';

export interface TaskResultResponse {
  state: TaskStatus;
  result: unknown | null;
  error: string | null;
}
