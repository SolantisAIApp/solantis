'use client';

/*
  ResultsPage — orchestrates the post-upload flow.

  Once the task succeeds, TaskResultDisplay calls its children render prop,
  handing control to THIS file. From here we manage three phases:

  CURRENTLY:

  1. "sample"          (step 2) → Sample review UI. The user inspects imputed
                                   sample data, adjusts the confidence slider,
                                   and decides whether to accept.
  2. "processing_full" (step 3) → Full-dataset processing view. Shows the
                                   spinner + explanation of what
                                   the full imputation run does. Mocked with
                                   a 6s timer for now.
  3. "full_review"     (step 4) → Full dataset review UI. Currently renders
                                   the same ResultsContent as the sample phase
                                   using cached sample data. Will be replaced
                                   with full-dataset-specific display later.
*/

import { useState, useEffect, useRef } from 'react';
import { useRouter } from 'next/navigation';
import {
  Check,
  Diamond,
  Download,
  FlaskConical,
  Lightbulb,
  X,
} from 'lucide-react';
import { AnimatePresence, motion } from 'framer-motion';
import { Button } from '@/components/ui/button';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import { ProcessingSpinner } from '@/components/ui/processing-spinner';
import TaskResultDisplay from '@/components/task-result-display';
import TableDisplay from '@/components/table-display';
import RunSummary from '@/components/run-summary';
import TextSummary from '@/components/text-summary';
import SourceStats from '@/components/source-stats';
import ConfidenceThreshold from '@/components/confidence-threshold';
import { useStep } from '@/components/providers/step-provider';
import { fadeIn, slideUp } from '@/lib/animations/motion-variants';
import FeedbackRejectModal from '@/components/feedback-reject-modal';
import type {
  CellMeta,
  TaskResult,
  TaskResultResponse,
} from '@/lib/types/task-result';

function countCells(
  cellMeta: Record<string, Record<string, CellMeta>>,
  minConfidence: number
): { imputed: number; active: number } {
  let imputed = 0;
  let active = 0;
  for (const row of Object.values(cellMeta)) {
    for (const meta of Object.values(row)) {
      imputed++;
      if (meta.confidence_score >= minConfidence) active++;
    }
  }
  return { imputed, active };
}

type Phase = 'sample' | 'processing_full' | 'full_review';

/* ── Full-dataset processing view ──────────────────────────────
   Shown between sample review and full review (navbar step 3).
   Displays the "final" spinner variant with holographic gradient
   and copy explaining what the full imputation run does relative
   to the user's chosen confidence threshold.
   ────────────────────────────────────────────────────────────── */

function FullProcessingView({ threshold }: { threshold: number }) {
  const [elapsed, setElapsed] = useState(0);
  const [dots, setDots] = useState('');

  useEffect(() => {
    const timer = setInterval(() => setElapsed((prev) => prev + 1), 1000);
    const dotTimer = setInterval(
      () => setDots((prev) => (prev.length >= 3 ? '' : prev + '.')),
      500
    );
    return () => {
      clearInterval(timer);
      clearInterval(dotTimer);
    };
  }, []);

  return (
    <motion.div
      {...fadeIn}
      className='flex flex-1 flex-col items-center justify-center gap-6 -mt-12'
    >
      <ProcessingSpinner variant='final' size='lg' />
      <div className='max-w-md text-center'>
        <p className='text-base font-semibold text-foreground'>
          Imputing full dataset{dots}
        </p>
        <p className='mt-2.5 font-mono text-xs text-muted-foreground/60'>
          {elapsed}s elapsed
        </p>
      </div>
      <div className='flex max-w-md items-start gap-3 rounded-lg border border-primary/20 bg-primary/5 px-4 py-3'>
        <Lightbulb className='mt-0.5 h-4 w-4 shrink-0 text-primary' />
        <div>
          <p className='text-sm text-primary'>
            Applying imputation strategies from the sample review across your
            full dataset.
          </p>
          {threshold > 0 && (
            <p className='mt-1 text-xs leading-relaxed text-muted-foreground'>
              Each missing cell is filled only if the strategy used meets your{' '}
              {Math.round(threshold * 100)}% confidence threshold —
              lower-confidence strategies are skipped.
            </p>
          )}
        </div>
      </div>
    </motion.div>
  );
}

