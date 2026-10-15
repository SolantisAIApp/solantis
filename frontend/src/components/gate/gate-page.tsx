'use client';

/*
  GatePage — the page of a paused run: a title for the gate kind, the
  gate's message, what the gate shows, and the buttons of its fields.
  On a phone the buttons stay in a bar at the bottom of the screen.
  When the run no longer takes a reply, the page shows that instead, with
  a warm glow and a button to start a new run.
*/

import Link from 'next/link';
import { AlertCircle } from 'lucide-react';
import type { GateKind, GatePayload } from '@/lib/types/task-result';
import type { GateReplyError } from '@/lib/api/respond-to-gate';
import { Button } from '@/components/ui/button';
import { ReviewDecisionButtons } from '@/components/gate/review-decision-buttons';
import { PlanView } from '@/components/gate/plan-view';

// the page title of each gate kind that has a gate page
const GATE_TITLES: Partial<Record<GateKind, string>> = {
  plan_approval: 'Does this plan look right?',
};

// the glow behind what the gate shows: a very light gradient in the logo's
// colors, lavender to periwinkle to sky blue to aqua
const BRAND_GLOW =
  'bg-[linear-gradient(135deg,rgb(194_178_244/0.22),rgb(159_185_248/0.22),rgb(127_195_244/0.22),rgb(146_219_233/0.22))]';
// the glow when the run is gone: the app's error rose to its warning amber
const ERROR_GLOW =
  'bg-[linear-gradient(135deg,color-mix(in_oklch,var(--destructive)_22%,transparent),color-mix(in_oklch,var(--warning)_22%,transparent))]';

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
  // the run already got a reply, ended or expired, so only a new run helps
  const runGone = replyError === 'expired';

  return (
    // the layout centers short pages, so the run gone view takes most of the
    // screen height to keep its title near where the plan page's title is
    <div
      className={`mx-auto flex w-full max-w-4xl flex-col gap-3 ${runGone ? 'min-h-[65vh]' : ''}`}
    >
      <header className='mt-6 flex flex-col gap-2.5'>
        <h1 className='font-heading text-[22px] font-bold'>
          {runGone
            ? 'This run is no longer waiting for a reply'
            : GATE_TITLES[gate.gate_kind]}
        </h1>
        {!runGone && <p className='text-base'>{gate.message}</p>}
      </header>

      {/* the frame around what the gate shows, its glow blurred so the
          edges fade into the page */}
      <div className='relative isolate p-3 sm:-mx-10 sm:px-6 sm:py-5'>
        <div
          aria-hidden
          className={`absolute inset-0 -z-10 rounded-3xl blur-2xl ${runGone ? ERROR_GLOW : BRAND_GLOW}`}
        />
        {runGone ? (
          <div className='flex items-start gap-3 rounded-2xl border bg-card px-6 py-6 sm:px-9'>
            <AlertCircle className='mt-0.5 size-5 shrink-0 text-destructive' />
            <p className='text-base'>
              It already got a reply, or it ended or expired.
            </p>
          </div>
        ) : (
          gate.gate_kind === 'plan_approval' && <PlanView plan={gate.data} />
        )}
      </div>

      <div className='sticky bottom-0 flex flex-col gap-2 border-t bg-background py-3 sm:static sm:border-0 sm:bg-transparent sm:py-0'>
        {runGone ? (
          <Button asChild className='sm:self-end'>
            <Link href='/'>Start a new run</Link>
          </Button>
        ) : (
          <>
            {replyError === 'retry' && (
              <p className='text-sm text-destructive sm:text-right'>
                Could not send your reply, please try again.
              </p>
            )}
            {decisionField && (
              <ReviewDecisionButtons
                label={decisionField.label}
                sending={sending}
                onApprove={() => onReply({ [decisionField.id]: 'approve' })}
              />
            )}
          </>
        )}
      </div>
    </div>
  );
}
