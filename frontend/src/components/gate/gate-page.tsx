'use client';

/*
  GatePage — the page of a paused run: a title and a line for the gate
  kind, what the gate shows, and the buttons of its fields.
  On a phone the buttons float at the bottom of the screen over a fade.
  When the run no longer takes a reply, the page shows that instead, with
  a button to start a new run.
*/

import type { GateKind, GatePayload } from '@/lib/types/task-result';
import type { GateReplyError } from '@/lib/api/respond-to-gate';
import { AnalyticsMask } from '@/components/analytics/analytics-mask';
import { NewRunButton } from '@/components/new-run-button';
import { ErrorCard } from '@/components/ui/error-card';
import { GlowCard } from '@/components/ui/glow-card';
import {
  FloatingActions,
  PageActions,
  PageFrame,
} from '@/components/ui/page-frame';
import { ReviewDecisionButtons } from '@/components/gate/review-decision-buttons';
import { PlanView } from '@/components/gate/plan-view';

// the page title and the line under it of each gate kind that has a gate
// page
const GATE_TITLES: Partial<Record<GateKind, string>> = {
  plan_approval: 'Does this plan look right?',
};
const GATE_DESCRIPTIONS: Partial<Record<GateKind, string>> = {
  plan_approval: 'Nothing is filled until you approve.',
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
  // the run already got a reply, ended or expired, so only a new run helps
  const runGone = replyError === 'expired';

  if (runGone) {
    return (
      <PageFrame
        title='This run is no longer waiting for a reply'
        description='It already got a reply, or it ended or expired.'
      >
        <ErrorCard
          className='mt-6'
          heading='The plan can no longer be approved'
        >
          Start a new run to fill your dataset.
        </ErrorCard>
        <PageActions>
          <NewRunButton from='gate' size='lg' className='text-[15px]' />
        </PageActions>
      </PageFrame>
    );
  }

  return (
    <PageFrame
      position='top'
      title={GATE_TITLES[gate.gate_kind]}
      description={GATE_DESCRIPTIONS[gate.gate_kind]}
    >
      <GlowCard className='mt-6'>
        {gate.gate_kind === 'plan_approval' && (
          <AnalyticsMask>
            <PlanView plan={gate.data} />
          </AnalyticsMask>
        )}
      </GlowCard>
      {replyError === 'retry' && (
        <p role='alert' className='mt-4 text-sm text-destructive sm:text-right'>
          Could not send your reply, please try again.
        </p>
      )}
      {decisionField && (
        <FloatingActions>
          <ReviewDecisionButtons
            label={decisionField.label}
            sending={sending}
            onApprove={() => onReply({ [decisionField.id]: 'approve' })}
          />
        </FloatingActions>
      )}
    </PageFrame>
  );
}