/* ── Results content ───────────────────────────────────────────
   Shared UI for both the sample review and full dataset review.
   Renders stats, table, confidence slider, and action buttons.

   What differs between phases:
   - Sample phase: shows "Accept & Process Full Dataset" + "Start Over"
     buttons so the user can proceed or restart.
   - Full review phase: hides those buttons (for now — will get its own
     actions later when full-dataset-specific UI is built).

   The `phase` prop controls which actions are visible. The `data` prop
   determines what results are displayed — currently both phases receive
   the same sample data, but full_review will later receive different data
   from the full imputation run.
   ────────────────────────────────────────────────────────────── */

function ResultsContent({
  data,
  taskId,
  threshold,
  setThreshold,
  phase,
  onAccept,
  sampleThreshold,
}: {
  data: TaskResultResponse;
  taskId: string;
  threshold: number;
  setThreshold: (v: number) => void;
  phase: Phase;
  onAccept: () => void;
  /** The threshold chosen during sample review, used as floor in full_review */
  sampleThreshold: number;
}) {
  const [rejectOpen, setRejectOpen] = useState(false);
  const taskResult = data.result as TaskResult;
  const { final_response: result } = taskResult;
  const avgConfidence = result?.run_stats?.imputation_stats?.average_confidence;
  const cellMeta = result.preview?.meta.cell_meta ?? {};
  const { imputed: imputedCount, active: activeCount } = countCells(
    cellMeta,
    threshold
  );

  return (
    <div className='flex flex-col gap-5'>
      {/* Phase pill + avg confidence */}
      <div className='flex items-center justify-between'>
        <TooltipProvider>
          <Tooltip>
            <TooltipTrigger asChild>
              {phase === 'full_review' ? (
                <span className='flex cursor-help items-center gap-1.5 rounded-full border border-success/20 bg-success/10 px-3 py-1 text-xs font-semibold text-success'>
                  <Diamond className='h-3.5 w-3.5' />
                  FULL DATASET
                </span>
              ) : (
                <span className='flex cursor-help items-center gap-1.5 rounded-full border border-warning/20 bg-warning/10 px-3 py-1 text-xs font-semibold text-warning'>
                  <FlaskConical className='h-3.5 w-3.5' />
                  SAMPLE PREVIEW
                </span>
              )}
            </TooltipTrigger>
            {phase === 'full_review' ? (
              <TooltipContent
                side='right'
                className='border-success/30 bg-success/20 text-success-foreground'
              >
                <p className='font-semibold text-success'>
                  You are reviewing the full imputed dataset
                </p>
                <p className='mt-0.5 font-normal text-muted-foreground'>
                  Adjust the confidence threshold to control which values are
                  included in your download.
                </p>
              </TooltipContent>
            ) : (
              <TooltipContent
                side='right'
                className='border-warning/30 bg-warning/20 text-warning-foreground'
              >
                <p className='font-semibold text-warning'>
                  You are reviewing a sample
                </p>
                <p className='mt-0.5 font-normal text-muted-foreground'>
                  This preview prioritizes rows with the most changes.
                </p>
              </TooltipContent>
            )}
          </Tooltip>
        </TooltipProvider>
        {avgConfidence != null && (
          <span className='rounded-full border border-primary/20 bg-primary/10 px-3 py-1 text-xs font-semibold text-primary'>
            Avg. Confidence {Math.round(avgConfidence * 100)}%
          </span>
        )}
      </div>

      {/* Run summary stat cards */}
      {result.run_stats && result.preview && (
        <RunSummary runStats={result.run_stats} cellMeta={cellMeta} />
      )}

      {/* LLM text summary */}
      {result.text_summary_md && (
        <TextSummary markdown={result.text_summary_md} />
      )}

      {/* Source contribution stats */}
      {result.run_stats && result.preview && (
        <SourceStats
          sourceStats={result.run_stats.source_stats}
          cellMeta={cellMeta}
        />
      )}

      {/* Confidence threshold slider */}
      {result.preview && (
        <ConfidenceThreshold
          value={threshold}
          onChange={setThreshold}
          imputedCount={imputedCount}
          activeCount={activeCount}
          min={phase === 'full_review' ? sampleThreshold : 0}
          mode={phase === 'full_review' ? 'full_review' : 'sample'}
        />
      )}

      {/* Data table */}
      {result.preview && (
        <TableDisplay
          preview={result.preview}
          cellMeta={cellMeta}
          threshold={threshold}
          mode={phase === 'full_review' ? 'full_review' : 'sample'}
        />
      )}

      {/* Action buttons */}
      <div className='-mt-2 flex items-center justify-between'>
        <Button
          variant='destructive-outline'
          onClick={() => setRejectOpen(true)}
        >
          <X className='size-4' />
          Reject
        </Button>
        {phase === 'sample' ? (
          <Button variant='success' onClick={onAccept}>
            <Check className='size-4' />
            Accept & Process Full Dataset
          </Button>
        ) : (
          <Button
            variant='success'
            onClick={() => {
              // TODO: Replace with actual download trigger
              console.log('Download payload:', {
                task_id: taskId,
                confidence_threshold: threshold,
              });
            }}
          >
            <Download className='size-4' />
            Accept & Download
          </Button>
        )}
      </div>
      {rejectOpen && (
        <FeedbackRejectModal
          open={rejectOpen}
          onOpenChange={setRejectOpen}
          taskId={taskId}
          runId={taskResult.run_id}
          confidenceThreshold={threshold}
          mode={phase === 'full_review' ? 'full_review' : 'sample'}
        />
      )}

      {/* Dev warning — remove before production */}
      {phase === 'full_review' && (
        <div className='fixed right-4 bottom-20 z-40 rounded-full border border-warning/20 bg-warning/10 px-3 py-1 text-[10px] font-semibold text-warning'>
          DEV: showing sample data
        </div>
      )}
    </div>
  );
}

