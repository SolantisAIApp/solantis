// Client for POST /tasks/approve-sample.
// Wraps fetch + error handling so callers see the backend's
// `detail` string (e.g. "Sample task expired") instead of a raw
// HTTP status.

export interface ApproveSampleResponse {
  task_id: string;
}

export async function approveSample(
  taskId: string,
  threshold: number
): Promise<ApproveSampleResponse> {
  // build request body — omit threshold when 0 since the backend
  // defaults confidence_threshold to None
  const body: Record<string, unknown> = { task_id: taskId };
  if (threshold > 0) body.confidence_threshold = threshold;

  // POST with the user_id cookie so the backend can authorize
  // the request against the original sample task's owner
  const res = await fetch(
    `${process.env.NEXT_PUBLIC_API_URL}/tasks/approve-sample`,
    {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }
  );

  // surface backend's user-friendly detail string on failure;
  // fall back to a generic HTTP status message if not JSON
  if (!res.ok) {
    const detail = await res.json().catch(() => null);
    const msg =
      typeof detail?.detail === 'string'
        ? detail.detail
        : `Request failed: ${res.status}`;
    throw new Error(msg);
  }

  return res.json();
}
