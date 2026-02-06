export type TaskStatus =
  | 'PENDING'
  | 'STARTED'
  | 'RETRY'
  | 'SUCCESS'
  | 'FAILURE'
  | 'REVOKED';

export interface TaskResultResponse {
  state: TaskStatus;
  result: unknown | null;
  error: string | null;
}