/* ── Main ResultsPage ──────────────────────────────────────────
   Orchestrates the phase transitions:

   - TaskResultDisplay handles the FIRST processing stage (step 1)
     internally and calls children once the task succeeds.
   - From there, this component manages sample → processing_full →
     full_review via the `phase` state.
   - AnimatePresence with mode="wait" ensures smooth fade transitions
     between each phase.
   ────────────────────────────────────────────────────────────── */

interface ResultsPageProps {
  taskId: string;
}

const ResultsPage = ({ taskId }: ResultsPageProps) => {
  const router = useRouter();
  const { setStep } = useStep();
  const [threshold, setThreshold] = useState(0);
  const [phase, setPhase] = useState<Phase>('sample');
  // Cache the sample API response so we can re-display it during full_review
  // without re-fetching. Uses a ref (not state) because writing during render
  // is safe — refs don't trigger re-renders or cause setState-during-render errors.
  const sampleData = useRef<TaskResultResponse | null>(null);
  // Captures the threshold chosen during sample review to use as the floor
  // for the confidence slider in the full_review phase.
  const sampleThreshold = useRef(0);

  // Mock timer: simulate full-dataset processing for 6 seconds,
  // then transition to the full review phase.
  useEffect(() => {
    if (phase !== 'processing_full') return;

    const timer = setTimeout(() => {
      setStep(4);
      setPhase('full_review');
    }, 15000);

    return () => clearTimeout(timer);
  }, [phase, setStep]);

  // Called when the user accepts the sample and wants to process the full dataset.
  const handleAccept = () => {
    sampleThreshold.current = threshold;
    setStep(3); // navbar → "Processing" (second instance)
    setPhase('processing_full');
  };

  return (
    // @ts-expect-error
    <motion.div {...slideUp} className='flex w-full flex-1 flex-col'>
      <AnimatePresence mode='wait'>
        {/* Phase: processing_full → show holographic spinner + explanation */}
        {phase === 'processing_full' ? (
          <FullProcessingView key='processing' threshold={threshold} />
        ) : (
          /* Phase: sample OR full_review → show results table UI.
             Both phases render the same ResultsContent component.
             The `phase` prop controls which action buttons appear.
             The `data` prop controls which dataset is displayed —
             currently both use sampleData, but full_review will
             receive different data once the backend integration is done. */
          <motion.div
            key={phase}
            {...fadeIn}
            className='flex min-h-0 flex-1 flex-col'
          >
            <TaskResultDisplay taskId={taskId} onReset={() => router.push('/')}>
              {(data) => {
                // Store the first successful response so we can reuse it
                // when rendering the full_review phase without re-fetching.
                if (!sampleData.current) sampleData.current = data;

                return (
                  <ResultsContent
                    data={
                      phase === 'full_review' && sampleData.current
                        ? sampleData.current
                        : data
                    }
                    taskId={taskId}
                    threshold={threshold}
                    setThreshold={setThreshold}
                    phase={phase}
                    onAccept={handleAccept}
                    sampleThreshold={sampleThreshold.current}
                  />
                );
              }}
            </TaskResultDisplay>
          </motion.div>
        )}
      </AnimatePresence>
    </motion.div>
  );
};

export default ResultsPage;
