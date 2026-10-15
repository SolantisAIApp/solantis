'use client';

/*
  GatePage — the page of a paused run: a title for the gate kind, the
  gate's message, what the gate shows, and the buttons of its fields.
  On a phone the buttons stay in a bar at the bottom of the screen.
  TODO(#532): PlanView instead of the raw plan.
*/

import type { GateKind, GatePayload } from '@/lib/types/task-result';
import type { GateReplyError } from '@/lib/api/respond-to-gate';
import { ReviewDecisionButtons } from '@/components/gate/review-decision-buttons';

// the page title of each gate kind that has a gate page
const GATE_TITLES: Partial<Record<GateKind, string>> = {
  plan_approval: 'Does this plan look right?',
};

interface GatePageProps {
  gate: GatePayload;
  // why the last reply failed, or null when none failed
  replyError: GateReplyError['kind'] | null;
  // true while the reply is being sent
  sending: boolean;
  // sends the answers, keyed by field id, e.g. {decision: 'approve'}
  onReply: (values: Record<string, unknown>) => void;
}

export function GatePage({
  gate,
  replyError,
  sending,
  onReply,
}: GatePageProps) {
  // the field the decision buttons answer
  const decisionField = gate.fields?.find(
    (field) => field.type === 'review_decision'
  );

  return (
    <div className='mx-auto flex w-full max-w-3xl flex-col gap-5'>
      <header className='flex flex-col gap-1'>
        <h1 className='font-heading text-[22px] font-bold'>
          {GATE_TITLES[gate.gate_kind]}
        </h1>
        <p className='text-sm text-muted-foreground'>{gate.message}</p>
      </header>

      <pre className='overflow-auto rounded-md border p-4 text-xs'>
        {JSON.stringify(gate.data, null, 2)}
      </pre>

      <div className='sticky bottom-0 flex flex-col gap-2 border-t bg-background py-3 sm:static sm:border-0 sm:bg-transparent sm:py-0'>
        {replyError && (
          <p className='text-sm text-destructive sm:text-right'>
            {replyError === 'expired'
              ? 'This run is no longer waiting for a reply, please start a new one.'
              : 'Could not send your reply, please try again.'}
          </p>
        )}
        {decisionField && (
          <ReviewDecisionButtons
            label={decisionField.label}
            sending={sending}
            onApprove={() => onReply({ [decisionField.id]: 'approve' })}
          />
        )}
      </div>
    </div>
  );
}
