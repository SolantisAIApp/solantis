'use client';

/*
  ProcessingView — shown while a task is running. During planning it shows
  what Solantis is doing and then the plan as it is written; after the plan
  is approved it shows every step ticking off.
*/

import { Fragment, useEffect, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { AnalyticsMask } from '@/components/analytics/analytics-mask';
import { PlanText } from '@/components/gate/plan-view';
import { ExpandableSection } from '@/components/ui/expandable-section';
import { GlowCard } from '@/components/ui/glow-card';
import { PageActions, PageFrame } from '@/components/ui/page-frame';
import { ShimmerText } from '@/components/ui/shimmer-text';
import { StatusDot } from '@/components/ui/status-dot';
import { useVisiblePlannerReasoning } from '@/hooks/use-visible-planner-reasoning';
import { slideOpen } from '@/lib/animations/motion-variants';
import { formatCount } from '@/lib/utils';
import { DatasetPreview } from '@/components/dataset-preview';
import { cn } from '@/lib/utils';
import {
  readExecutionProgress,
  readPlanningProgress,
} from '@/lib/run-progress';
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
// the activity card shows this many of the newest lines, older ones fold
const SHOWN_ACTIVITY_LINES = 3;
// each step's color by its step number, the brand's strong shades in turn;
// a running step's row and its columns in the preview share it
const STEP_COLORS = [
  'var(--brand-1-strong)',
  'var(--brand-2-strong)',
  'var(--brand-3-strong)',
  'var(--brand-4-strong)',
];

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
    <GlowCard className='mt-6 py-3 sm:py-4'>
      <AnalyticsMask>
        <ul>{children}</ul>
      </AnalyticsMask>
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
  // the lines older than the newest SHOWN_ACTIVITY_LINES fold into one row
  const foldedCount = Math.max(0, lines.length - SHOWN_ACTIVITY_LINES);
  const rows = lines.map((line, index) => (
    <Fragment key={`${index}-${line}`}>
      {index === lines.length - 1 ? (
        <RunningRow text={line} />
      ) : (
        <FinishedRow text={line} />
      )}
      {reasoning && index === reasoningIndex && (
        <ReasoningRow text={reasoning.text} />
      )}
    </Fragment>
  ));

  return (
    <ProgressCard>
      {lines.length === 0 && <RunningRow text='Looking at your file' />}
      {rows.slice(foldedCount)}
      {foldedCount > 0 && (
        <li className='mt-2'>
          <ExpandableSection
            title={`${foldedCount} ${foldedCount === 1 ? 'earlier check' : 'earlier checks'}`}
          >
            <ul>{rows.slice(0, foldedCount)}</ul>
          </ExpandableSection>
        </li>
      )}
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
          return (
            <RunningRow key={index} text={`Planning step for ${columnNames}`} />
          );
        }
        return (
          <li key={index} className={ROW}>
            {isBeingWritten ? (
              <StatusDot status='running' className={DOT_ON_FIRST_LINE} />
            ) : (
              <StatusDot
                status='number'
                stepNumber={index + 1}
                className={cn(DOT_ON_FIRST_LINE, 'sm:text-[13px]')}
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

function stepColor(stepNumber: number): string {
  return STEP_COLORS[(stepNumber - 1) % STEP_COLORS.length];
}

function nameColumns(columns: string[]): string {
  return columns.map((column) => `\`${column}\``).join(', ');
}

function isStepFinished(step: StepProgress): boolean {
  return step.status === 'completed' || step.status === 'failed';
}

// a step that finished but filled fewer cells than the plan expected
function isPartlyFilled(step: StepProgress): boolean {
  return (
    step.status === 'completed' &&
    step.cells_filled !== null &&
    step.cells_filled < step.cells_to_fill
  );
}

function StepDetailRow({
  dot,
  title,
  detail,
  isTitleRunning = false,
}: {
  dot: React.ReactNode;
  title: string;
  detail: string;
  isTitleRunning?: boolean;
}) {
  const titleText = <PlanText text={title} />;
  return (
    <li className={ROW}>
      {dot}
      <span className='min-w-0 font-semibold'>
        {isTitleRunning ? <ShimmerText>{titleText}</ShimmerText> : titleText}
        <span className='block text-[13px] font-normal text-muted-foreground'>
          <PlanText text={detail} />
        </span>
      </span>
    </li>
  );
}

function ExecutionStepRows({
  steps,
  justFinishedNumbers,
}: {
  steps: StepProgress[];
  justFinishedNumbers: number[];
}) {
  const running = steps.filter((step) => step.status === 'in_progress');
  const failed = steps.filter((step) => step.status === 'failed');
  const partlyFilled = steps.filter(isPartlyFilled);
  const fullyFilled = steps.filter(
    (step) => step.status === 'completed' && !isPartlyFilled(step)
  );
  // a step that finished in the newest update shows on its own until the
  // next update folds it into the total
  const justFilled = fullyFilled.filter((step) =>
    justFinishedNumbers.includes(step.step_number)
  );
  const folded = fullyFilled.filter((step) => !justFilled.includes(step));
  const foldedCellsFilled = folded.reduce(
    (total, step) => total + (step.cells_filled ?? 0),
    0
  );
  const hasRows =
    running.length + failed.length + partlyFilled.length + fullyFilled.length >
    0;

  return (
    <ul>
      {!hasRows && <RunningRow text='Starting the first steps' />}
      {running.map((step) => (
        <StepDetailRow
          key={step.step_number}
          dot={
            <StatusDot
              status='running'
              color={stepColor(step.step_number)}
              className={DOT_ON_FIRST_LINE}
            />
          }
          title={step.title}
          detail={`${formatCount(step.cells_to_fill)} values to fill`}
          isTitleRunning
        />
      ))}
      {failed.map((step) => (
        <StepDetailRow
          key={step.step_number}
          dot={<StatusDot status='failed' className={DOT_ON_FIRST_LINE} />}
          title={step.title}
          detail={`Could not fill these, ${formatCount(step.cells_to_fill)} cells stay empty`}
        />
      ))}
      {partlyFilled.map((step) => {
        const cellsFilled = step.cells_filled ?? 0;
        const cellsEmpty = step.cells_to_fill - cellsFilled;
        return (
          <StepDetailRow
            key={step.step_number}
            dot={<StatusDot status='partial' className={DOT_ON_FIRST_LINE} />}
            title={step.title}
            detail={`${formatCount(cellsFilled)} of ${formatCount(step.cells_to_fill)} filled, ${formatCount(cellsEmpty)} stay empty`}
          />
        );
      })}
      {justFilled.map((step) => (
        <StepDetailRow
          key={step.step_number}
          dot={<StatusDot status='done' className={DOT_ON_FIRST_LINE} />}
          title={`${nameColumns(step.target_columns)} filled`}
          detail={`${formatCount(step.cells_filled ?? 0)} values`}
        />
      ))}
      {folded.length > 0 && (
        <li className='-mx-2 text-muted-foreground'>
          <ExpandableSection
            variant='step'
            leading={<StatusDot status='done' />}
            title={`${folded.length} ${folded.length === 1 ? 'step' : 'steps'} done`}
            count={`${formatCount(foldedCellsFilled)} values filled`}
          >
            <ul>
              {folded.map((step) => (
                <StepDetailRow
                  key={step.step_number}
                  dot={
                    <StatusDot status='done' className={DOT_ON_FIRST_LINE} />
                  }
                  title={`${nameColumns(step.target_columns)} filled`}
                  detail={`${formatCount(step.cells_filled ?? 0)} values`}
                />
              ))}
            </ul>
          </ExpandableSection>
        </li>
      )}
    </ul>
  );
}

function PlanningContent({
  events,
  elapsed,
}: {
  events: RunEvent[];
  elapsed: React.ReactNode;
}) {
  const progress = readPlanningProgress(events);
  return (
    <PageFrame
      title={progress.title}
      description={progress.subtitle ?? undefined}
    >
      {progress.planDraft ? (
        <PlanDraftCard
          planDraft={progress.planDraft}
          isPreparingReview={progress.isPreparingReview}
        />
      ) : (
        <ActivityCard lines={progress.activityLines} events={events} />
      )}
      {elapsed}
    </PageFrame>
  );
}

function ExecutionContent({
  events,
  elapsed,
}: {
  events: RunEvent[];
  elapsed: React.ReactNode;
}) {
  const progress = readExecutionProgress(events);
  const { steps, preview, firstPreview } = progress;
  const finishedCount = steps.filter(isStepFinished).length;
  const allFinished = steps.length > 0 && finishedCount === steps.length;
  // each column a running step fills, in that step's color
  const workingColumnColors = Object.fromEntries(
    steps
      .filter((step) => step.status === 'in_progress')
      .flatMap((step) =>
        step.target_columns.map((column) => [
          column,
          stepColor(step.step_number),
        ])
      )
  );
  // a column only stays empty once no step that fills it is left to run
  const columnsStillToFill = new Set(
    steps
      .filter((step) => !isStepFinished(step))
      .flatMap((step) => step.target_columns)
  );
  // striped from the start if no step fills the column, else once its last
  // step finishes
  const finishedColumns =
    steps.length > 0 && preview
      ? preview.columns.filter((column) => !columnsStillToFill.has(column))
      : [];

  const stepRows = (
    <ExecutionStepRows
      steps={steps}
      justFinishedNumbers={progress.justFinishedNumbers}
    />
  );

  return (
    <PageFrame
      title={allFinished ? 'Getting your result ready' : 'Filling your dataset'}
      description={
        steps.length > 0
          ? `${finishedCount} of ${steps.length} steps finished`
          : undefined
      }
    >
      {/* the table takes the card's full width, the steps sit under it */}
      <GlowCard className='mt-6 flex flex-col gap-3'>
        <AnalyticsMask>
          {/* the table slides open when the first preview arrives */}
          <AnimatePresence initial={false}>
            {preview && firstPreview && (
              <motion.div {...slideOpen} className='min-w-0 overflow-hidden'>
                <DatasetPreview
                  preview={preview}
                  firstPreview={firstPreview}
                  previousPreview={progress.previousPreview}
                  workingColumnColors={workingColumnColors}
                  finishedColumns={finishedColumns}
                />
              </motion.div>
            )}
          </AnimatePresence>
          {/* the user can fold the steps away to see only the table; open at
            first */}
          {preview && firstPreview ? (
            <ExpandableSection title='Steps' defaultOpen>
              {stepRows}
            </ExpandableSection>
          ) : (
            stepRows
          )}
        </AnalyticsMask>
      </GlowCard>
      {elapsed}
    </PageFrame>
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

  const elapsed = (
    <PageActions align='center'>
      <span className='font-mono text-xs text-muted-foreground sm:text-[13px]'>
        {elapsedMinutes}m elapsed
      </span>
    </PageActions>
  );

  // before the plan is approved: what Solantis is doing, then the plan as
  // it is written. After approval: the user's rows filling in above the
  // running steps
  const content =
    stage === 'planning' ? (
      <PlanningContent events={events} elapsed={elapsed} />
    ) : (
      <ExecutionContent events={events} elapsed={elapsed} />
    );
  return content;
}
