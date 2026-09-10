// Client for POST /persist-feedback. Sends a single feedback event
// from the reject modal to the backend, which appends it as a JSON
// line to the user's {user_id}.jsonl file in the feedback S3 bucket.

import { getDeviceHeader } from '@/lib/cookies';

export interface FeedbackPayload {
  type: 'reject';
  run_id: string;
  task_id: string;
  // backend graph_mode vocabulary ('sample' | 'full'), not the UI's
  // 'sample_review' | 'full_review' — caller maps before posting
  mode: 'sample' | 'full';
  selected: string[];
  text: string;
  confidence_threshold: number;
  timestamp: string;
}

export async function postFeedback(payload: FeedbackPayload): Promise<void> {
  // credentials: 'include' sends the solantis_user cookie so the
  // backend can attribute the feedback to the right user_id.
  // solantis_device is sent alongside it because browsers that block
  // cross-site cookies drop solantis_user, and the backend rejects
  // feedback it cannot attribute.
  const res = await fetch(
    `${process.env.NEXT_PUBLIC_API_URL}/persist-feedback`,
    {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...getDeviceHeader() },
      body: JSON.stringify(payload),
    }
  );

  // backend returns 204 No Content on success, so there's nothing
  // to parse, in that case this function returns nothing
  // On failure, surface FastAPI's `detail` string so the
  // modal can show a meaningful error; fall back to a generic
  // message if the body isn't the expected JSON shape.
  if (!res.ok) {
    const detail = await res.json().catch(() => null);
    const msg =
      typeof detail?.detail === 'string'
        ? detail.detail
        : `Request failed: ${res.status}`;
    throw new Error(msg);
  }
}
