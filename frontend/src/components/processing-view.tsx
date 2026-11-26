'use client';

/*
  ProcessingView — shown while a task is running. During planning it shows
  what Solantis is doing and then the plan as it is written; after the plan
  is approved it shows every step ticking off.
*/

import { useEffect, useState } from 'react';
import { AnimatePresence, motion } from 'framer-motion';
import { ChevronDown } from 'lucide-react';
import { PlanText } from '@/components/gate/plan-view';
import { GlowCard } from '@/components/ui/glow-card';
import { ShimmerText } from '@/components/ui/shimmer-text';
import { StatusDot } from '@/components/ui/status-dot';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import { useVisiblePlannerReasoning } from '@/hooks/use-visible-planner-reasoning';
import { fadeIn } from '@/lib/animations/motion-variants';
import { DatasetPreview } from '@/components/dataset-preview';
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
// on a phone the card sits 12px in from the page edge, the GlowCard's
// padding, so the heading and the line under it move in to line up with it
const IN_LINE_WITH_CARD = 'max-sm:px-3';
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

function stepColor(stepNumber: number): string {
  return STEP_COLORS[(stepNumber - 1) % STEP_COLORS.length];
}

function formatCount(count: number): string {
  return count.toLocaleString('en-US');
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
        <li className={`${ROW} text-muted-foreground`}>
          <StatusDot status='done' className={DOT_ON_FIRST_LINE} />
          <span className='min-w-0'>
            {folded.length} {folded.length === 1 ? 'step' : 'steps'} done ·{' '}
            {formatCount(foldedCellsFilled)} values filled
          </span>
        </li>
      )}
    </ul>
  );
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

function ExecutionContent({ events }: { events: RunEvent[] }) {
  const progress = readExecutionProgress(events);
  const { steps, preview, firstPreview } = progress;
  // the user can hide the steps to see only the table; open at first
  const [areStepsOpen, setAreStepsOpen] = useState(true);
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
      <GlowCard>
        {/* the table takes the card's full width, the steps sit under it */}
        <div className='flex flex-col gap-3 rounded-2xl border bg-card px-4 py-3'>
          {preview && firstPreview && (
            <div className='min-w-0'>
              <DatasetPreview
                preview={preview}
                firstPreview={firstPreview}
                previousPreview={progress.previousPreview}
                workingColumnColors={workingColumnColors}
                finishedColumns={finishedColumns}
              />
            </div>
          )}
          {preview && firstPreview && (
            <div className='flex justify-end border-t border-border pt-2'>
              <TooltipProvider>
                <Tooltip>
                  <TooltipTrigger asChild>
                    <button
                      type='button'
                      aria-expanded={areStepsOpen}
                      aria-label={areStepsOpen ? 'Hide steps' : 'Show steps'}
                      onClick={() => setAreStepsOpen(!areStepsOpen)}
                      className='cursor-pointer text-muted-foreground hover:text-foreground'
                    >
                      <ChevronDown
                        className={`size-4 transition-transform duration-200 ${areStepsOpen ? 'rotate-180' : ''}`}
                      />
                    </button>
                  </TooltipTrigger>
                  <TooltipContent>
                    {areStepsOpen ? 'Hide steps' : 'Show steps'}
                  </TooltipContent>
                </Tooltip>
              </TooltipProvider>
            </div>
          )}
          {/* the same slide and fade as CollapsibleSection */}
          <AnimatePresence initial={false}>
            {areStepsOpen && (
              <motion.div
                initial={{ height: 0, opacity: 0 }}
                animate={{ height: 'auto', opacity: 1 }}
                exit={{ height: 0, opacity: 0 }}
                transition={{ duration: 0.25, ease: [0.25, 0.1, 0.25, 1] }}
                className='min-w-0 overflow-hidden'
              >
                <ExecutionStepRows
                  steps={steps}
                  justFinishedNumbers={progress.justFinishedNumbers}
                />
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </GlowCard>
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
      className={`mx-auto flex w-full flex-1 flex-col gap-3 sm:pt-6 ${stage === 'planning' ? 'max-w-xl' : 'max-w-4xl'}`}
    >
      {/* before the plan is approved: what Solantis is doing, then the plan
          as it is written. After approval: the user's rows filling in
          above the running steps, which needs the wider page */}
      {stage === 'planning' ? (
        <PlanningContent events={events} />
      ) : (
        <ExecutionContent events={events} />
      )}
      <p className='mt-2 text-center font-mono text-xs text-muted-foreground/60'>
        {elapsedMinutes}m elapsed
      </p>
    </motion.div>
  );
}
