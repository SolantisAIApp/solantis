// Client for POST /tasks/respond: sends the user's answer to a gate.

import { getDeviceHeader } from '@/lib/cookies';
import type { GateReply } from '@/lib/types/task-result';

// statuses that mean the run no longer takes this reply: 409 it is not
// waiting for it, 403 another user started it or no user id was sent
const RUN_GONE_STATUSES = [403, 404, 409];

// why a reply failed: 'expired' when the run no longer takes it and the
// user must start a new run, 'retry' when sending it again can work
export class GateReplyError extends Error {
  kind: 'expired' | 'retry';

  constructor(kind: 'expired' | 'retry', message: string) {
    super(message);
    this.name = 'GateReplyError';
    this.kind = kind;
  }
}

/**
 * Send the user's answer to a gate so the paused run continues.
 *
 * @param reply The answer, e.g. {run_id: '{run_id}', interrupt_id:
 *   '{run_id}:plan_approval:1', values: {decision: 'approve'}}.
 * @returns The id of the task that continues the run, polled next.
 * @throws GateReplyError with kind 'expired' or 'retry'.
 */
export async function respondToGate(reply: GateReply): Promise<string> {
  // the backend accepts a reply only from the user who started the run,
  // read from the solantis_user cookie or the device header
  let response: Response;
  try {
    // send the reply to the resume endpoint, which checks it and queues
    // the task that continues the paused run
    response = await fetch(`${process.env.NEXT_PUBLIC_API_URL}/tasks/respond`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', ...getDeviceHeader() },
      body: JSON.stringify(reply),
    });
  } catch {
    // no answer from the backend, e.g. the network is down
    throw new GateReplyError('retry', 'The reply could not be sent');
  }

  if (!response.ok) {
    const kind = RUN_GONE_STATUSES.includes(response.status)
      ? 'expired'
      : 'retry';
    throw new GateReplyError(kind, `Reply failed: ${response.status}`);
  }
  // the backend answers 202 with the new task's id, e.g. {task_id: '...'}
  const body: { task_id: string } = await response.json();
  return body.task_id;
}
