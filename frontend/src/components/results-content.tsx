'use client';

/*
  ResultsContent — review panel rendered by TaskRunShell on SUCCESS.

  Displays: phase pill + avg confidence, run summary, optional markdown
  summary, source stats, confidence slider, preview table, and actions.

  Primary actions:
    • sample       → "Accept & Process Full Dataset" (calls parent onAccept)
    • full_review  → "Accept & Download" (opens DownloadModal)

  `phase` switches text, slider floor (sampleThreshold in full_review),
  table/mode flags, and reject-modal mode.
*/

import { useState } from 'react';
import { Check, Download, FlaskConical, Sparkles, X } from 'lucide-react';
import { useStep } from '@/components/providers/step-provider';
import { Button } from '@/components/ui/button';
import { ProcessingSpinner } from '@/components/ui/processing-spinner';
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from '@/components/ui/tooltip';
import TableDisplay from '@/components/table-display';
import RunSummary from '@/components/run-summary';
import TextSummary from '@/components/text-summary';
import SourceStats from '@/components/source-stats';
import ConfidenceThreshold from '@/components/confidence-threshold';
import FeedbackRejectModal from '@/components/feedback-reject-modal';
import DownloadModal from '@/components/download-modal';
import type {
  CellMeta,
  FullResult,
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

export type Phase = 'sample_review' | 'full_review';

export function ResultsContent({
  data,
  taskId,
  threshold,
  setThreshold,
  phase,
  onAccept,
  sampleThreshold,
  fullRunPending,
  fullRunError,
}: {
  data: TaskResultResponse;
  taskId: string;
  threshold: number;
  setThreshold: (v: number) => void;
  phase: Phase;
  onAccept: () => void;
  /** Sample-phase threshold; used as the slider minimum in `full_review`. */
  sampleThreshold: number;
  /** True while the approve-sample → full-run mutation is in flight. */
  fullRunPending: boolean;
  /** Error message from the approve-sample mutation, or null. */
  fullRunError: string | null;
}) {
  const { setStep } = useStep();
  const [rejectOpen, setRejectOpen] = useState(false);
  const [downloadOpen, setDownloadOpen] = useState(false);
  const taskResult = data.result as TaskResult;
  /* `final_response` is the imputation output: preview table + cell_meta, run_stats,
  optional markdown summary, and CSV/Parquet download URIs on full runs.
  Typed as FinalResult */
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
                  <Sparkles className='h-3.5 w-3.5' />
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
                  Use the confidence threshold slider to filter the preview to
                  cells at or above your chosen confidence.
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
        />
      )}

      {/* Data table */}
      {result.preview && (
        <TableDisplay
          preview={result.preview}
          cellMeta={cellMeta}
          threshold={threshold}
          mode={phase === 'full_review' ? 'full_review' : 'sample_review'}
        />
      )}

      {/* Action buttons */}
      <div className='-mt-2 flex flex-col gap-2'>
        <div className='flex items-center justify-between'>
          {/* Reject: opens FeedbackRejectModal (see below) */}
          <Button
            variant='destructive-outline'
            onClick={() => setRejectOpen(true)}
            disabled={fullRunPending}
          >
            <X className='size-4' />
            Reject
          </Button>
          {phase === 'sample_review' ? (
            <Button
              variant='success'
              onClick={onAccept}
              disabled={fullRunPending}
            >
              {fullRunPending ? (
                <ProcessingSpinner size='sm' />
              ) : (
                <Check className='size-4' />
              )}
              Accept & Process Full Dataset
            </Button>
          ) : (
            /* Accept & Download: opens DownloadModal (see below) */
            <Button
              variant='success'
              onClick={() => {
                setStep(5);
                setDownloadOpen(true);
              }}
            >
              <Download className='size-4' />
              Accept & Download
            </Button>
          )}
        </div>
        {/* surface backend error (e.g. expired sample task) inline so
            the user knows why nothing happened after clicking Accept */}
        {fullRunError && (
          <div className='rounded border border-destructive/20 bg-destructive/10 px-3 py-2 text-sm text-destructive'>
            {fullRunError}
          </div>
        )}
      </div>
      {/* Modal opened by Reject — feedback / rejection flow for this run */}
      {rejectOpen && (
        <FeedbackRejectModal
          open={rejectOpen}
          onOpenChange={setRejectOpen}
          taskId={taskId}
          runId={taskResult.run_id}
          confidenceThreshold={threshold}
          mode={phase === 'full_review' ? 'full_review' : 'sample_review'}
        />
      )}
      {/* Modal opened by Accept & Download — CSV / Parquet download */}
      {downloadOpen && (
        <DownloadModal
          open={downloadOpen}
          onOpenChange={(open) => {
            setDownloadOpen(open);
            if (!open) setStep(4);
          }}
          csvUrl={
            'imputed_csv_url' in result
              ? (result as FullResult).imputed_csv_url
              : null
          }
          parquetUrl={
            'imputed_parquet_url' in result
              ? (result as FullResult).imputed_parquet_url
              : null
          }
        />
      )}
    </div>
  );
}
