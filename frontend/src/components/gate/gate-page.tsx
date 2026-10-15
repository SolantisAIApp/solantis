'use client';

/*
  GatePage — the page of a paused run: what the gate asks, the plan and
  the Approve button.
  TODO(#532): header, slots and the mobile layout; PlanView instead of the
  raw plan.
*/

import { Button } from '@/components/ui/button';
import type { GatePayload } from '@/lib/types/task-result';
import type { GateReplyError } from '@/lib/api/respond-to-gate';

interface GatePageProps {
  gate: GatePayload;
  // why the last reply failed, or null when none failed
  replyError: GateReplyError['kind'] | null;
  onApprove: () => void;
}

export function GatePage({ gate, replyError, onApprove }: GatePageProps) {
  return (
    <div className='flex flex-col gap-4'>
      <p className='font-semibold'>{gate.message}</p>
      <pre className='max-h-[60vh] overflow-auto rounded-md border p-4 text-xs'>
        {JSON.stringify(gate.data, null, 2)}
      </pre>
      {replyError && (
        <p className='text-sm text-destructive'>
          {replyError === 'expired'
            ? 'This run is no longer waiting for a reply, please start a new one.'
            : 'Could not send your reply, please try again.'}
        </p>
      )}
      <Button variant='success' onClick={onApprove} className='self-end'>
        Approve
      </Button>
    </div>
  );
}
