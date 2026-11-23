'use client';

/*
  ProcessingView — shown while a task is running. During planning it shows
  what Solantis is doing and then the plan as it is written; after the plan
  is approved it shows every step ticking off.
*/

import { useEffect, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import { Check, X } from 'lucide-react';
import { PlanText } from '@/components/gate/plan-view';
import { GlowCard } from '@/components/ui/glow-card';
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

const NUMBER_BADGE =
  'grid size-[22px] shrink-0 place-items-center rounded-full bg-accent text-xs font-bold text-primary';
const ROW = 'flex items-start gap-2.5 py-2 text-[15px] leading-[22px]';

function RunningMark() {
  return <span aria-hidden className='run-dot' />;
}

function DoneMark() {
  return (
    <span className='grid size-[22px] shrink-0 place-items-center rounded-full bg-success text-success-foreground'>
      <Check className='size-3.5' strokeWidth={3} />
    </span>
  );
}

function FailedMark() {
  return (
    <span className='grid size-[22px] shrink-0 place-items-center rounded-full bg-destructive text-white'>
      <X className='size-3.5' strokeWidth={3} />
    </span>
  );
}

function RunningRow({ text }: { text: string }) {
  return (
    <li className={ROW}>
      <RunningMark />
      <span className='run-sweep min-w-0 font-semibold'>
        <PlanText text={text} />
      </span>
    </li>
  );
}

function ProgressCard({ children }: { children: React.ReactNode }) {
  return (
    <GlowCard>
      <div className='rounded-2xl border bg-card p-4'>
        <ul>{children}</ul>
      </div>
    </GlowCard>
  );
}

function ReasoningRow({ text }: { text: string }) {
  return (
    <li className='animate-in fade-in ml-8 line-clamp-3 pb-1 text-[13.5px] leading-5 text-muted-foreground duration-500'>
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
  const listEnd = useRef<HTMLDivElement>(null);

  // the list grows downward, so keep its newest line in view
  useEffect(() => {
    listEnd.current?.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }, [lines.length, reasoning]);

  return (
    <ProgressCard>
      {lines.length === 0 && <RunningRow text='Looking at your file' />}
      {lines.map((line, index) => (
        <div key={`${index}-${line}`}>
          {index === lines.length - 1 ? (
            <RunningRow text={line} />
          ) : (
            <li className={ROW}>
              <DoneMark />
              <span className='min-w-0 font-medium'>
                <PlanText text={line} />
              </span>
            </li>
          )}
          {reasoning && index === reasoningIndex && (
            <ReasoningRow text={reasoning.text} />
          )}
        </div>
      ))}
      <div ref={listEnd} />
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
  isFinished,
}: {
  planDraft: PlanDraft;
  isFinished: boolean;
}) {
  const lastIndex = planDraft.steps.length - 1;
  return (
    <ProgressCard>
      {planDraft.summary_field && <RunningRow text={planDraft.summary_field} />}
      {planDraft.steps.map((step, index) => {
        const columnNames = nameStepColumns(step.columns);
        if (index === lastIndex && !isFinished && !step.label) {
          return <RunningRow key={index} text={`Working out ${columnNames}`} />;
        }
        return (
          <li key={index} className={ROW}>
            {index === lastIndex && !isFinished ? (
              <RunningMark />
            ) : (
              <span className={NUMBER_BADGE}>{index + 1}</span>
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
      {step.status === 'completed' && <DoneMark />}
      {step.status === 'failed' && <FailedMark />}
      {isWaiting && <span className={NUMBER_BADGE}>{step.step_number}</span>}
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
  const isTranslating = progress.title.startsWith('Putting');
  return (
    <>
      <h1 className='heading-lg font-heading'>{progress.title}</h1>
      {progress.planDraft ? (
        <PlanDraftCard
          planDraft={progress.planDraft}
          isFinished={isTranslating}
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
      <h1 className='heading-lg font-heading'>
        {allFinished ? 'Getting your result ready' : 'Filling your dataset'}
      </h1>
      {steps.length > 0 && (
        <p className='text-[13px] text-muted-foreground'>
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
    // tick once per minute — runs typically take 2-5 minutes,
    // so a per-second counter is noisy without adding signal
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
        {elapsedMinutes}m elapsed · typically takes 2-5 minutes
      </p>
    </motion.div>
  );
}
