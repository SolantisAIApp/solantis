'use client';

/*
  ProcessingView — shown while a task is running. During planning it shows
  what Solantis is doing and then the plan as it is written; after the plan
  is approved it shows every step ticking off.
*/

import { useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { ChevronDown } from 'lucide-react';
import { PlanText } from '@/components/gate/plan-view';
import { GlowCard } from '@/components/ui/glow-card';
import { ShimmerText } from '@/components/ui/shimmer-text';
import { StatusDot } from '@/components/ui/status-dot';
import { useVisiblePlannerReasoning } from '@/hooks/use-visible-planner-reasoning';
import { fadeIn } from '@/lib/animations/motion-variants';
import { readPlanningProgress, readStepProgress } from '@/lib/run-progress';
import type {
  PlanDraft,
  RunEvent,
  StepProgress,
} from '@/lib/types/task-result';

// a plan step shows this many of its columns, then how many more
const MAX_STEP_COLUMNS = 3;

const ROW = 'flex items-start gap-2.5 py-1.5 text-[14.5px] leading-[22px]';
// lifts a StatusDot onto the middle of the first 22px line of text beside it
const DOT_ON_FIRST_LINE = 'mt-[3px]';
// a line keeps to one line on a phone, cut with "…"
const ONE_LINE_ON_PHONE = 'min-w-0 max-sm:truncate';
// on a phone the card sits 12px in from the page edge, the GlowCard's
// padding, so the heading and the line under it move in to line up with it
const IN_LINE_WITH_CARD = 'max-sm:px-3';
// the activity card shows this many of the newest lines, older ones fold
const SHOWN_ACTIVITY_LINES = 3;

function RunningRow({ text }: { text: string }) {
  return (
    <li className={ROW}>
      <StatusDot status='running' className={DOT_ON_FIRST_LINE} />
      <ShimmerText className={`${ONE_LINE_ON_PHONE} font-semibold`}>
        <PlanText text={text} />
      </ShimmerText>
    </li>
  );
}

function FinishedRow({ text }: { text: string }) {
  return (
    <li className={`${ROW} text-muted-foreground`}>
      <StatusDot status='done' className={DOT_ON_FIRST_LINE} />
      <span className={ONE_LINE_ON_PHONE}>
        <PlanText text={text} />
      </span>
    </li>
  );
}

function ProgressCard({ children }: { children: React.ReactNode }) {
  return (
    <GlowCard>
      <div className='rounded-2xl border bg-card px-4 py-3'>
        <ul>{children}</ul>
      </div>
    </GlowCard>
  );
}

function ReasoningRow({ text }: { text: string }) {
  return (
    <li className='animate-in fade-in ml-[26px] line-clamp-3 pb-1 text-[13px] leading-[19px] text-muted-foreground duration-500'>
      <PlanText text={text} />
    </li>
  );
}

function ActivityCard({
  lines,
  events,
}: {
  lines: string[];
  events: RunEvent[];
}) {
  const reasoning = useVisiblePlannerReasoning(events, lines);
  const reasoningIndex = reasoning
    ? lines.lastIndexOf(reasoning.afterLine ?? '')
    : -1;
  const [isFoldOpen, setIsFoldOpen] = useState(false);
  // the lines older than the newest SHOWN_ACTIVITY_LINES fold into one row
  const foldedCount = Math.max(0, lines.length - SHOWN_ACTIVITY_LINES);

  return (
    <ProgressCard>
      {lines.length === 0 && <RunningRow text='Looking at your file' />}
      {foldedCount > 0 && (
        <li>
          <button
            type='button'
            aria-expanded={isFoldOpen}
            onClick={() => setIsFoldOpen(!isFoldOpen)}
            className='flex w-full items-center gap-2.5 py-1.5 text-left text-[13.5px] leading-[22px] text-muted-foreground'
          >
            <StatusDot status='done' />
            {foldedCount}{' '}
            {foldedCount === 1 ? 'earlier check' : 'earlier checks'}
            <ChevronDown
              className={`ml-auto size-3.5 transition-transform ${isFoldOpen ? 'rotate-180' : ''}`}
            />
          </button>
        </li>
      )}
      {lines.map((line, index) => {
        if (index < foldedCount && !isFoldOpen) {
          return null;
        }
        return (
          <div key={`${index}-${line}`}>
            {index === lines.length - 1 ? (
              <RunningRow text={line} />
            ) : (
              <FinishedRow text={line} />
            )}
            {reasoning && index === reasoningIndex && (
              <ReasoningRow text={reasoning.text} />
            )}
          </div>
        );
      })}
    </ProgressCard>
  );
}

function nameStepColumns(columns: string[]): string {
  const shown = columns.slice(0, MAX_STEP_COLUMNS);
  const hiddenCount = columns.length - shown.length;
  const names = shown.map((column) => `\`${column}\``).join(', ');
  return hiddenCount > 0 ? `${names} and ${hiddenCount} more` : names;
}

function PlanDraftCard({
  planDraft,
  isPreparingReview,
}: {
  planDraft: PlanDraft;
  isPreparingReview: boolean;
}) {
  const lastIndex = planDraft.steps.length - 1;
  return (
    <ProgressCard>
      {planDraft.summary_field && <RunningRow text={planDraft.summary_field} />}
      {planDraft.steps.map((step, index) => {
        const columnNames = nameStepColumns(step.columns);
        // the step the planner agent is writing right now
        const isBeingWritten = index === lastIndex && !isPreparingReview;
        if (isBeingWritten && !step.label) {
          return <RunningRow key={index} text={`Working out ${columnNames}`} />;
        }
        return (
          <li key={index} className={ROW}>
            {isBeingWritten ? (
              <StatusDot status='running' className={DOT_ON_FIRST_LINE} />
            ) : (
              <StatusDot
                status='number'
                stepNumber={index + 1}
                className={DOT_ON_FIRST_LINE}
              />
            )}
            <span className='min-w-0 font-semibold'>
              <PlanText text={step.label ?? columnNames} />
              <span className='block text-[13px] font-normal text-muted-foreground'>
                <PlanText text={columnNames} />
              </span>
            </span>
          </li>
        );
      })}
      {isPreparingReview && (
        <div className='mt-1 border-t pt-1'>
          <RunningRow text='Getting the plan ready for review' />
        </div>
      )}
    </ProgressCard>
  );
}

function StepRow({ step }: { step: StepProgress }) {
  if (step.status === 'in_progress') {
    return <RunningRow text={step.title} />;
  }
  const isWaiting = step.status === 'pending';
  return (
    <li className={`${ROW} ${isWaiting ? 'text-muted-foreground' : ''}`}>
      {step.status === 'completed' && (
        <StatusDot status='done' className={DOT_ON_FIRST_LINE} />
      )}
      {step.status === 'failed' && (
        <StatusDot status='failed' className={DOT_ON_FIRST_LINE} />
      )}
      {isWaiting && (
        <StatusDot
          status='number'
          stepNumber={step.step_number}
          className={DOT_ON_FIRST_LINE}
        />
      )}
      <span
        className={`min-w-0 ${isWaiting ? 'font-medium' : 'font-semibold'}`}
      >
        <PlanText text={step.title} />
        {step.status === 'failed' && (
          <span className='block text-[13px] font-normal text-muted-foreground'>
            This step could not finish, its cells stay empty
          </span>
        )}
      </span>
    </li>
  );
}

function isStepFinished(step: StepProgress): boolean {
  return step.status === 'completed' || step.status === 'failed';
}

function PlanningContent({ events }: { events: RunEvent[] }) {
  const progress = readPlanningProgress(events);
  return (
    <>
      <h1 className={`heading-lg font-heading ${IN_LINE_WITH_CARD}`}>
        {progress.title}
      </h1>
      {progress.subtitle && (
        <p className={`text-[13px] text-muted-foreground ${IN_LINE_WITH_CARD}`}>
          {progress.subtitle}
        </p>
      )}
      {progress.planDraft ? (
        <PlanDraftCard
          planDraft={progress.planDraft}
          isPreparingReview={progress.isPreparingReview}
        />
      ) : (
        <ActivityCard lines={progress.activityLines} events={events} />
      )}
    </>
  );
}

function FillingContent({ events }: { events: RunEvent[] }) {
  const steps = readStepProgress(events);
  const finishedCount = steps.filter(isStepFinished).length;
  const allFinished = steps.length > 0 && finishedCount === steps.length;
  return (
    <>
      <h1 className={`heading-lg font-heading ${IN_LINE_WITH_CARD}`}>
        {allFinished ? 'Getting your result ready' : 'Filling your dataset'}
      </h1>
      {steps.length > 0 && (
        <p className={`text-[13px] text-muted-foreground ${IN_LINE_WITH_CARD}`}>
          {finishedCount} of {steps.length} steps finished
        </p>
      )}
      <ProgressCard>
        {steps.length === 0 && <RunningRow text='Starting the first steps' />}
        {steps.map((step) => (
          <StepRow key={step.step_number} step={step} />
        ))}
      </ProgressCard>
    </>
  );
}

interface ProcessingViewProps {
  stage: 'planning' | 'processing';
  events?: RunEvent[];
}

export function ProcessingView({ stage, events = [] }: ProcessingViewProps) {
  const [elapsedMinutes, setElapsedMinutes] = useState(0);

  useEffect(() => {
    // tick once per minute, since a per-second counter is noisy without
    // adding signal
    const minuteTimer = setInterval(
      () => setElapsedMinutes((prev) => prev + 1),
      60_000
    );
    return () => clearInterval(minuteTimer);
  }, []);

  return (
    <motion.div
      {...fadeIn}
      className='mx-auto flex w-full max-w-xl flex-1 flex-col gap-3 sm:pt-6'
    >
      {/* before the plan is approved: what Solantis is doing, then the plan
          as it is written. After approval: every step ticking off */}
      {stage === 'planning' ? (
        <PlanningContent events={events} />
      ) : (
        <FillingContent events={events} />
      )}
      <p className='mt-2 text-center font-mono text-xs text-muted-foreground/60'>
        {elapsedMinutes}m elapsed
      </p>
    </motion.div>
  );
}
